#!/usr/bin/env python
"""Agent-facing command surface for the encrypted key mapping.

Keys are readable without any identity because SOPS leaves YAML keys in
plaintext, so ``list`` and ``grep`` read the encrypted file directly and never
call ``sops``. Value-dependent commands (``get``, ``reverse``, ``reverse
--near``, ``reverse --prefix``, ``reverse --suffix``, ``set``, ``unset``, and
``status``) speak one JSON line at a time to the daemon in
:mod:`scripts.secretsd`; they do not decrypt anything themselves. ``reverse
--prefix`` and ``reverse --suffix`` match literal value edges of at least four
characters and print keys only. ``reverse --near`` scores values from six
characters and prints key score length rows.
When no daemon holds the lifetime owner lock, or the daemon answers ``locked``
before it stops, a command waits for any old daemon to release the lock, spawns
a replacement once it has, and retries once. The replacement decrypts once with the caller's available identity and
clears its values when the daemon's idle or hard window closes. Exit 0 is
success, 1 a daemon refusal, 2 a usage error, 3 an unavailable daemon or I/O
failure, and 4 a retried request that is still locked. A malformed response
exits 3 with an `error:` line, including a malformed retry response. When
``list`` or ``grep`` cannot read the mapping, it exits 3 with an `error:` line.
A failed start prints the pause line and the endpoint path with its error,
exiting 3. A retry that cannot connect prints the same two lines. If a retry
is still locked, it prints the pause line and exits 4. ``daemon`` prints the
pause line and an `error:` line, exiting 3, when it cannot serve.
"""

import fcntl
import os
import re
import sys
from argparse import ArgumentParser, Namespace
from collections.abc import Callable, Sequence
from contextlib import suppress
from json import dumps
from os import PathLike, environ, fspath
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket
from subprocess import DEVNULL, CalledProcessError, Popen, TimeoutExpired, run
from tempfile import TemporaryFile
from time import monotonic, sleep
from typing import Literal, Protocol, TextIO, cast

from pydantic import ValidationError

from . import secretsd
from .utils.secret_index import read_keys

"""Public symbols exported by this module."""
__all__ = (
    "MAPPING_FILE",
    "daemon_main",
    "get_main",
    "grep_main",
    "list_main",
    "main",
    "parser",
    "reverse_main",
    "set_main",
    "status_main",
    "unset_main",
)

"""Tracked encrypted mapping, whose keys are readable without an identity."""
MAPPING_FILE = Path(__file__).resolve().parents[1] / "secrets" / "mappings.yml"

"""Repository root used as the working directory for a spawned daemon."""
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

"""Exact refusal printed when values are unavailable."""
PAUSE_LINE = (
    "Values are unavailable. Automatic start and retry did not unlock them; "
    "pause and ask the owner to check the daemon identity, endpoint access, "
    "and state."
)

"""Seconds a client request may spend connecting, sending, or receiving."""
_CLIENT_TIMEOUT = 30.0

"""Seconds between shutdown, readiness, and spawn checks."""
_POLL_INTERVAL = 0.05

"""Seconds a client waits for a shutting-down daemon to release ownership."""
_SHUTDOWN_TIMEOUT = 5.0

"""Seconds a spawned daemon has to start answering."""
_STARTUP_TIMEOUT = 30.0

"""Seconds a terminated child gets to exit before it is killed."""
_REAP_TIMEOUT = 5.0

"""Wire operation names one reverse lookup may request."""
_ReverseOp = Literal["reverse", "reverse_near", "reverse_prefix", "reverse_suffix"]


def _run_sops(args: list[str], input: str | None = None) -> str:
    """Run sops with UTF-8 text streams and return its stdout."""
    completed = run(
        args,
        input=input,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return completed.stdout


def _print_error(message: str) -> None:
    """Write an `error:` line to stderr, whether the message is one line or several."""
    print(f"error: {message}", file=sys.stderr)


def list_main(file: PathLike[str] | None = None, *, out: TextIO | None = None) -> int:
    """Print every UUID key in the encrypted mapping, one per line."""
    stream = sys.stdout if out is None else out
    source = MAPPING_FILE if file is None else file
    try:
        text = Path(source).read_text(encoding="utf-8")
        keys = read_keys(text)
    # ValueError covers undecodable bytes, unparsed YAML, and a document of the
    # wrong shape, so one handler reports every unreadable mapping.
    except (OSError, ValueError) as exc:
        _print_error(str(exc))
        return 3
    for key in keys:
        print(key, file=stream)
    return 0


def grep_main(
    pattern: str,
    file: PathLike[str] | None = None,
    *,
    out: TextIO | None = None,
) -> int:
    """Print only the mapping keys whose names match a regex."""
    stream = sys.stdout if out is None else out
    try:
        expression = re.compile(pattern)
    except re.error as exc:
        _print_error(str(exc))
        return 2
    source = MAPPING_FILE if file is None else file
    try:
        text = Path(source).read_text(encoding="utf-8")
        keys = read_keys(text)
    # ValueError covers undecodable bytes, unparsed YAML, and a document of the
    # wrong shape, so one handler reports every unreadable mapping.
    except (OSError, ValueError) as exc:
        _print_error(str(exc))
        return 3
    for key in keys:
        if expression.search(key):
            print(key, file=stream)
    return 0


def _print_data(data: str | list[str] | None, *, out: TextIO) -> None:
    """Print only the values the daemon returned, never a local guess."""
    if isinstance(data, str):
        print(data, file=out)
    elif isinstance(data, list):
        for row in data:
            print(row, file=out)


def _load_endpoint(address: PathLike[str]) -> secretsd.Endpoint:
    """Read the daemon endpoint published at ``address``.

    Raises:
        OSError: When the endpoint file cannot be read or is not a valid endpoint.
    """
    try:
        text = Path(address).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise OSError("endpoint file is not a valid endpoint") from None
    try:
        return secretsd.Endpoint.model_validate_json(text)
    except ValidationError:
        raise OSError("endpoint file is not a valid endpoint") from None


def _frame(token: str, request: secretsd.Request) -> bytes:
    """Build one newline-terminated token envelope for ``request``."""
    frame = dumps(
        {"token": token, "request": request.model_dump(mode="json")},
        separators=(",", ":"),
    )
    return (frame + "\n").encode("utf-8")


def _exchange(request: secretsd.Request, address: PathLike[str]) -> secretsd.Response:
    """Send one enveloped request to ``address`` and return its response.

    Raises:
        OSError: When the endpoint cannot be read or the connection fails.
        ValueError: When the daemon answers with bytes that are not a response.
    """
    endpoint = _load_endpoint(address)
    with socket(AF_INET, SOCK_STREAM) as client:
        client.settimeout(_CLIENT_TIMEOUT)
        client.connect(("127.0.0.1", endpoint.port))
        client.sendall(_frame(endpoint.token, request))
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(4096)
            if not chunk:
                raise ConnectionError("daemon closed the connection before answering")
            raw += chunk
    try:
        return secretsd.Response.model_validate_json(raw.decode("utf-8"))
    except ValueError as exc:
        raise ValueError("daemon sent a malformed response") from exc


def _owner_lock_path(address: PathLike[str]) -> Path:
    """Return the lifetime owner lock path beside the endpoint at ``address``."""
    return Path(fspath(address)).parent / secretsd._OWNER_LOCK_FILE_NAME


def _owner_alive(address: PathLike[str]) -> bool:
    """Report whether a live daemon holds the lifetime owner lock.

    The lock is opened read-only and tried with a non-blocking exclusive
    flock: a blocked try means a live owner, a granted lock is unlocked and
    closed as no owner, and a missing or unopenable lock file means no owner.
    """
    flock = cast("Callable[[int, int], None]", vars(fcntl)["flock"])
    lock_ex = cast(int, vars(fcntl)["LOCK_EX"])
    lock_nb = cast(int, vars(fcntl)["LOCK_NB"])
    lock_un = cast(int, vars(fcntl)["LOCK_UN"])
    try:
        descriptor = os.open(_owner_lock_path(address), os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            flock(descriptor, lock_ex | lock_nb)
        except BlockingIOError:
            return True
        except OSError:
            return False
        with suppress(OSError):
            flock(descriptor, lock_un)
        return False
    finally:
        os.close(descriptor)


def _wait_until_stopped(address: PathLike[str], timeout: float | None = None) -> bool:
    """Wait for a shutting-down daemon to release its lifetime owner lock.

    Returns True when no daemon owns the lifetime lock beside ``address``, and
    False when an owner still holds it after ``timeout`` seconds, which
    defaults to ``_SHUTDOWN_TIMEOUT``.
    """
    deadline = monotonic() + (_SHUTDOWN_TIMEOUT if timeout is None else timeout)
    while _owner_alive(address):
        if monotonic() >= deadline:
            return False
        sleep(_POLL_INTERVAL)
    return True


def _first_line(text: str) -> str:
    """Return the first non-empty stripped line of ``text``, or an empty string."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


class _CapturedStderr(Protocol):
    """Binary stream surface read back from a child's stderr capture."""

    def seek(self, offset: int, whence: int = 0, /) -> int:
        """Move the read position and return the new offset."""

    def read(self) -> bytes:
        """Read the remaining captured bytes."""


def _read_stderr(stderr_file: _CapturedStderr) -> str:
    """Return the first non-empty line captured from the child's stderr."""
    stderr_file.seek(0)
    text = stderr_file.read().decode("utf-8", errors="replace")
    return _first_line(text)


def _reap(child: Popen[bytes]) -> None:
    """Terminate a child, wait briefly, and kill it if it does not exit."""
    with suppress(OSError):
        child.terminate()
    try:
        child.wait(timeout=_REAP_TIMEOUT)
    except TimeoutExpired:
        with suppress(OSError):
            child.kill()
        with suppress(OSError, TimeoutExpired):
            child.wait(timeout=_REAP_TIMEOUT)


def _fresh_endpoint_published(
    address: PathLike[str], previous: secretsd.Endpoint | None
) -> bool:
    """Report whether a valid endpoint different from ``previous`` is published.

    An absent or corrupt endpoint before the spawn leaves no ``previous``
    value, so any valid endpoint is fresh; a valid one must differ.
    """
    try:
        current = _load_endpoint(address)
    except OSError:
        return False
    return previous is None or current != previous


def _spawn_daemon(address: PathLike[str]) -> str | None:
    """Start the daemon module and return None when a fresh endpoint answers.

    The child runs detached from the caller's session with startup stderr
    written to an unlinked temporary file, so its stderr stays writable after
    the parent closes its copy. The child is marked detached so it stops writing
    to that file once it is ready. When a live daemon already owns the lifetime
    lock and a valid endpoint is published before the spawn, that endpoint is
    accepted without starting a child, because another client's daemon won the
    start race. Otherwise readiness requires a valid endpoint that differs from
    the one present before the spawn, so a pre-existing stale endpoint answered
    by an unrelated listener is not mistaken for the child. A child that exits
    after another client's daemon won the bind race leaves that winner's fresh
    endpoint published, so the client continues with it. A failure returns one
    line naming the failure instead of raising, so the result is one line or
    None.
    """
    if _owner_alive(address):
        try:
            _load_endpoint(address)
        except OSError:
            pass
        else:
            return None
    try:
        previous: secretsd.Endpoint | None = _load_endpoint(address)
    except OSError:
        previous = None
    with TemporaryFile(mode="w+b") as stderr_file:
        try:
            child = Popen(
                [sys.executable, "-m", "scripts.secrets", "daemon"],
                cwd=fspath(_REPOSITORY_ROOT),
                stdin=DEVNULL,
                stdout=DEVNULL,
                stderr=stderr_file,
                start_new_session=True,
                env={**environ, secretsd.DETACHED_ENV: "1"},
            )
        except OSError as exc:
            return _first_line(str(exc)) or "daemon failed to start"
        deadline = monotonic() + _STARTUP_TIMEOUT
        while True:
            if _fresh_endpoint_published(address, previous):
                return None
            code = child.poll()
            if code is not None:
                if _fresh_endpoint_published(address, previous):
                    return None
                stderr = _read_stderr(stderr_file)
                return stderr or f"daemon exited with status {code}"
            if monotonic() >= deadline:
                _reap(child)
                stderr = _read_stderr(stderr_file)
                ready = "daemon did not become ready"
                return f"{ready}: {stderr}" if stderr else ready
            sleep(_POLL_INTERVAL)


def _retry(
    request: secretsd.Request,
    address: PathLike[str],
    stream: TextIO,
) -> secretsd.Response | None:
    """Wait for a stopping daemon to release ownership, spawn one, and retry once.

    Returns the retried response, or None after printing a start, connection,
    or malformed-response failure that exits 3.
    """
    if _wait_until_stopped(address):
        start_error = _spawn_daemon(address)
        if start_error is not None:
            print(PAUSE_LINE, file=stream)
            print(
                f"daemon at {fspath(address)} failed: {start_error}",
                file=stream,
            )
            return None
    try:
        return _exchange(request, address)
    except ValueError as exc:
        _print_error(str(exc))
        return None
    except OSError as exc:
        detail = _first_line(str(exc)) or "connection failed"
        print(PAUSE_LINE, file=stream)
        print(f"daemon at {fspath(address)} failed: {detail}", file=stream)
        return None


def _send(
    request: secretsd.Request,
    *,
    path: PathLike[str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Send one request, starting or replacing the daemon when needed.

    When no daemon owns the lifetime lock, or a live daemon fails to answer or
    answers locked, wait for any shutting-down daemon to release ownership,
    spawn a replacement when no owner remains, and retry once. Exit 0 is
    success, 1 a daemon refusal, 3 an unavailable daemon or I/O failure, and 4
    a retried request that is still locked.
    """
    stream = sys.stdout if out is None else out
    address = secretsd.endpoint_path() if path is None else path
    response: secretsd.Response | None = None
    if _owner_alive(address):
        try:
            response = _exchange(request, address)
        except ValueError as exc:
            _print_error(str(exc))
            return 3
        except OSError:
            response = None
    if response is None or response.error == "locked":
        retried = _retry(request, address, stream)
        if retried is None:
            return 3
        response = retried
    if response.error == "locked":
        print(PAUSE_LINE, file=stream)
        return 4
    if not response.ok:
        _print_error(str(response.error))
        return 1
    _print_data(response.data, out=stream)
    return 0


def get_main(
    key: str,
    *,
    path: PathLike[str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Print the one value the daemon holds for an exact key."""
    key = secretsd.require_key(key)
    return _send(secretsd.Request(op="get", key=key), path=path, out=out)


def _reverse_op(*, near: bool, prefix: bool, suffix: bool) -> _ReverseOp:
    """Return the one wire op the selected reverse mode names.

    Raises:
        ValueError: When more than one mode is selected.
    """
    modes = [
        name
        for name, enabled in (("near", near), ("prefix", prefix), ("suffix", suffix))
        if enabled
    ]
    if len(modes) > 1:
        raise ValueError(
            f"reverse accepts only one of near, prefix, and suffix; got {', '.join(modes)}"
        )
    if near:
        return "reverse_near"
    if prefix:
        return "reverse_prefix"
    if suffix:
        return "reverse_suffix"
    return "reverse"


def reverse_main(
    value: str,
    *,
    near: bool = False,
    prefix: bool = False,
    suffix: bool = False,
    path: PathLike[str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Print keys matching a value exactly, by near score, or by a literal edge.

    Literal edge modes print keys only. ``near`` scores values from six
    characters and prints key score length rows. ``prefix`` and ``suffix``
    match literal value edges of at least four characters and print UUID keys
    only, one per line. Only one mode may be set.
    """
    op = _reverse_op(near=near, prefix=prefix, suffix=suffix)
    return _send(secretsd.Request(op=op, value=value), path=path, out=out)


def set_main(
    key: str,
    *,
    stdin: TextIO | None = None,
    path: PathLike[str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Set one value, read from stdin rather than from argv."""
    key = secretsd.require_key(key)
    source = sys.stdin if stdin is None else stdin
    value = source.readline().rstrip("\n")
    return _send(secretsd.Request(op="set", key=key, value=value), path=path, out=out)


def unset_main(
    key: str,
    *,
    path: PathLike[str] | None = None,
    out: TextIO | None = None,
) -> int:
    """Remove one key through the daemon."""
    key = secretsd.require_key(key)
    return _send(secretsd.Request(op="unset", key=key), path=path, out=out)


def status_main(*, path: PathLike[str] | None = None, out: TextIO | None = None) -> int:
    """Print the daemon's own unlock status.

    A daemon that cannot be reached or started exits 3 through :func:`_send`,
    which names the endpoint path it tried and the error beside the pause line.
    """
    return _send(secretsd.Request(op="status"), path=path, out=out)


def daemon_main(
    *,
    path: PathLike[str] | None = None,
    file: PathLike[str] | None = None,
    runner: Callable[..., str] | None = None,
    clock: Callable[[], float] = monotonic,
) -> int:
    """Serve the value daemon until it locks and stops."""
    address = secretsd.endpoint_path() if path is None else path
    source = MAPPING_FILE if file is None else file
    sops_runner = _run_sops if runner is None else runner
    try:
        secretsd.serve(path=address, file=source, runner=sops_runner, clock=clock)
    except (OSError, ValueError, CalledProcessError) as exc:
        print(PAUSE_LINE)
        _print_error(str(exc))
        return 3
    return 0


def parser() -> ArgumentParser:
    """Build the parser with one required command and no value arguments for set."""
    command_parser = ArgumentParser(
        prog="secrets", description="read and change the decrypted key mapping"
    )
    subcommands = command_parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("list", help="print every key without decrypting")
    grep = subcommands.add_parser("grep", help="filter key names by regex")
    grep.add_argument("pattern", help="regex matched against key names only")
    get = subcommands.add_parser("get", help="print one value through the daemon")
    get.add_argument("key", help="exact UUID key")
    reverse = subcommands.add_parser("reverse", help="find keys for a known value")
    reverse.add_argument("value", help="value to match")
    reverse_mode = reverse.add_mutually_exclusive_group()
    reverse_mode.add_argument(
        "--near",
        action="store_true",
        help="score approximate matches from 6 characters and print rows",
    )
    reverse_mode.add_argument(
        "--prefix",
        action="store_true",
        help="match a literal value prefix of at least 4 characters; print keys",
    )
    reverse_mode.add_argument(
        "--suffix",
        action="store_true",
        help="match a literal value suffix of at least 4 characters; print keys",
    )
    set_command = subcommands.add_parser("set", help="set a value from stdin")
    set_command.add_argument("key", help="exact UUID key")
    unset = subcommands.add_parser("unset", help="remove one key")
    unset.add_argument("key", help="exact UUID key")
    subcommands.add_parser("status", help="print the daemon's status")
    subcommands.add_parser("daemon", help="serve decrypted values")
    return command_parser


def main(argv: Sequence[str]) -> int:
    """Parse one command line and return its exit code."""
    try:
        args: Namespace = parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        return _dispatch(args)
    except secretsd.InvalidKey as exc:
        _print_error(str(exc))
        return 1


def _dispatch(args: Namespace) -> int:
    """Run the subcommand named by ``args`` and return its exit code."""
    command = args.command
    if command == "list":
        return list_main()
    if command == "grep":
        return grep_main(args.pattern)
    if command == "get":
        return get_main(args.key)
    if command == "reverse":
        return reverse_main(
            args.value,
            near=args.near,
            prefix=args.prefix,
            suffix=args.suffix,
        )
    if command == "set":
        return set_main(args.key)
    if command == "unset":
        return unset_main(args.key)
    if command == "status":
        return status_main()
    if command == "daemon":
        return daemon_main()
    return 2


def __main__() -> None:
    """Run the command from sys.argv and exit with its code."""
    raise SystemExit(main(sys.argv[1:]))


if __name__ == "__main__":
    __main__()
