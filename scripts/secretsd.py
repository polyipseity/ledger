#!/usr/bin/env python
"""Daemon that holds decrypted mapping values in memory for a bounded window.

Value commands in :mod:`scripts.secrets` auto-start this process and replace a
locked or expired one after it stops. It decrypts once with the caller's
available sops identity, refreshes when the mapping changes, clears its values
and exits after 600 seconds idle or 7200 seconds from start, and reaches
agents over a private Unix socket. Agents never receive the identity or the
whole file.
"""

import os
import re
import socket as socket_module
import socketserver
from collections.abc import Callable
from dataclasses import dataclass
from os import PathLike, fspath
from pathlib import Path
from socketserver import BaseRequestHandler
from stat import S_ISSOCK
from subprocess import CalledProcessError
from threading import Event, Lock, Thread
from types import TracebackType
from typing import Literal, Protocol, Self, cast, override

from pydantic import BaseModel, TypeAdapter, field_validator

from .utils.secret_index import near_matches

"""Public symbols exported by this module."""
__all__ = (
    "InvalidKey",
    "Request",
    "Response",
    "require_key",
    "serve",
    "socket_path",
)

"""Typeshed omits the POSIX-only constant on Windows; this daemon runs on POSIX."""
_AF_UNIX = cast(int, vars(socket_module)["AF_UNIX"])

"""Seconds a connection has to deliver its request line before it is closed."""
_READ_TIMEOUT = 5.0

"""Seconds a startup probe waits to learn whether another daemon answers."""
_PROBE_TIMEOUT = 1.0

"""Seconds between proactive checks for the idle and hard windows."""
_EXPIRY_INTERVAL = 1.0

"""The only key shape a request may carry, because sops reads it as a path."""
_UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

"""Response text a reload failure earns, unless the caller names its own."""
_REFRESH_FAILED = "refresh failed"


class InvalidKey(ValueError):
    """A key that is not a UUID, refused before sops reads it as a path."""


def require_key(key: str) -> str:
    """Return ``key`` when it is a UUID, because sops reads it as a path.

    Raises:
        InvalidKey: When ``key`` is not a UUID.
    """
    if _UUID_PATTERN.fullmatch(key) is None:
        raise InvalidKey(f"key {key!r} is not a UUID")
    return key


class Request(BaseModel):
    """One newline-terminated request from the CLI."""

    op: Literal["get", "reverse", "reverse_near", "set", "unset", "status"]
    key: str | None = None
    value: str | None = None

    @field_validator("key")
    @classmethod
    def _key_is_a_uuid(cls, value: str | None) -> str | None:
        """Reject a key that is not a UUID, which the sops path interpolates."""
        if value is None:
            return None
        return require_key(value)


class Response(BaseModel):
    """One newline-terminated response from the daemon."""

    ok: bool
    data: str | list[str] | None = None
    error: str | None = None


class _UnixServer(Protocol):
    """Server surface used by :func:`serve` on POSIX platforms."""

    def __init__(self, server_address: str, handler: type[BaseRequestHandler]) -> None:
        """Bind the server to a socket path."""

    def __enter__(self) -> Self:
        """Enter the server's cleanup scope."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None:
        """Close the server on scope exit."""
        return None

    def serve_forever(self) -> None:
        """Serve requests until shutdown is called."""

    def shutdown(self) -> None:
        """Stop the serving loop from another thread."""


"""Typeshed omits the POSIX-only class on Windows; the runtime call is unchanged."""
_UnixStreamServer = cast("type[_UnixServer]", vars(socketserver)["UnixStreamServer"])


@dataclass
class _State:
    """Decrypted values and the timestamps that bound their lifetime."""

    values: dict[str, str]
    mtime_ns: int
    started: float
    touched: float
    locked: bool = False


def _fallback_socket_path() -> Path:
    """Return the per-user cache socket path, used when no runtime directory is set."""
    cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(cache) if cache else Path.home() / ".cache"
    return base / "ledger" / "secrets.sock"


def socket_path() -> Path:
    """Return the socket path, preferring the owner's runtime directory.

    ``XDG_RUNTIME_DIR`` comes first because the OS creates that directory per
    login and removes it afterwards. The cache directory is the fallback because
    it is stable for one user and does not move with ``TMPDIR``, which rules out
    a client inside a sandbox and a daemon outside it computing two paths; any
    other mismatch between the two is printed by the client that cannot connect.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "ledger-secrets.sock"
    return _fallback_socket_path()


def _decrypt(runner: Callable[..., str], file: str) -> dict[str, str]:
    """Decrypt the mapping once and validate the JSON as string pairs."""
    text = runner(["sops", "--decrypt", "--output-type", "json", file])
    return TypeAdapter(dict[str, str]).validate_json(text)


def _refresh_or_refusal(
    state: _State,
    runner: Callable[..., str],
    file: str,
    *,
    error: str = _REFRESH_FAILED,
) -> Response | None:
    """Refresh the cached values, or return the refusal a failed decrypt earns.

    Nothing in ``state`` changes until the decrypt and the stat both succeed, so a
    refusal leaves the previous values in place and the next request retries.
    ``error`` is the text the caller's reader needs, which names the write a ``set``
    or an ``unset`` already applied.
    """
    try:
        fresh = _decrypt(runner, file)
        mtime_ns = os.stat(file).st_mtime_ns
    except (CalledProcessError, OSError, ValueError):
        return Response(ok=False, error=error)
    state.values.clear()
    state.values.update(fresh)
    state.mtime_ns = mtime_ns
    return None


def _refresh_if_stale(
    state: _State, runner: Callable[..., str], file: str
) -> Response | None:
    """Refresh the cache when the mapping changed, or return the refusal that earns.

    The stat that decides whether a refresh is due can fail the way the reload does, so
    it answers the same refusal rather than escaping the handler.
    """
    try:
        changed = os.stat(file).st_mtime_ns != state.mtime_ns
    except OSError:
        return Response(ok=False, error=_REFRESH_FAILED)
    if not changed:
        return None
    return _refresh_or_refusal(state, runner, file)


def _dispatch(
    request: Request,
    state: _State,
    runner: Callable[..., str],
    file: str,
) -> Response:
    """Answer one validated request against the current in-memory values."""
    if request.op == "status":
        return Response(ok=True, data="unlocked")

    if request.op == "get":
        if request.key is None:
            return Response(ok=False, error="missing key")
        value = state.values.get(request.key)
        if value is None:
            return Response(ok=False, error="unknown key")
        return Response(ok=True, data=value)

    if request.op == "reverse":
        if request.value is None:
            return Response(ok=False, error="missing value")
        keys = [key for key, value in state.values.items() if value == request.value]
        return Response(ok=True, data=keys)

    if request.op == "reverse_near":
        if request.value is None:
            return Response(ok=False, error="missing value")
        rows, total = near_matches(request.value, state.values)
        data = [f"{key} {percentage} {length}" for key, percentage, length in rows]
        if total > len(rows):
            data.append(f"total {total} shown {len(rows)}")
        return Response(ok=True, data=data)

    if request.op == "set":
        if request.key is None or request.value is None:
            return Response(ok=False, error="missing key or value")
        try:
            runner(
                ["sops", "set", file, f'["{request.key}"]', "--value-stdin"],
                input=request.value,
            )
        except (CalledProcessError, OSError):
            return Response(ok=False, error="write failed")
        refusal = _refresh_or_refusal(
            state, runner, file, error="write applied, refresh failed"
        )
        return Response(ok=True) if refusal is None else refusal

    if request.key is None:
        return Response(ok=False, error="missing key")
    try:
        runner(["sops", "unset", file, f'["{request.key}"]'])
    except (CalledProcessError, OSError):
        return Response(ok=False, error="write failed")
    refusal = _refresh_or_refusal(
        state, runner, file, error="write applied, refresh failed"
    )
    return Response(ok=True) if refusal is None else refusal


def _daemon_is_serving(path: Path) -> bool:
    """Return True when a daemon answers on ``path``, and False when nothing listens.

    Raises:
        OSError: When the probe fails for any reason other than a refused connection.
    """
    with socket_module.socket(_AF_UNIX, socket_module.SOCK_STREAM) as probe:
        probe.settimeout(_PROBE_TIMEOUT)
        try:
            probe.connect(fspath(path))
        except ConnectionRefusedError:
            return False
    return True


def _remove_stale_socket(path: Path) -> None:
    """Remove a dead daemon's socket, refusing to disturb a file or a live daemon.

    Raises:
        OSError: When ``path`` holds a non-socket entry or a running daemon's socket.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not S_ISSOCK(mode):
        raise OSError(f"{path} exists and is not a socket")
    if _daemon_is_serving(path):
        raise OSError(f"{path} is in use by a running daemon")
    path.unlink()


def serve(
    path: PathLike[str],
    *,
    file: PathLike[str],
    runner: Callable[..., str],
    clock: Callable[[], float],
    idle: float = 600,
    hard: float = 7200,
) -> None:
    """Decrypt once, then serve bounded reads and owner-mediated writes.

    A missing socket directory is created only for the fallback path, and only
    after the decrypt succeeds, so a broken ``XDG_RUNTIME_DIR`` still fails
    loudly at bind and a start that refuses leaves no directory behind.
    """
    file_name = fspath(file)
    socket_file = Path(fspath(path))
    started = clock()
    state = _State(
        values=_decrypt(runner, file_name),
        mtime_ns=os.stat(file_name).st_mtime_ns,
        started=started,
        touched=started,
    )
    if socket_file == _fallback_socket_path():
        socket_file.parent.mkdir(parents=True, exist_ok=True)
    _remove_stale_socket(socket_file)

    state_lock = Lock()
    stopping = Event()
    stop_lock = Lock()
    stop_requested = False
    server: _UnixServer

    def request_shutdown() -> None:
        """Stop the server from a daemon thread so serve_forever never deadlocks."""
        nonlocal stop_requested
        stopping.set()
        with stop_lock:
            if stop_requested:
                return
            stop_requested = True
        Thread(target=server.shutdown, daemon=True).start()

    def watch_expiry() -> None:
        """Clear the values and stop the server once an idle or hard window closes."""
        while not stopping.wait(_EXPIRY_INTERVAL):
            now = clock()
            with state_lock:
                expired = (
                    state.locked
                    or now - state.touched >= idle
                    or now - state.started >= hard
                )
                if not expired:
                    continue
                state.locked = True
                state.values.clear()
            request_shutdown()
            return

    class Handler(BaseRequestHandler):
        """Read one JSON line and write one JSON line for each connection."""

        @override
        def handle(self) -> None:
            """Validate the request, apply the timeout rules, and respond."""
            self.request.settimeout(_READ_TIMEOUT)
            stream = self.request.makefile("rb")
            try:
                line = stream.readline()
            except TimeoutError:
                return
            finally:
                stream.close()
            if not line:
                return
            should_stop = False
            try:
                request = Request.model_validate_json(line.decode("utf-8"))
            except ValueError:
                response = Response(ok=False, error="bad request")
            else:
                now = clock()
                with state_lock:
                    if (
                        state.locked
                        or now - state.touched >= idle
                        or now - state.started >= hard
                    ):
                        state.locked = True
                        state.values.clear()
                        response = Response(ok=False, error="locked")
                        should_stop = True
                    else:
                        state.touched = now
                        refusal = _refresh_if_stale(state, runner, file_name)
                        if refusal is None:
                            response = _dispatch(request, state, runner, file_name)
                        else:
                            response = refusal
            try:
                self.request.sendall(
                    (response.model_dump_json() + "\n").encode("utf-8")
                )
            # A client that disconnects after its request is not an error.
            except OSError:
                pass
            if should_stop:
                request_shutdown()

    watch = Thread(target=watch_expiry, daemon=True)
    with _UnixStreamServer(fspath(socket_file), Handler) as server:
        os.chmod(socket_file, 0o600)
        watch.start()
        try:
            server.serve_forever()
        finally:
            stopping.set()
            watch.join()
