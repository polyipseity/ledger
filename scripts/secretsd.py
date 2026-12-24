#!/usr/bin/env python
"""Daemon that holds decrypted mapping values in memory for a bounded window.

Value commands in :mod:`scripts.secrets` auto-start this process and replace a
locked or expired one after it stops. It decrypts once with the caller's
available sops identity, refreshes when the mapping changes, clears its values
and exits after 600 seconds idle or 7200 seconds from start, and reaches
agents over a private loopback endpoint file. Agents never receive the
identity or the whole file.
"""

import fcntl
import os
import re
import socketserver
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from json import dumps
from os import PathLike, fspath
from pathlib import Path
from secrets import compare_digest, token_hex
from socketserver import BaseRequestHandler
from stat import S_ISREG
from subprocess import CalledProcessError
from tempfile import mkstemp
from threading import Event, Lock, Thread
from time import sleep
from types import TracebackType
from typing import Literal, Protocol, Self, cast, override

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator

from .utils.secret_index import near_matches, prefix_matches, suffix_matches

"""Public symbols exported by this module."""
__all__ = (
    "DETACHED_ENV",
    "Endpoint",
    "InvalidKey",
    "Request",
    "Response",
    "endpoint_path",
    "require_key",
    "serve",
)

"""Repository root that holds the private daemon endpoint directory."""
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

"""Endpoint file published by the running daemon inside this checkout."""
_ENDPOINT_PATH = _REPOSITORY_ROOT / ".cache" / "ledger" / "daemon.json"

"""Loopback host the daemon binds and clients connect to."""
_LOOPBACK = "127.0.0.1"

"""Name of the startup lock file kept beside the endpoint file."""
_LOCK_FILE_NAME = "daemon.lock"

"""Name of the lifetime owner lock file held by a serving daemon."""
_OWNER_LOCK_FILE_NAME = "daemon.alive.lock"

"""Attempts to acquire the owner lock despite a concurrent liveness probe."""
_OWNER_LOCK_ATTEMPTS = 20

"""Seconds between owner lock attempts while a concurrent probe holds it."""
_OWNER_LOCK_RETRY_INTERVAL = 0.005

"""Seconds a connection has to deliver its request line before it is closed."""
_READ_TIMEOUT = 5.0

"""Seconds between proactive checks for the idle and hard windows."""
_EXPIRY_INTERVAL = 1.0

"""The only key shape a request may carry, because sops reads it as a path."""
_UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

"""Response text a reload failure earns, unless the caller names its own."""
_REFRESH_FAILED = "refresh failed"

"""Environment flag telling a spawned daemon its stderr is a detached temp file."""
DETACHED_ENV: str = "LEDGER_SECRETS_DETACHED"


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

    op: Literal[
        "get",
        "reverse",
        "reverse_near",
        "reverse_prefix",
        "reverse_suffix",
        "set",
        "unset",
        "status",
    ]
    key: str | None = None
    value: str | None = None

    @field_validator("key")
    @classmethod
    def _key_is_a_uuid(cls, value: str | None) -> str | None:
        """Reject a key that is not a UUID, which the sops path interpolates."""
        if value is None:
            return None
        return require_key(value)


class Endpoint(BaseModel):
    """Loopback listener port and bearer token published in the endpoint file."""

    port: int = Field(ge=1, le=65535)
    token: str = Field(min_length=1)


class Response(BaseModel):
    """One newline-terminated response from the daemon."""

    ok: bool
    data: str | list[str] | None = None
    error: str | None = None


class _Envelope(BaseModel):
    """Token-authenticated wire frame carrying one request."""

    token: str
    request: Request


class _TcpServer(Protocol):
    """Server surface used by :func:`serve` over loopback TCP."""

    @property
    def server_address(self) -> tuple[str, int]:
        """Return the bound loopback address."""

    def __init__(
        self, server_address: tuple[str, int], handler: type[BaseRequestHandler]
    ) -> None:
        """Bind the server to a loopback address."""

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

    def server_close(self) -> None:
        """Close the listening socket."""


"""Cast the runtime TCP server class to the structural server protocol."""
_TCPServer = cast("type[_TcpServer]", vars(socketserver)["TCPServer"])


@dataclass
class _State:
    """Decrypted values and the timestamps that bound their lifetime."""

    values: dict[str, str]
    mtime_ns: int
    started: float
    touched: float
    locked: bool = False


def _expired(state: _State, now: float, idle: float, hard: float) -> bool:
    """Report whether the state is locked or an idle or hard window has closed."""
    return state.locked or now - state.touched >= idle or now - state.started >= hard


def endpoint_path() -> Path:
    """Return the repo-local endpoint file the daemon publishes and clients read."""
    return _ENDPOINT_PATH


def _read_endpoint(path: Path) -> Endpoint | None:
    """Parse the endpoint file, returning None when it is absent or corrupt."""
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, ValueError):
        return None
    try:
        return Endpoint.model_validate_json(text)
    except ValueError:
        return None


def _refuse_non_regular(path: Path) -> None:
    """Refuse an existing endpoint path that is not a regular file.

    Raises:
        OSError: When ``path`` exists and is not a regular file.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not S_ISREG(mode):
        raise OSError(f"{path} exists and is not a regular file")


@contextmanager
def _startup_lock(lock_file: Path) -> Iterator[None]:
    """Hold an exclusive startup flock so one daemon claims the endpoint."""
    flock = cast("Callable[[int, int], None]", vars(fcntl)["flock"])
    lock_ex = cast(int, vars(fcntl)["LOCK_EX"])
    lock_un = cast(int, vars(fcntl)["LOCK_UN"])
    descriptor = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b") as handle:
        flock(handle.fileno(), lock_ex)
        try:
            yield
        finally:
            flock(handle.fileno(), lock_un)


def _acquire_owner_lock(lock_file: Path) -> int | None:
    """Hold a non-blocking exclusive owner flock for the daemon lifetime.

    A client liveness probe briefly takes the same lock, so a blocked try is
    retried at a short interval a bounded number of times before refusing.

    Returns:
        The open lock descriptor, or None when another daemon owns the lock.
    """
    flock = cast("Callable[[int, int], None]", vars(fcntl)["flock"])
    lock_ex = cast(int, vars(fcntl)["LOCK_EX"])
    lock_nb = cast(int, vars(fcntl)["LOCK_NB"])
    descriptor = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        for attempt in range(_OWNER_LOCK_ATTEMPTS):
            try:
                flock(descriptor, lock_ex | lock_nb)
            except BlockingIOError:
                if attempt + 1 < _OWNER_LOCK_ATTEMPTS:
                    sleep(_OWNER_LOCK_RETRY_INTERVAL)
                continue
            return descriptor
    except BaseException:
        os.close(descriptor)
        raise
    os.close(descriptor)
    return None


def _write_endpoint(path: Path, endpoint: Endpoint) -> None:
    """Write ``endpoint`` atomically to ``path`` with mode 0600."""
    descriptor, temp_name = mkstemp(
        dir=fspath(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(endpoint.model_dump_json() + "\n")
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, fspath(path))
    except BaseException:
        with suppress(OSError):
            os.unlink(temp_name)
        raise


def _decrypt(runner: Callable[..., str], file: str) -> dict[str, str]:
    """Decrypt the mapping once and validate the JSON as string pairs.

    Raises:
        ValueError: When the decrypted document is not a JSON string map, with
            a fixed message so decrypted input never reaches stderr.
    """
    text = runner(["sops", "--decrypt", "--output-type", "json", file])
    try:
        return TypeAdapter(dict[str, str]).validate_json(text)
    except ValidationError as exc:
        raise ValueError("decrypted mapping is not a JSON string map") from exc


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


def _mapping_is_sorted(values: dict[str, str]) -> bool:
    """Report whether the mapping's keys already appear in ascending order."""
    return list(values) == sorted(values)


def _sort_mapping(runner: Callable[..., str], file: str) -> Response | None:
    """Sort the encrypted mapping through its editor, or return the refusal.

    The daemon's editor module reads and rewrites only the decrypted temporary
    file sops hands it, and never prints a value.
    """
    editor = f'"{sys.executable}" -m scripts.sort_mapping'
    try:
        runner(
            [
                "/usr/bin/env",
                f"SOPS_EDITOR={editor}",
                "sops",
                "edit",
                file,
            ]
        )
    except (CalledProcessError, OSError):
        return Response(ok=False, error="write applied, sort failed")
    return None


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

    if request.op == "reverse_prefix":
        if request.value is None:
            return Response(ok=False, error="missing value")
        keys = list(prefix_matches(request.value, state.values))
        return Response(ok=True, data=keys)

    if request.op == "reverse_suffix":
        if request.value is None:
            return Response(ok=False, error="missing value")
        keys = list(suffix_matches(request.value, state.values))
        return Response(ok=True, data=keys)

    if request.op == "set":
        if request.key is None or request.value is None:
            return Response(ok=False, error="missing key or value")
        updated = dict(state.values)
        updated[request.key] = request.value
        try:
            runner(
                ["sops", "set", file, f'["{request.key}"]', "--value-stdin"],
                input=dumps(request.value),
            )
        except (CalledProcessError, OSError):
            return Response(ok=False, error="write failed")
        if not _mapping_is_sorted(updated):
            failure = _sort_mapping(runner, file)
            if failure is not None:
                return failure
        refusal = _refresh_or_refusal(
            state, runner, file, error="write applied, refresh failed"
        )
        return Response(ok=True) if refusal is None else refusal

    if request.key is None:
        return Response(ok=False, error="missing key")
    if request.key not in state.values:
        return Response(ok=False, error="unknown key")
    updated = dict(state.values)
    del updated[request.key]
    try:
        runner(["sops", "unset", file, f'["{request.key}"]'])
    except (CalledProcessError, OSError):
        return Response(ok=False, error="write failed")
    if not _mapping_is_sorted(updated):
        failure = _sort_mapping(runner, file)
        if failure is not None:
            return failure
    refusal = _refresh_or_refusal(
        state, runner, file, error="write applied, refresh failed"
    )
    return Response(ok=True) if refusal is None else refusal


def _claim_server(
    endpoint_file: Path, handler: type[BaseRequestHandler]
) -> tuple[_TcpServer, Endpoint, int]:
    """Bind a loopback server, publish its endpoint, and hold the owner lock.

    Raises:
        OSError: When another daemon owns the lifetime lock or the endpoint
            path is not a regular file.
    """
    directory = endpoint_file.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    with _startup_lock(directory / _LOCK_FILE_NAME):
        _refuse_non_regular(endpoint_file)
        owner = _acquire_owner_lock(directory / _OWNER_LOCK_FILE_NAME)
        if owner is None:
            raise OSError("another daemon is already running")
        try:
            server = _TCPServer((_LOOPBACK, 0), handler)
            try:
                endpoint = Endpoint(port=server.server_address[1], token=token_hex(32))
                _write_endpoint(endpoint_file, endpoint)
            except BaseException:
                server.server_close()
                raise
        except BaseException:
            os.close(owner)
            raise
        return server, endpoint, owner


def _remove_endpoint_unlocked(endpoint_file: Path, endpoint: Endpoint) -> None:
    """Remove the endpoint file only while it still names this daemon."""
    try:
        current = _read_endpoint(endpoint_file)
    except OSError:
        return
    if current != endpoint:
        return
    with suppress(OSError):
        endpoint_file.unlink()


def _remove_endpoint(endpoint_file: Path, endpoint: Endpoint) -> None:
    """Remove the endpoint file under the startup lock while it names this daemon."""
    with _startup_lock(endpoint_file.parent / _LOCK_FILE_NAME):
        _remove_endpoint_unlocked(endpoint_file, endpoint)


def _release_endpoint(endpoint_file: Path, endpoint: Endpoint, owner: int) -> None:
    """Remove this daemon's endpoint and close its owner fd under the startup lock.

    Endpoint removal and the owner close both happen while the startup lock is
    held, so a competing start never observes an endpoint-less owner still
    alive. A vanished endpoint directory makes acquiring the startup lock raise
    an OSError; no endpoint remains to remove then, so the owner fd still closes
    and a clean exit stays clean. A failed owner close propagates after the
    fallback close attempt.
    """
    owner_closed = False
    lock = _startup_lock(endpoint_file.parent / _LOCK_FILE_NAME)
    try:
        try:
            lock.__enter__()
        except OSError:
            # A vanished endpoint directory leaves no endpoint to remove; the
            # outer finally still closes the owner fd so a clean exit stays clean.
            pass
        else:
            try:
                _remove_endpoint_unlocked(endpoint_file, endpoint)
                os.close(owner)
                owner_closed = True
            finally:
                lock.__exit__(None, None, None)
    finally:
        if not owner_closed:
            with suppress(OSError):
                os.close(owner)


class _Shutdown:
    """Run a server stop callback at most once after shutdown is requested."""

    _target: Callable[[], None]
    _lock: Lock
    _event: Event

    def __init__(self, target: Callable[[], None]) -> None:
        """Store the stop callback and begin with shutdown unrequested."""
        self._target = target
        self._lock = Lock()
        self._event = Event()

    def request(self) -> None:
        """Run the stop callback once in a daemon thread."""
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
        Thread(target=self._target, daemon=True).start()

    def stop(self) -> None:
        """Record shutdown without running the callback or waiting for it."""
        with self._lock:
            self._event.set()

    def wait(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for shutdown to be requested or stopped."""
        return self._event.wait(timeout)


def _detach_stderr() -> None:
    """Point fd 2 at the null device so a detached daemon's stderr is discarded."""
    descriptor = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(descriptor, 2)
    finally:
        if descriptor != 2:
            os.close(descriptor)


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

    The endpoint directory is created only after the decrypt succeeds, so a
    refused start leaves no directory behind. Startup is serialized by
    ``daemon.lock``, and a serving daemon holds ``daemon.alive.lock`` for its
    lifetime, so a competing start refuses while an owner lives. Detached
    stderr is redirected to the null device after publication.
    """
    file_name = fspath(file)
    endpoint_file = Path(fspath(path))
    started = clock()
    values = _decrypt(runner, file_name)
    mtime_ns = os.stat(file_name).st_mtime_ns
    state = _State(
        values=values,
        mtime_ns=mtime_ns,
        started=started,
        touched=started,
    )

    state_lock = Lock()
    server_token = ""

    class Handler(BaseRequestHandler):
        """Read one JSON envelope line and write one JSON line per connection."""

        @override
        def handle(self) -> None:
            """Validate the envelope, apply the timeout rules, and respond."""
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
                envelope = _Envelope.model_validate_json(line.decode("utf-8"))
            except ValueError:
                response = Response(ok=False, error="bad request")
            else:
                if not compare_digest(
                    envelope.token.encode("utf-8"), server_token.encode("ascii")
                ):
                    response = Response(ok=False, error="unauthorized")
                else:
                    request = envelope.request
                    now = clock()
                    with state_lock:
                        if _expired(state, now, idle, hard):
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
            # A client that disconnects after its request is not an error.
            try:
                self.request.sendall(
                    (response.model_dump_json() + "\n").encode("utf-8")
                )
            except OSError:
                pass
            if should_stop:
                shutdown.request()

    server, endpoint, owner = _claim_server(endpoint_file, Handler)
    try:
        with server:
            server_token = endpoint.token
            shutdown = _Shutdown(server.shutdown)
            if os.environ.get(DETACHED_ENV) == "1":
                _detach_stderr()

            def watch_expiry() -> None:
                """Clear the values and stop the server once an idle or hard window closes."""
                while not shutdown.wait(_EXPIRY_INTERVAL):
                    now = clock()
                    with state_lock:
                        if not _expired(state, now, idle, hard):
                            continue
                        state.locked = True
                        state.values.clear()
                    shutdown.request()
                    return

            watch = Thread(target=watch_expiry, daemon=True)
            watch.start()
            try:
                server.serve_forever()
            finally:
                shutdown.stop()
                watch.join()
    finally:
        _release_endpoint(endpoint_file, endpoint, owner)
