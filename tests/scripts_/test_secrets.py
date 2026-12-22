"""Tests for the agent-facing secrets command in :mod:`scripts.secrets`.

Fixtures use UUID-shaped keys, ``ENC[...]`` placeholders, and synthetic
values. Nothing here decrypts real data, encrypts real data, or inspects
``secrets/mappings.yml``.
"""

import sys
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import IOBase, StringIO
from json import dumps
from os import PathLike, close, dup, fspath, pipe, write
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket
from subprocess import PIPE, CalledProcessError, TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock, Thread
from time import monotonic
from typing import Literal, cast, override

import pytest

from scripts import secrets, secretsd

"""Public symbols exported by this module (none)."""
__all__ = ()

"""SOPS-shaped fixture: two UUID keys, encrypted values, and metadata."""
FIXTURE = Path(__file__).parent.parent / "fixtures" / "secrets" / "mappings.yml"

"""First synthetic UUID key."""
FIRST_KEY = "11111111-1111-1111-1111-111111111111"

"""Second synthetic UUID key."""
SECOND_KEY = "22222222-2222-2222-2222-222222222222"

"""Synthetic value for the first key."""
FIRST_VALUE = "alpha-value-0001"

"""Synthetic value for the second key."""
SECOND_VALUE = "bravo-value-0002"

"""Synthetic token written into fake daemon endpoint files."""
ENDPOINT_TOKEN = "synthetic-endpoint-token"


def _wire(
    op: str,
    key: str | None,
    value: str | None,
    token: str = ENDPOINT_TOKEN,
) -> bytes:
    """Build an expected token-enveloped request line from the protocol fields."""
    frame = dumps(
        {
            "token": token,
            "request": {"op": op, "key": key, "value": value},
        },
        separators=(",", ":"),
    )
    return (frame + "\n").encode("utf-8")


def _assert_unreachable(out: str, path: Path, detail: str) -> None:
    """Assert the pause line and one line naming ``path`` with ``detail``."""
    lines = out.splitlines()
    assert len(lines) == 2, "an unreachable daemon prints the pause line and one more"
    assert lines[0] == secrets.PAUSE_LINE, (
        "the pause line must stay first and unchanged"
    )
    assert lines[1].startswith(f"daemon at {path} failed: "), (
        "the second line must name the endpoint path the client tried"
    )
    assert detail in lines[1], "the second line must carry the error"


def _child_stderr(target: object) -> tuple[int, int | None]:
    """Return a child stderr fd and, for a pipe, the parent reader fd.

    A file target is inherited as the same open file description, so a
    duplicated descriptor stands in for the child's copy. ``PIPE`` becomes a
    real pipe so a regression to a pipe breaks the way it does in production.
    """
    if isinstance(target, int):
        assert target == PIPE, "unexpected stderr descriptor"
        read_fd, write_fd = pipe()
        return write_fd, read_fd
    assert isinstance(target, IOBase), "Popen stderr must be a file the child inherits"
    return dup(target.fileno()), None


def _closed_loopback_port() -> int:
    """Return a loopback port with no listener bound to it."""
    with socket(AF_INET, SOCK_STREAM) as closed:
        closed.bind(("127.0.0.1", 0))
        return closed.getsockname()[1]


def _owner_lock_held(path: Path) -> bool:
    """Report whether a live owner holds the lifetime lock beside ``path``."""
    owner = secretsd._acquire_owner_lock(path.parent / secretsd._OWNER_LOCK_FILE_NAME)
    if owner is None:
        return True
    close(owner)
    return False


class FakeDaemon:
    """Answer one canned response for each connection and record requests."""

    path: Path
    token: str
    received: list[bytes]
    sock: socket
    owner: int | None
    thread: Thread
    count: int
    response: secretsd.Response | bytes
    stop_after: bool

    def __init__(
        self,
        path: Path,
        response: secretsd.Response | bytes,
        count: int = 1,
        *,
        stop_after: bool = False,
        listener: socket | None = None,
    ) -> None:
        """Bind ``listener`` or a fresh loopback listener and start serving."""
        self.path = path
        self.response = response
        self.count = count
        self.stop_after = stop_after
        self.token = ENDPOINT_TOKEN
        self.received = []
        self.sock = listener if listener is not None else socket(AF_INET, SOCK_STREAM)
        self.owner = None
        try:
            self.owner = secretsd._acquire_owner_lock(
                path.parent / secretsd._OWNER_LOCK_FILE_NAME
            )
            if self.owner is None:
                raise OSError("another fake daemon owns the owner lock")
            self.sock.bind(("127.0.0.1", 0))
            self.sock.listen(
                max(count, 16)
            )  # connections and retried requests queue before accept
            endpoint = secretsd.Endpoint(
                port=self.sock.getsockname()[1], token=self.token
            )
            self.path.write_text(endpoint.model_dump_json(), encoding="utf-8")
        except BaseException:
            self._release_owner()
            self.sock.close()
            raise
        self.thread = Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _release_owner(self) -> None:
        """Close the owner lock descriptor so a replacement may claim it."""
        owner = self.owner
        self.owner = None
        if owner is not None:
            close(owner)

    def _serve(self) -> None:
        """Read one JSON line per connection and write one JSON line back."""
        served = 0
        while served < self.count:
            try:
                connection, _ = self.sock.accept()
            # macOS aborts a pending accept when a client disconnects before the accept returns.
            except ConnectionAbortedError:
                continue
            with connection:
                stream = connection.makefile("rb")
                line = stream.readline()
                stream.close()
                if not line:
                    continue
                self.received.append(line)
                if isinstance(self.response, bytes):
                    connection.sendall(self.response)
                else:
                    connection.sendall(
                        (self.response.model_dump_json() + "\n").encode("utf-8")
                    )
            served += 1
            if self.stop_after:
                self._release_owner()
                self.sock.close()
                return

    def close(self) -> None:
        """Close the listener, release ownership, and join the serving thread."""
        try:
            self.sock.close()
            self.thread.join(timeout=5)
        finally:
            self._release_owner()
        if self.thread.is_alive():
            raise AssertionError("fake daemon did not stop")


class AbortingListener(socket):
    """TCP listener whose first accept aborts like an early client disconnect."""

    aborts_remaining: int

    def __init__(self) -> None:
        """Create an unbound loopback listener armed for one abort."""
        super().__init__(AF_INET, SOCK_STREAM)
        self.aborts_remaining = 1

    @override
    def accept(self) -> tuple[socket, tuple[str, int]]:
        """Raise ``ConnectionAbortedError`` once, then accept a connection."""
        if self.aborts_remaining > 0:
            self.aborts_remaining -= 1
            raise ConnectionAbortedError
        return super().accept()


@contextmanager
def temp_endpoint(name: str = "daemon.json") -> Iterator[Path]:
    """Yield an endpoint file path inside a fresh temporary directory."""
    with TemporaryDirectory(prefix="secrets-cli-") as temp:
        yield Path(temp) / name


@contextmanager
def fake_daemon(
    monkeypatch: pytest.MonkeyPatch,
    response: secretsd.Response | bytes,
    count: int = 1,
    *,
    stop_after: bool = False,
) -> Iterator[FakeDaemon]:
    """Point the CLI at a real loopback endpoint with canned responses."""
    with temp_endpoint() as path:
        monkeypatch.setattr(secretsd, "endpoint_path", lambda: path)
        daemon = FakeDaemon(path, response, count, stop_after=stop_after)
        try:
            yield daemon
        finally:
            daemon.close()


class SpawningDaemon:
    """Fake ``_spawn_daemon`` that starts one fake daemon at the given path."""

    addresses: list[PathLike[str]]
    daemons: list[FakeDaemon]
    response: secretsd.Response | bytes

    def __init__(self, response: secretsd.Response | bytes) -> None:
        """Start with no recorded starts."""
        self.addresses = []
        self.daemons = []
        self.response = response

    def __call__(self, address: PathLike[str]) -> str | None:
        """Start a fake daemon that publishes the endpoint at ``address``."""
        path = Path(address)
        self.addresses.append(address)
        self.daemons.append(FakeDaemon(path, self.response))
        return None

    def close(self) -> None:
        """Close every fake daemon this spawner started."""
        for daemon in self.daemons:
            daemon.close()


class FakeProcess:
    """Minimal process stand-in with an exit code and reap tracking."""

    code: int | None
    terminates: int
    kills: int
    waits: list[float | None]
    ignores_terminate: bool

    def __init__(self, code: int | None, *, ignores_terminate: bool = False) -> None:
        """Record the exit code the child would report."""
        self.code = code
        self.ignores_terminate = ignores_terminate
        self.terminates = 0
        self.kills = 0
        self.waits = []

    def poll(self) -> int | None:
        """Return the exit code, or None while the process is still running."""
        return self.code

    def terminate(self) -> None:
        """Mark a running process as stopped unless it ignores termination."""
        self.terminates += 1
        if not self.ignores_terminate:
            self.code = 0

    def wait(self, timeout: float | None = None) -> int:
        """Return the exit code, or raise TimeoutExpired while still running."""
        self.waits.append(timeout)
        if self.code is None:
            raise TimeoutExpired(["injected-child"], timeout or 0.0)
        return self.code

    def kill(self) -> None:
        """Force the process to exit."""
        self.kills += 1
        self.code = -9


class RecordingRunner:
    """Fake sops runner that records arguments and writes the output file."""

    calls: list[tuple[list[str], str | None]]
    temp_text: str

    def __init__(self) -> None:
        """Start with no recorded calls and no temp file contents."""
        self.calls = []
        self.temp_text = ""

    def __call__(self, args: list[str], input: str | None = None) -> str:
        """Record the call, write ciphertext, and capture the plaintext file."""
        self.calls.append((list(args), input))
        output = Path(args[args.index("--output") + 1])
        output.write_text("encrypted marker\n", encoding="utf-8")
        self.temp_text = Path(args[-1]).read_text(encoding="utf-8")
        return ""


def test_pause_line_matches_automatic_start_and_owner_checks() -> None:
    """The pause line reflects auto-start and names the checks left to the owner."""
    line = secrets.PAUSE_LINE
    lowered = line.lower()
    assert line.startswith("Values are unavailable. ")
    assert "automatic start" in lowered
    assert "retry" in lowered
    assert "pause" in lowered
    assert "owner" in lowered
    assert all(check in lowered for check in ("identity", "endpoint access", "state"))
    assert "wait for the owner" not in lowered
    assert "start or restart" not in lowered


def test_list_main_prints_keys_without_ciphertext(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Listing keys reads only the encrypted file and never calls sops."""

    def forbidden(*args: object, **kwargs: object) -> str:
        """Fail the test if a keyless command tries to call sops."""
        raise AssertionError("list must not call sops")

    monkeypatch.setattr(secrets, "_run_sops", forbidden)
    assert secrets.list_main(FIXTURE) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{FIRST_KEY}\n{SECOND_KEY}\n"
    assert "ENC" not in captured.out


def test_grep_main_filters_key_names_without_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A regex filters names only, and grep never calls sops."""

    def forbidden(*args: object, **kwargs: object) -> str:
        """Fail the test if a keyless command tries to call sops."""
        raise AssertionError("grep must not call sops")

    monkeypatch.setattr(secrets, "_run_sops", forbidden)
    assert secrets.grep_main(r"^1111", FIXTURE) == 0
    first = capsys.readouterr().out
    assert first == f"{FIRST_KEY}\n"
    assert secrets.grep_main(r"^22222222", FIXTURE) == 0
    second = capsys.readouterr().out
    assert second == f"{SECOND_KEY}\n"
    assert "ENC" not in first + second


def test_list_main_missing_file_exits_three(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable mapping file is a file failure, not a usage error."""
    assert secrets.list_main(Path(tmp_path) / "absent.yml") == 3
    assert capsys.readouterr().out == ""


def test_a_mapping_that_cannot_be_read_exits_three(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A mapping that cannot be parsed or decoded is a file failure, not a traceback."""
    not_a_mapping = Path(tmp_path) / "mappings.yml"
    not_a_mapping.write_text("- not\n- a mapping\n", encoding="utf-8")
    truncated = Path(tmp_path) / "truncated.yml"
    truncated.write_text("first: [unclosed\n", encoding="utf-8")
    undecodable = Path(tmp_path) / "undecodable.yml"
    undecodable.write_bytes(b"\xff\xfe")

    for mapping in (not_a_mapping, truncated, undecodable):
        monkeypatch.setattr(secrets, "MAPPING_FILE", mapping)
        for argv in (["list"], ["grep", "."]):
            assert secrets.main(argv) == 3, f"{argv} must report an unreadable mapping"
            captured = capsys.readouterr()
            assert captured.out == ""
            assert captured.err.startswith("error: "), (
                "the failure must print an `error:` line"
            )


def test_get_main_sends_request_and_prints_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A get asks for one key and prints only the daemon's value."""
    response = secretsd.Response(ok=True, data=FIRST_VALUE)
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.get_main(FIRST_KEY) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("get", FIRST_KEY, None)]
    assert printed == f"{FIRST_VALUE}\n"


def test_reverse_main_prints_only_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exact reverse prints the returned keys and never the value."""
    response = secretsd.Response(ok=True, data=[FIRST_KEY, SECOND_KEY])
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.reverse_main(FIRST_VALUE) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("reverse", None, FIRST_VALUE)]
    assert printed == f"{FIRST_KEY}\n{SECOND_KEY}\n"
    assert FIRST_VALUE not in printed


@pytest.mark.parametrize(
    ("op", "needle", "prefix", "suffix"),
    [
        pytest.param("reverse_prefix", "alph", True, False, id="prefix"),
        pytest.param("reverse_suffix", "0001", False, True, id="suffix"),
    ],
)
def test_reverse_prefix_and_suffix_print_keys_only_one_per_line(
    op: Literal["reverse_prefix", "reverse_suffix"],
    needle: str,
    prefix: bool,
    suffix: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Literal edge reverse prints UUID keys only, one per line, and no value."""
    response = secretsd.Response(ok=True, data=[FIRST_KEY, SECOND_KEY])
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.reverse_main(needle, prefix=prefix, suffix=suffix) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire(op, None, needle)]
    assert printed == f"{FIRST_KEY}\n{SECOND_KEY}\n"
    assert FIRST_VALUE not in printed
    assert SECOND_VALUE not in printed


@pytest.mark.parametrize(
    ("op", "needle", "prefix", "suffix"),
    [
        pytest.param("reverse_prefix", "alp", True, False, id="prefix"),
        pytest.param("reverse_suffix", "001", False, True, id="suffix"),
    ],
)
def test_reverse_main_short_edge_needle_sends_literal_value_and_prints_nothing(
    op: Literal["reverse_prefix", "reverse_suffix"],
    needle: str,
    prefix: bool,
    suffix: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CLI sends a literal short needle and prints the daemon's empty result."""
    response = secretsd.Response(ok=True, data=[])
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.reverse_main(needle, prefix=prefix, suffix=suffix) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire(op, None, needle)]
    assert printed == ""


@pytest.mark.parametrize(
    ("near", "prefix", "suffix", "pair"),
    [
        pytest.param(True, True, False, "near, prefix", id="near-prefix"),
        pytest.param(True, False, True, "near, suffix", id="near-suffix"),
        pytest.param(False, True, True, "prefix, suffix", id="prefix-suffix"),
    ],
)
def test_reverse_main_rejects_more_than_one_mode(
    near: bool, prefix: bool, suffix: bool, pair: str
) -> None:
    """The reverse helper accepts one mode and names the conflicting pair."""
    with pytest.raises(ValueError) as exc_info:
        secrets.reverse_main(FIRST_VALUE, near=near, prefix=prefix, suffix=suffix)
    assert str(exc_info.value) == (
        f"reverse accepts only one of near, prefix, and suffix; got {pair}"
    )


def test_reverse_near_prints_rows_and_total(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Near reverse prints rendered rows, including the truncation total."""
    row = f"{FIRST_KEY} 100 {len(FIRST_VALUE)}"
    response = secretsd.Response(ok=True, data=[row, "total 12 shown 10"])
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.reverse_main(FIRST_VALUE, near=True) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("reverse_near", None, FIRST_VALUE)]
    assert printed == f"{row}\ntotal 12 shown 10\n"


def test_set_main_reads_value_from_stdin_not_argv(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A set takes its value from stdin and rejects a value in argv."""
    response = secretsd.Response(ok=True)
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.set_main(FIRST_KEY, stdin=StringIO("new-value\n")) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("set", FIRST_KEY, "new-value")]
    assert printed == ""
    assert secrets.main(["set", FIRST_KEY, "new-value"]) == 2
    capsys.readouterr()


def test_unset_main_sends_request_and_prints_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unset sends the key and prints no data."""
    response = secretsd.Response(ok=True)
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.unset_main(FIRST_KEY) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("unset", FIRST_KEY, None)]
    assert printed == ""


def test_status_main_prints_daemon_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Status prints the daemon's own single-word answer."""
    response = secretsd.Response(ok=True, data="unlocked")
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.status_main() == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("status", None, None)]
    assert printed == "unlocked\n"


@pytest.mark.parametrize(
    ("argv", "stdin_text", "response_data", "expected_output", "expected_request"),
    [
        (
            ("get", FIRST_KEY),
            None,
            FIRST_VALUE,
            f"{FIRST_VALUE}\n",
            _wire("get", FIRST_KEY, None),
        ),
        (
            ("reverse", FIRST_VALUE),
            None,
            (FIRST_KEY, SECOND_KEY),
            f"{FIRST_KEY}\n{SECOND_KEY}\n",
            _wire("reverse", None, FIRST_VALUE),
        ),
        (
            ("reverse", FIRST_VALUE, "--near"),
            None,
            ("row", "total 12 shown 10"),
            "row\ntotal 12 shown 10\n",
            _wire("reverse_near", None, FIRST_VALUE),
        ),
        (
            ("reverse", FIRST_VALUE, "--prefix"),
            None,
            (FIRST_KEY, SECOND_KEY),
            f"{FIRST_KEY}\n{SECOND_KEY}\n",
            _wire("reverse_prefix", None, FIRST_VALUE),
        ),
        (
            ("reverse", FIRST_VALUE, "--suffix"),
            None,
            (FIRST_KEY, SECOND_KEY),
            f"{FIRST_KEY}\n{SECOND_KEY}\n",
            _wire("reverse_suffix", None, FIRST_VALUE),
        ),
        (
            ("set", FIRST_KEY),
            "new-value\n",
            None,
            "",
            _wire("set", FIRST_KEY, "new-value"),
        ),
        (
            ("unset", FIRST_KEY),
            None,
            None,
            "",
            _wire("unset", FIRST_KEY, None),
        ),
        (
            ("status",),
            None,
            "unlocked",
            "unlocked\n",
            _wire("status", None, None),
        ),
    ],
)
def test_value_command_starts_missing_daemon(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    stdin_text: str | None,
    response_data: str | tuple[str, ...] | None,
    expected_output: str,
    expected_request: bytes,
) -> None:
    """Every value command starts a missing daemon and then succeeds."""
    data = list(response_data) if isinstance(response_data, tuple) else response_data
    response = secretsd.Response(ok=True, data=data)
    with temp_endpoint() as path:
        spawner = SpawningDaemon(response)
        monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
        monkeypatch.setattr(secretsd, "endpoint_path", lambda: path)
        if stdin_text is not None:
            monkeypatch.setattr(sys, "stdin", StringIO(stdin_text))
        try:
            assert secrets.main(argv) == 0
            captured = capsys.readouterr()
            assert captured.out == expected_output
            assert captured.err == ""
            assert spawner.addresses == [path]
            assert spawner.daemons[0].received == [expected_request]
        finally:
            spawner.close()


def test_a_stale_reused_port_endpoint_is_replaced_without_contacting_the_listener(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stale endpoint with no owner spawns a daemon without touching its old port."""
    response = secretsd.Response(ok=True, data=FIRST_VALUE)
    with temp_endpoint() as path, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        listener.settimeout(0.05)
        accepted: list[int] = []
        stopping = Event()

        def answer_stale() -> None:
            """Accept and close anything that connects to the stale listener."""
            while not stopping.is_set():
                try:
                    connection, _ = listener.accept()
                except TimeoutError:
                    continue
                except OSError:
                    return
                with connection:
                    accepted.append(1)

        thread = Thread(target=answer_stale, daemon=True)
        thread.start()
        stale = secretsd.Endpoint(
            port=listener.getsockname()[1], token="stale-reused-port-token"
        )
        path.write_text(stale.model_dump_json(), encoding="utf-8")
        spawner = SpawningDaemon(response)
        monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
        try:
            assert secrets.get_main(FIRST_KEY, path=path) == 0
            captured = capsys.readouterr()
            assert captured.out == f"{FIRST_VALUE}\n"
            assert captured.err == ""
            assert accepted == [], (
                "the client must not connect to a listener at a stale port"
            )
            assert spawner.addresses == [path]
            assert spawner.daemons[0].received == [_wire("get", FIRST_KEY, None)]
        finally:
            spawner.close()
            stopping.set()
            thread.join(timeout=5)
        assert not thread.is_alive(), "the stale listener thread must stop"


def test_locked_daemon_is_replaced_and_request_retried(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A locked answer waits for the daemon to stop, starts one, and retries."""
    with temp_endpoint() as path:
        old = FakeDaemon(
            path,
            secretsd.Response(ok=False, error="locked"),
            stop_after=True,
        )
        spawner = SpawningDaemon(secretsd.Response(ok=True, data=FIRST_VALUE))
        monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
        try:
            assert secrets.get_main(FIRST_KEY, path=path) == 0
            captured = capsys.readouterr()
            assert captured.out == f"{FIRST_VALUE}\n"
            assert captured.err == ""
            assert old.received == [_wire("get", FIRST_KEY, None)]
            assert spawner.addresses == [path]
            assert spawner.daemons[0].received == [_wire("get", FIRST_KEY, None)]
        finally:
            old.close()
            spawner.close()


def test_a_locked_daemon_that_never_stops_is_retried_without_a_spawn(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A locked daemon still answering after the shutdown timeout is retried, not replaced."""
    monkeypatch.setattr(secrets, "_SHUTDOWN_TIMEOUT", 0.05, raising=False)
    with temp_endpoint() as path:
        old = FakeDaemon(
            path,
            secretsd.Response(ok=False, error="locked"),
            count=2,
        )
        spawner = SpawningDaemon(secretsd.Response(ok=True, data=FIRST_VALUE))
        monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
        try:
            started = monotonic()
            assert secrets.get_main(FIRST_KEY, path=path) == 4
            elapsed = monotonic() - started
            captured = capsys.readouterr()
            assert elapsed < 2.0, "the client must honor _SHUTDOWN_TIMEOUT"
            assert spawner.addresses == [], (
                "a still-answering daemon must not be replaced"
            )
            assert old.received == [
                _wire("get", FIRST_KEY, None),
                _wire("get", FIRST_KEY, None),
            ]
        finally:
            old.close()
            spawner.close()
    assert captured.out == f"{secrets.PAUSE_LINE}\n"
    assert captured.err == ""


def test_a_live_owner_with_an_unreachable_endpoint_is_not_replaced(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A live owner whose endpoint port is closed is waited on, never replaced."""
    monkeypatch.setattr(secrets, "_SHUTDOWN_TIMEOUT", 0.05, raising=False)
    starts: list[PathLike[str]] = []

    def spy_spawn(address: PathLike[str]) -> str | None:
        """Record any spawn attempt and refuse it."""
        starts.append(address)
        return "injected spawn refusal"

    with temp_endpoint() as path:
        stale = secretsd.Endpoint(port=_closed_loopback_port(), token=ENDPOINT_TOKEN)
        path.write_text(stale.model_dump_json(), encoding="utf-8")
        owner = secretsd._acquire_owner_lock(
            path.parent / secretsd._OWNER_LOCK_FILE_NAME
        )
        assert owner is not None, "the test must hold the lifetime lock"
        monkeypatch.setattr(secrets, "_spawn_daemon", spy_spawn)
        try:
            assert secrets.get_main(FIRST_KEY, path=path) == 3
            captured = capsys.readouterr()
            assert starts == [], "a live owner must not be replaced"
        finally:
            close(owner)
    assert captured.out.startswith(f"{secrets.PAUSE_LINE}\ndaemon at {path} failed: ")
    assert captured.err == ""


def test_wait_until_stopped_ignores_a_stale_reused_port_without_an_owner() -> None:
    """A live unrelated listener is not a daemon owner, so the wait ends at once."""
    with temp_endpoint() as path, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        stale = secretsd.Endpoint(port=listener.getsockname()[1], token=ENDPOINT_TOKEN)
        path.write_text(stale.model_dump_json(), encoding="utf-8")
        assert secrets._wait_until_stopped(path, timeout=0.05) is True


def test_wait_until_stopped_waits_on_the_owner_lock_without_an_endpoint() -> None:
    """A live owner lock keeps the wait pending even when its endpoint is absent."""
    with temp_endpoint() as path:
        owner = secretsd._acquire_owner_lock(
            path.parent / secretsd._OWNER_LOCK_FILE_NAME
        )
        assert owner is not None, "the test must hold the lifetime lock"
        try:
            assert secrets._wait_until_stopped(path, timeout=0.05) is False
        finally:
            close(owner)
        assert secrets._wait_until_stopped(path, timeout=0.0) is True


def test_wait_until_stopped_returns_once_the_owner_releases_the_lock() -> None:
    """The wait ends when the live owner closes its owner lock."""
    with temp_endpoint() as path:
        owner = secretsd._acquire_owner_lock(
            path.parent / secretsd._OWNER_LOCK_FILE_NAME
        )
        assert owner is not None, "the test must hold the lifetime lock"
        done = Event()
        results: list[bool] = []

        def wait() -> None:
            """Record the wait result and signal completion."""
            results.append(secrets._wait_until_stopped(path, timeout=5.0))
            done.set()

        thread = Thread(target=wait, daemon=True)
        try:
            thread.start()
            assert not done.wait(0.1), "the wait must last while the owner lock is held"
        finally:
            close(owner)
        try:
            assert done.wait(5.0), "the wait must finish once the owner releases"
            assert results == [True]
        finally:
            thread.join(timeout=5)


def test_locked_response_exits_four_only_when_retried_request_is_locked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every value command retries a locked response and exits 4 only if still locked."""
    calls: tuple[Callable[[], int], ...] = (
        lambda: secrets.get_main(FIRST_KEY),
        lambda: secrets.reverse_main(FIRST_VALUE),
        lambda: secrets.reverse_main(FIRST_VALUE, near=True),
        lambda: secrets.reverse_main(FIRST_VALUE, prefix=True),
        lambda: secrets.reverse_main(FIRST_VALUE, suffix=True),
        lambda: secrets.set_main(FIRST_KEY, stdin=StringIO("new-value\n")),
        lambda: secrets.unset_main(FIRST_KEY),
        secrets.status_main,
    )
    for call in calls:
        with temp_endpoint() as path:
            monkeypatch.setattr(secretsd, "endpoint_path", lambda: path)
            old = FakeDaemon(
                path,
                secretsd.Response(ok=False, error="locked"),
                stop_after=True,
            )
            spawner = SpawningDaemon(secretsd.Response(ok=False, error="locked"))
            monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
            try:
                assert call() == 4
                captured = capsys.readouterr()
                assert captured.out == f"{secrets.PAUSE_LINE}\n"
                assert captured.err == ""
                assert len(old.received) == 1
                assert len(spawner.addresses) == 1
                assert len(spawner.daemons[0].received) == 1
            finally:
                old.close()
                spawner.close()


def test_fake_daemon_retries_after_an_aborted_accept(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An early client disconnect abort retries accept instead of ending the fake daemon."""
    response = secretsd.Response(ok=True, data=FIRST_VALUE)
    listener = AbortingListener()
    with temp_endpoint() as path:
        monkeypatch.setattr(secretsd, "endpoint_path", lambda: path)
        daemon = FakeDaemon(path, response, listener=listener)
        try:
            assert secrets.get_main(FIRST_KEY) == 0
            captured = capsys.readouterr()
            assert captured.out == f"{FIRST_VALUE}\n"
            assert captured.err == ""
            assert listener.aborts_remaining == 0, "the fake daemon must hit the abort"
            assert daemon.received == [_wire("get", FIRST_KEY, None)]
        finally:
            daemon.close()


def test_fake_daemon_closes_supplied_listener_on_construction_failure(
    tmp_path: PathLike[str],
) -> None:
    """A fake daemon that cannot publish its endpoint closes its listener."""
    listener = AbortingListener()
    missing = Path(tmp_path) / "missing" / "daemon.json"
    with pytest.raises(OSError):
        FakeDaemon(
            missing,
            secretsd.Response(ok=True, data=FIRST_VALUE),
            listener=listener,
        )
    assert listener.fileno() == -1


def test_fake_daemon_holds_the_owner_lock_until_it_closes() -> None:
    """The fake daemon owns the lifetime lock while serving and releases it on close."""
    response = secretsd.Response(ok=True, data=FIRST_VALUE)
    with temp_endpoint() as path:
        daemon = FakeDaemon(path, response)
        try:
            assert secrets._exchange(secretsd.Request(op="status"), path) == response
            assert _owner_lock_held(path), "a live fake daemon must hold the owner lock"
        finally:
            daemon.close()
        assert not _owner_lock_held(path), (
            "closing the fake daemon must release the lock"
        )


def test_fake_daemon_stop_after_releases_the_owner_lock() -> None:
    """A fake daemon that stops after one answer releases the lifetime lock."""
    response = secretsd.Response(ok=False, error="locked")
    with temp_endpoint() as path:
        daemon = FakeDaemon(path, response, stop_after=True)
        try:
            assert _owner_lock_held(path), "the fake daemon must start as a live owner"
            assert secrets._exchange(secretsd.Request(op="status"), path) == response
            daemon.thread.join(timeout=5)
            assert not daemon.thread.is_alive(), "a stop-after fake daemon must stop"
            assert not _owner_lock_held(path), (
                "a stopped fake daemon must release the owner lock"
            )
        finally:
            daemon.close()


def test_exchange_returns_the_daemon_response() -> None:
    """A successful exchange returns the response model directly."""
    response = secretsd.Response(ok=True, data="unlocked")
    with temp_endpoint() as path:
        daemon = FakeDaemon(path, response)
        try:
            assert secrets._exchange(secretsd.Request(op="status"), path) == response
        finally:
            daemon.close()


def test_exchange_raises_os_error_when_no_daemon_answers() -> None:
    """A missing endpoint is an OSError, not an error tuple."""
    with temp_endpoint("absent") as absent, pytest.raises(OSError):
        secrets._exchange(secretsd.Request(op="status"), absent)


def test_exchange_raises_os_error_for_an_undecodable_endpoint() -> None:
    """An endpoint file with invalid UTF-8 is an endpoint failure, not a response."""
    with temp_endpoint() as path:
        path.write_bytes(b"\xff\xfe")
        with pytest.raises(OSError, match="not a valid endpoint"):
            secrets._exchange(secretsd.Request(op="status"), path)


def test_exchange_raises_value_error_for_a_malformed_response() -> None:
    """A response that is not a response document is a ValueError."""
    with temp_endpoint() as path:
        daemon = FakeDaemon(path, b"not a response\n")
        try:
            with pytest.raises(ValueError, match="malformed response"):
                secrets._exchange(secretsd.Request(op="status"), path)
        finally:
            daemon.close()


@pytest.mark.parametrize(
    "payload",
    [b"not a response\n", b"\xff\xfe\n"],
    ids=["malformed-json", "invalid-utf8"],
)
def test_malformed_daemon_response_is_an_error_line(
    payload: bytes,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A response that is not JSON or UTF-8 exits 3 with one error line and no traceback."""
    with temp_endpoint() as path:
        daemon = FakeDaemon(path, payload)
        try:
            assert secrets.get_main(FIRST_KEY, path=path) == 3
            captured = capsys.readouterr()
        finally:
            daemon.close()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert "malformed response" in captured.err
    assert "Traceback" not in captured.err
    assert captured.err.count("\n") == 1


def test_a_malformed_retry_response_exits_three(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed response after a respawn is one error line and exit 3."""
    with temp_endpoint() as path:
        old = FakeDaemon(
            path,
            secretsd.Response(ok=False, error="locked"),
            stop_after=True,
        )
        spawner = SpawningDaemon(b"not a response\n")
        monkeypatch.setattr(secrets, "_spawn_daemon", spawner)
        try:
            assert secrets.get_main(FIRST_KEY, path=path) == 3
            captured = capsys.readouterr()
        finally:
            old.close()
            spawner.close()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert "malformed response" in captured.err
    assert captured.err.count("\n") == 1


def test_a_multiline_spawn_error_is_emitted_on_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child that writes two stderr lines still prints the pause line and one failure line."""

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write two lines to the child's stderr and exit with status 3."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"first synthetic line\nsecond line\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        assert secrets.get_main(FIRST_KEY, path=absent) == 3
        captured = capsys.readouterr()
    assert captured.out == (
        f"{secrets.PAUSE_LINE}\ndaemon at {absent} failed: first synthetic line\n"
    )
    assert captured.err == ""


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(
            b'{"token": "synthetic-endpoint-token", "port": 1',
            id="malformed-json",
        ),
        pytest.param(
            b'{"token": "synthetic-endpoint-token", "port": 1}\xff',
            id="invalid-utf8",
        ),
    ],
)
def test_load_endpoint_hides_the_endpoint_document_from_tracebacks(
    document: bytes, tmp_path: PathLike[str]
) -> None:
    """A rejected endpoint file raises OSError with no cause carrying its document."""
    path = Path(tmp_path) / "daemon.json"
    path.write_bytes(document)
    with pytest.raises(OSError) as caught:
        secrets._load_endpoint(path)
    assert caught.value.__cause__ is None
    rendered = "".join(traceback.format_exception(caught.value))
    assert ENDPOINT_TOKEN not in rendered


def test_a_malformed_endpoint_never_prints_its_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A damaged endpoint file exits 3 without echoing its token."""
    leaked = "synthetic-token"

    def fake_spawn(address: PathLike[str]) -> str | None:
        """Leave the endpoint file malformed so the retry reads it again."""
        del address
        return None

    with temp_endpoint() as path:
        path.write_text(f'{{"token": "{leaked}", "port": 1', encoding="utf-8")
        monkeypatch.setattr(secrets, "_spawn_daemon", fake_spawn)
        assert secrets.get_main(FIRST_KEY, path=path) == 3
        captured = capsys.readouterr()
    assert captured.out == (
        f"{secrets.PAUSE_LINE}\ndaemon at {path} failed: endpoint file is not a valid endpoint\n"
    )
    assert captured.err == ""
    assert leaked not in captured.out
    assert leaked not in captured.err


def test_a_silent_daemon_times_out_with_exit_three(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A daemon that accepts a request and never replies exits 3 after the timeout."""
    monkeypatch.setattr(secrets, "_CLIENT_TIMEOUT", 0.05)

    def still_answering(address: PathLike[str]) -> bool:
        """Treat the silent listener as a daemon that has not stopped."""
        del address
        return False

    with temp_endpoint() as path, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        endpoint = secretsd.Endpoint(
            port=listener.getsockname()[1], token=ENDPOINT_TOKEN
        )
        path.write_text(endpoint.model_dump_json(), encoding="utf-8")
        monkeypatch.setattr(secrets, "_wait_until_stopped", still_answering)
        assert secrets.get_main(FIRST_KEY, path=path) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, path, "timed out")
    assert captured.err == ""


def test_spawn_failure_prints_pause_line_and_error_exit_three(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed daemon start exits 3 after the pause line and the child's stderr."""
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write startup stderr into the inherited file and return a failed child."""
        calls.append((list(args), kwargs))
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"error: injected spawn failure\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    monkeypatch.setenv("SYNTHETIC_INHERITED_ENV", "kept")
    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        assert secrets.get_main(FIRST_KEY, path=absent) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent, "injected spawn failure")
    assert captured.err == ""
    args, kwargs = calls[0]
    assert args == [sys.executable, "-m", "scripts.secrets", "daemon"]
    assert kwargs["cwd"] == fspath(Path(__file__).resolve().parent.parent.parent)
    assert kwargs["start_new_session"] is True
    assert kwargs["stderr"] != PIPE
    assert isinstance(kwargs["stderr"], IOBase)
    env = cast("dict[str, str]", kwargs["env"])
    assert env["LEDGER_SECRETS_DETACHED"] == "1"
    assert env["SYNTHETIC_INHERITED_ENV"] == "kept"


def test_spawn_daemon_returns_child_stderr_when_startup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child that exits before readiness returns the stderr it wrote."""
    written = "error: synthetic startup failure\n"

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write to the child's inherited stderr and exit before readiness."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, written.encode("utf-8"))
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        error = secrets._spawn_daemon(absent)
    assert error == written.strip()


def test_spawn_daemon_leaves_child_stderr_writable_after_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A started child can write stderr after the parent closes its copy."""
    child: list[int] = []
    reader: list[int] = []
    handles: list[IOBase] = []

    with temp_endpoint("absent") as absent, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)

        def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
            """Keep the child stderr descriptor and publish a fresh endpoint."""
            del args
            stderr_file = kwargs["stderr"]
            assert isinstance(stderr_file, IOBase)
            handles.append(stderr_file)
            child_fd, reader_fd = _child_stderr(stderr_file)
            child.append(child_fd)
            if reader_fd is not None:
                reader.append(reader_fd)
            endpoint = secretsd.Endpoint(
                port=listener.getsockname()[1], token=ENDPOINT_TOKEN
            )
            absent.write_text(endpoint.model_dump_json(), encoding="utf-8")
            return FakeProcess(None)

        monkeypatch.setattr(secrets, "Popen", fake_popen)
        try:
            assert secrets._spawn_daemon(absent) is None
            assert handles[0].closed, "the parent must close its stderr handle"
            for reader_fd in reader:
                close(reader_fd)
            reader.clear()
            try:
                assert write(child[0], b"late daemon diagnostic\n") > 0
            except BrokenPipeError:
                pytest.fail("child stderr broke after the parent closed its reader")
        finally:
            for reader_fd in reader:
                close(reader_fd)
            close(child[0])


def test_spawn_daemon_deadline_terminates_reaps_and_reports_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child that never becomes ready is terminated, reaped, and its stderr named."""
    process: list[FakeProcess] = []

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write startup stderr into the inherited file and keep the child running."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"\nerror: synthetic startup stall\nsecond line\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        child = FakeProcess(None)
        process.append(child)
        return child

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "_STARTUP_TIMEOUT", 0.0)
        error = secrets._spawn_daemon(absent)
    assert error == "daemon did not become ready: error: synthetic startup stall"
    child = process[0]
    assert child.terminates == 1
    assert child.kills == 0
    assert child.waits, "the deadline path must reap the child"
    assert all(timeout is not None and timeout > 0 for timeout in child.waits), (
        "the reap wait must be bounded"
    )


def test_spawn_daemon_deadline_kills_a_child_that_ignores_terminate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child that ignores termination is killed so the deadline path can reap it."""
    process: list[FakeProcess] = []

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Return a child that ignores termination until killed."""
        del args, kwargs
        child = FakeProcess(None, ignores_terminate=True)
        process.append(child)
        return child

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "_STARTUP_TIMEOUT", 0.0)
        error = secrets._spawn_daemon(absent)
    assert error == "daemon did not become ready"
    child = process[0]
    assert child.terminates == 1
    assert child.kills == 1
    assert child.code == -9


def test_spawn_daemon_reports_the_first_non_empty_stderr_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crashed child reports only its first non-empty stderr line."""

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write two stderr lines into the inherited file and exit."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"\nfirst synthetic line\nsecond line\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        error = secrets._spawn_daemon(absent)
    assert error == "first synthetic line"


def test_spawn_daemon_decodes_invalid_utf8_stderr_with_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Undecodable startup stderr is decoded with replacement, not a traceback."""

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write invalid UTF-8 into the inherited stderr file and exit."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"bad \xff startup\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        error = secrets._spawn_daemon(absent)
    assert error == "bad \ufffd startup"


def test_spawn_failure_diagnostic_is_emitted_on_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A multi-line child stderr reaches the client as one failure line."""

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write multi-line stderr into the inherited file and exit."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"\nerror: first synthetic line\nsecond line\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        assert secrets.get_main(FIRST_KEY, path=absent) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent, "error: first synthetic line")
    assert captured.err == ""


def test_a_carriage_return_in_child_stderr_is_reported_on_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A carriage return inside a child diagnostic stays one failure line."""

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Write a carriage return inside the stderr diagnostic and exit."""
        del args
        child_fd, reader_fd = _child_stderr(kwargs["stderr"])
        try:
            write(child_fd, b"error: first synthetic line\rsecond line\n")
        finally:
            if reader_fd is not None:
                close(reader_fd)
            close(child_fd)
        return FakeProcess(3)

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        assert secrets.get_main(FIRST_KEY, path=absent) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent, "error: first synthetic line")
    assert "\r" not in captured.out
    assert captured.err == ""


def test_spawn_daemon_returns_launch_error_on_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A multi-line Popen failure becomes one error line instead of a traceback."""

    def failing_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Raise the error a missing launcher would raise."""
        raise OSError("injected exec failure\nsecond line")

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "Popen", failing_popen)
        error = secrets._spawn_daemon(absent)
    assert error == "injected exec failure"


def test_spawn_daemon_polls_until_a_fresh_endpoint_is_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A running child is polled until it publishes a valid endpoint."""
    sleeps: list[float] = []

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Return a child that stays running while the daemon starts."""
        return FakeProcess(None)

    with temp_endpoint("absent") as absent, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)

        def publish(seconds: float) -> None:
            """Publish the child's endpoint on the first poll delay."""
            sleeps.append(seconds)
            endpoint = secretsd.Endpoint(
                port=listener.getsockname()[1], token=ENDPOINT_TOKEN
            )
            absent.write_text(endpoint.model_dump_json(), encoding="utf-8")

        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "sleep", publish)
        assert secrets._spawn_daemon(absent) is None
    assert sleeps == [secrets._POLL_INTERVAL]


def test_spawn_daemon_does_not_accept_a_stale_endpoint_answered_by_a_listener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale endpoint with a live listener is not readiness for a new daemon."""
    process: list[FakeProcess] = []

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Return a child that stays running without publishing an endpoint."""
        child = FakeProcess(None)
        process.append(child)
        return child

    with temp_endpoint() as path, socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        stale = secretsd.Endpoint(port=listener.getsockname()[1], token=ENDPOINT_TOKEN)
        path.write_text(stale.model_dump_json(), encoding="utf-8")
        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "_STARTUP_TIMEOUT", 0.0)
        error = secrets._spawn_daemon(path)
    assert error == "daemon did not become ready"
    assert process[0].terminates == 1


def test_spawn_daemon_accepts_a_changed_endpoint_after_a_stale_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An endpoint that differs from the pre-spawn snapshot makes the child ready."""
    stale_port = _closed_loopback_port()
    fresh_port = _closed_loopback_port()

    with temp_endpoint() as path:
        stale = secretsd.Endpoint(port=stale_port, token="stale-endpoint-token")
        path.write_text(stale.model_dump_json(), encoding="utf-8")

        def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
            """Publish a fresh endpoint and keep the child running."""
            fresh = secretsd.Endpoint(port=fresh_port, token="fresh-endpoint-token")
            path.write_text(fresh.model_dump_json(), encoding="utf-8")
            return FakeProcess(None)

        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "_STARTUP_TIMEOUT", 0.0)
        assert secrets._spawn_daemon(path) is None


def test_spawn_daemon_treats_a_corrupt_endpoint_as_no_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A corrupt endpoint before the spawn counts as absent, so a valid one is ready."""
    port = _closed_loopback_port()
    with temp_endpoint() as path:
        path.write_text("{not-json", encoding="utf-8")

        def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
            """Publish a fresh endpoint and keep the child running."""
            fresh = secretsd.Endpoint(port=port, token=ENDPOINT_TOKEN)
            path.write_text(fresh.model_dump_json(), encoding="utf-8")
            return FakeProcess(None)

        monkeypatch.setattr(secrets, "Popen", fake_popen)
        monkeypatch.setattr(secrets, "_STARTUP_TIMEOUT", 0.0)
        assert secrets._spawn_daemon(path) is None


def test_spawn_daemon_accepts_a_live_owners_valid_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An endpoint owned by a live daemon at spawn entry needs no child process."""
    response = secretsd.Response(ok=True, data=FIRST_VALUE)

    def forbidden_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Fail the test if a spawn tries to start a child."""
        raise AssertionError("a live owner's endpoint must not spawn a child")

    with temp_endpoint() as path:
        daemon = FakeDaemon(path, response)
        try:
            monkeypatch.setattr(secrets, "Popen", forbidden_popen)
            assert secrets._spawn_daemon(path) is None
            assert secrets._exchange(secretsd.Request(op="status"), path) == response
        finally:
            daemon.close()


def test_two_clients_race_to_start_one_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two clients that both find no daemon share the one that wins the endpoint."""
    barrier = Barrier(2)
    lock = Lock()
    daemons: list[FakeDaemon] = []
    spawned: list[list[str]] = []

    with temp_endpoint() as path:

        def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
            """Wait for the other launcher, then start one daemon or lose the bind."""
            del kwargs
            spawned.append(list(args))
            barrier.wait(timeout=5)
            with lock:
                if not daemons:
                    daemons.append(
                        FakeDaemon(
                            path,
                            secretsd.Response(ok=True, data=FIRST_VALUE),
                            count=2,
                        )
                    )
                    return FakeProcess(None)
            return FakeProcess(3)

        monkeypatch.setattr(secrets, "Popen", fake_popen)
        outputs = [StringIO(), StringIO()]
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(secrets.get_main, FIRST_KEY, path=path, out=output)
                    for output in outputs
                ]
                results = [future.result(timeout=10) for future in futures]
            assert results == [0, 0]
            assert [output.getvalue() for output in outputs] == [
                f"{FIRST_VALUE}\n",
                f"{FIRST_VALUE}\n",
            ]
            assert len(spawned) == 2
            assert len(daemons) == 1
            assert sorted(daemons[0].received) == sorted(
                [_wire("get", FIRST_KEY, None), _wire("get", FIRST_KEY, None)]
            )
        finally:
            for daemon in daemons:
                daemon.close()


def test_absent_daemon_exits_three_with_pause_line_and_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An endpoint that cannot be reached or started prints the pause line and path."""

    def failing_spawn(address: PathLike[str]) -> str | None:
        """Report why the client could not start a daemon."""
        return "autostart refused"

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secretsd, "endpoint_path", lambda: absent)
        monkeypatch.setattr(secrets, "_spawn_daemon", failing_spawn)
        assert secrets.get_main(FIRST_KEY) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent, "autostart refused")
    assert captured.err == ""


def test_status_reports_an_unreachable_daemon_with_its_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Status names the endpoint it could not reach and keeps exit code 3."""

    def failing_spawn(address: PathLike[str]) -> str | None:
        """Report why the client could not start a daemon."""
        return "autostart refused"

    with temp_endpoint("absent") as absent:
        monkeypatch.setattr(secrets, "_spawn_daemon", failing_spawn)
        assert secrets.status_main(path=absent) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent, "autostart refused")
    assert captured.err == ""


def test_auto_start_creates_and_uses_the_endpoint_directory(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An auto-started daemon creates a missing endpoint directory and serves."""
    mapping = Path(tmp_path) / "mappings.yml"
    mapping.write_text("placeholder", encoding="utf-8")
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"

    def runner(args: list[str], input: str | None = None) -> str:
        """Return a synthetic decrypted mapping for the daemon's first read."""
        del args, input
        return dumps({FIRST_KEY: FIRST_VALUE})

    monkeypatch.setattr(secretsd, "endpoint_path", lambda: path)
    assert not path.parent.exists(), "the fixture must start without the directory"
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 0.01)
    clock_now = [0.0]

    def clock() -> float:
        """Return the test clock so the daemon can expire on demand."""
        return clock_now[0]

    process = FakeProcess(None)
    codes: list[int] = []

    def serve() -> None:
        """Run the daemon command in a thread in place of the child process."""
        codes.append(secrets.daemon_main(file=mapping, runner=runner, clock=clock))

    thread = Thread(target=serve, daemon=True)

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        """Start the in-thread daemon instead of a subprocess."""
        del args, kwargs
        thread.start()
        return process

    monkeypatch.setattr(secrets, "Popen", fake_popen)
    try:
        assert secrets.status_main() == 0
        captured = capsys.readouterr()
        assert captured.out == "unlocked\n"
        assert captured.err == ""
        assert path.parent.is_dir(), "the daemon must create the endpoint directory"
        assert path.is_file(), "the daemon must publish its endpoint inside it"
        clock_now[0] = 601.0
        thread.join(timeout=5)
        assert not thread.is_alive(), "the auto-started daemon must exit on idle"
        assert codes == [0], "the daemon command must return zero"
        assert not path.exists(), "clean shutdown must remove the endpoint"
    finally:
        if thread.is_alive():
            clock_now[0] = 601.0
            thread.join(timeout=5)


def test_daemon_main_calls_serve_with_cli_dependencies(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The daemon subcommand forwards the endpoint, file, runner, and clock."""
    calls: list[dict[str, object]] = []

    def serve(**kwargs: object) -> None:
        """Record the arguments passed to the daemon."""
        calls.append(kwargs)

    monkeypatch.setattr(secrets.secretsd, "serve", serve)

    def clock() -> float:
        """Return a fixed time for the forwarded daemon."""
        return 0.0

    runner = RecordingRunner()
    path = Path(tmp_path) / "daemon.json"
    assert secrets.daemon_main(path=path, runner=runner, clock=clock) == 0
    assert calls == [
        {
            "path": path,
            "file": secrets.MAPPING_FILE,
            "runner": runner,
            "clock": clock,
        }
    ]


def test_main_dispatches_list_and_rejects_unknown_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The module entry point dispatches subcommands and returns usage code 2."""
    monkeypatch.setattr(secrets, "MAPPING_FILE", FIXTURE)
    assert secrets.main(["list"]) == 0
    assert capsys.readouterr().out == f"{FIRST_KEY}\n{SECOND_KEY}\n"
    assert secrets.main(["unknown"]) == 2
    capsys.readouterr()


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(("reverse", FIRST_VALUE, "--near", "--prefix"), id="near-prefix"),
        pytest.param(("reverse", FIRST_VALUE, "--near", "--suffix"), id="near-suffix"),
        pytest.param(
            ("reverse", FIRST_VALUE, "--prefix", "--suffix"), id="prefix-suffix"
        ),
    ],
)
def test_reverse_mode_flags_are_mutually_exclusive(
    argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """Two reverse modes on one command line are a usage error."""
    assert secrets.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("usage: ")
    assert "not allowed with argument" in captured.err


def test_migrate_command_is_retired() -> None:
    """The one-off migration is documented for the owner, not exposed as a command."""
    assert secrets.main(["migrate", "source.yml"]) == 2


def test_a_malformed_mapping_exits_three_with_the_pause_line(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable mapping is an IO failure, not a traceback."""
    bad = Path(tmp_path) / "mappings.yml"
    bad.write_text("not: [valid", encoding="utf-8")

    def broken(args: list[str], input: str | None = None) -> str:
        """Return the document the daemon cannot read as string pairs."""
        return bad.read_text(encoding="utf-8")

    assert (
        secrets.daemon_main(
            file=bad, path=Path(tmp_path) / "daemon.json", runner=broken
        )
        == 3
    )
    captured = capsys.readouterr()
    assert captured.out == f"{secrets.PAUSE_LINE}\n"
    assert captured.err.startswith("error: ")


def test_a_malformed_decrypted_mapping_never_prints_its_content(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Malformed decrypted values exit 3 without their content in stdout or stderr."""
    sentinel = "synthetic-decrypted-sentinel"
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder", encoding="utf-8")

    def malformed(args: list[str], input: str | None = None) -> str:
        """Return decrypted JSON whose value carries the sentinel, not a string."""
        del args, input
        return dumps({FIRST_KEY: [sentinel]})

    assert (
        secrets.daemon_main(
            file=file, path=Path(tmp_path) / "daemon.json", runner=malformed
        )
        == 3
    )
    captured = capsys.readouterr()
    assert captured.out == f"{secrets.PAUSE_LINE}\n"
    assert captured.err.startswith("error: ")
    assert captured.err.count("\n") == 1
    assert sentinel not in captured.out
    assert sentinel not in captured.err


def test_a_mapping_that_cannot_be_decrypted_exits_three(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A sops refusal at daemon start is an IO failure, not a traceback."""

    def failing(args: list[str], input: str | None = None) -> str:
        """Raise what sops reports when it cannot decrypt the mapping."""
        raise CalledProcessError(1, ["injected-marker"])

    monkeypatch.setattr(secrets, "_run_sops", failing)
    assert secrets.daemon_main(file=FIXTURE, path=Path(tmp_path) / "daemon.json") == 3
    captured = capsys.readouterr()
    assert captured.out == f"{secrets.PAUSE_LINE}\n"
    assert "injected-marker" in captured.err, "the monkeypatch must reach the runner"
    assert captured.err.startswith("error: "), "the failure must print an `error:` line"
    assert captured.err.count("\n") == 1, "a traceback would print more"


def test_a_non_uuid_key_is_reported_without_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A key that is not a UUID is an error line, not a pydantic traceback."""
    assert secrets.main(["get", "not-a-uuid"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: key 'not-a-uuid' is not a UUID\n"


def test_daemon_main_reads_the_default_mapping_when_it_runs(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A moved module constant reaches serve, so the default is read at call time."""
    calls: list[dict[str, object]] = []

    def serve(**kwargs: object) -> None:
        """Record the arguments passed to the daemon."""
        calls.append(kwargs)

    moved = Path(tmp_path) / "moved.yml"
    monkeypatch.setattr(secrets, "MAPPING_FILE", moved)
    monkeypatch.setattr(secrets.secretsd, "serve", serve)

    assert secrets.daemon_main() == 0
    assert calls[0]["file"] == moved, "the default mapping must be read at call time"


def test_daemon_main_defaults_to_the_repo_endpoint_path(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an explicit path the daemon serves the repo endpoint file."""
    calls: list[dict[str, object]] = []

    def serve(**kwargs: object) -> None:
        """Record the arguments passed to the daemon."""
        calls.append(kwargs)

    path = Path(tmp_path) / "daemon.json"
    monkeypatch.setattr(secrets.secretsd, "endpoint_path", lambda: path)
    monkeypatch.setattr(secrets.secretsd, "serve", serve)

    assert secrets.daemon_main() == 0
    assert calls[0]["path"] == path
