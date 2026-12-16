"""Tests for the in-memory value daemon in :mod:`scripts.secretsd`.

The fixtures use UUID-shaped keys and synthetic values. No test prints a
value; responses are checked through the daemon's JSON line protocol.
"""

import socket as socket_module
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from json import dumps
from os import PathLike, fspath, utime
from pathlib import Path
from socket import SOCK_STREAM, socket
from socketserver import BaseRequestHandler
from stat import S_IMODE
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory, gettempdir
from threading import Event, Thread
from time import monotonic, sleep
from types import TracebackType
from typing import Self, cast

import pytest
from pydantic import ValidationError

from scripts import secretsd

"""Public symbols exported by this module (none)."""
__all__ = ()

"""Synthetic UUID-shaped key used by the fixtures."""
FIRST_KEY = "11111111-1111-4111-8111-111111111111"

"""Second synthetic UUID-shaped key used by the fixtures."""
SECOND_KEY = "22222222-2222-4222-8222-222222222222"

"""Synthetic initial value for the first key."""
FIRST_VALUE = "alpha-value-0001"

"""Synthetic initial value for the second key."""
SECOND_VALUE = "bravo-value-0002"

"""Synthetic replacement value used by write and refresh tests."""
NEW_VALUE = "charlie-value-0003"

"""Fixed mtime used to make refresh detection deterministic."""
BASE_MTIME = 1_000_000_000

"""Typeshed omits the POSIX-only constant on Windows; these tests run on POSIX."""
AF_UNIX = cast(int, vars(socket_module)["AF_UNIX"])


class Clock:
    """Mutable clock that lets a test move the daemon's notion of time."""

    now: float

    def __init__(self, now: float) -> None:
        """Start the clock at ``now`` seconds."""
        self.now = now

    def __call__(self) -> float:
        """Return the current fake time."""
        return self.now


class RecordingRunner:
    """Fake sops runner that records calls and serves a mutable document."""

    document: dict[str, str]
    calls: list[tuple[list[str], str | None]]

    def __init__(self, document: dict[str, str]) -> None:
        """Start with a copy of the decrypted document and no calls."""
        self.document = dict(document)
        self.calls = []

    def __call__(self, args: list[str], input: str | None = None) -> str:
        """Record the invocation, apply a write, and return the document."""
        self.calls.append((list(args), input))
        if args[1] == "set":
            self.document[args[3][2:-2]] = input or ""
        elif args[1] == "unset":
            del self.document[args[3][2:-2]]
        return dumps(self.document, sort_keys=True)


class FailingRunner:
    """Wrap a runner and refuse one named sops call the way sops does."""

    inner: Callable[..., str]
    failing: str | None
    missing: bool

    def __init__(self, inner: Callable[..., str]) -> None:
        """Start passing every call through to ``inner``."""
        self.inner = inner
        self.failing = None
        self.missing = False

    def __call__(self, args: list[str], input: str | None = None) -> str:
        """Refuse the subcommand named by ``failing``, as a crashed binary when missing.

        ``missing`` raises ``FileNotFoundError``, which is what an absent sops does.
        """
        if self.failing == args[1]:
            if self.missing:
                raise FileNotFoundError("sops")
            raise CalledProcessError(1, args, stderr="boom")
        return self.inner(args, input)


class DaemonHarness:
    """Run the real daemon in a thread and speak its newline protocol."""

    path: Path
    thread: Thread
    server: secretsd._UnixServer

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        path: PathLike[str],
        file: PathLike[str],
        runner: Callable[..., str],
        clock: Callable[[], float],
        *,
        idle: float = 600,
        hard: float = 7200,
    ) -> None:
        """Start ``secretsd.serve`` against a fresh unix socket."""
        servers: list[secretsd._UnixServer] = []
        real_server = secretsd._UnixStreamServer

        class RecordingServer:
            """Wrap a real unix server so the harness can stop it later."""

            inner: secretsd._UnixServer

            def __init__(
                self,
                server_address: str,
                RequestHandlerClass: type[BaseRequestHandler],
            ) -> None:
                """Bind a real server and register the wrapper."""
                self.inner = real_server(server_address, RequestHandlerClass)
                servers.append(self)

            def __enter__(self) -> Self:
                """Enter the wrapped server's cleanup scope."""
                self.inner.__enter__()
                return self

            def __exit__(
                self,
                exc_type: type[BaseException] | None,
                exc: BaseException | None,
                traceback: TracebackType | None,
            ) -> bool | None:
                """Leave the wrapped server's cleanup scope."""
                return self.inner.__exit__(exc_type, exc, traceback)

            def serve_forever(self) -> None:
                """Serve requests through the wrapped server."""
                self.inner.serve_forever()

            def shutdown(self) -> None:
                """Stop the wrapped server from another thread."""
                self.inner.shutdown()

        def factory(
            server_address: str, handler: type[BaseRequestHandler]
        ) -> secretsd._UnixServer:
            """Build a recording server in place of the real one."""
            return RecordingServer(server_address, handler)

        monkeypatch.setattr(secretsd, "_UnixStreamServer", factory)
        self.path = Path(path)
        self.thread = Thread(
            target=secretsd.serve,
            kwargs={
                "path": path,
                "file": file,
                "runner": runner,
                "clock": clock,
                "idle": idle,
                "hard": hard,
            },
            daemon=True,
        )
        self.thread.start()
        deadline = monotonic() + 5
        while not servers and monotonic() < deadline and self.thread.is_alive():
            sleep(0.005)
        if not servers:
            raise AssertionError("daemon did not bind its socket")
        self.server = servers[0]

    def _connect(self) -> socket:
        """Open a fresh connection and retry while the server starts."""
        client = socket(AF_UNIX, SOCK_STREAM)
        client.settimeout(5)
        for _ in range(200):
            try:
                client.connect(fspath(self.path))
                return client
            except ConnectionRefusedError:
                sleep(0.005)
        client.close()
        raise AssertionError("daemon did not accept a connection")

    def request(self, request: secretsd.Request) -> secretsd.Response:
        """Send one request line and parse one response line."""
        payload = (request.model_dump_json() + "\n").encode("utf-8")
        client = self._connect()
        try:
            client.sendall(payload)
            raw = b""
            while not raw.endswith(b"\n"):
                chunk = client.recv(4096)
                if not chunk:
                    raise AssertionError("daemon closed the connection")
                raw += chunk
        finally:
            client.close()
        return secretsd.Response.model_validate_json(raw.decode("utf-8"))

    def close(self) -> None:
        """Stop the daemon thread."""
        self.server.shutdown()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise AssertionError("daemon thread did not stop")


@contextmanager
def running_daemon(
    monkeypatch: pytest.MonkeyPatch,
    file: PathLike[str],
    runner: Callable[..., str],
    clock: Callable[[], float],
    *,
    idle: float = 600,
    hard: float = 7200,
) -> Iterator[DaemonHarness]:
    """Yield a started daemon and always shut it down afterwards.

    The socket lives in a short temporary directory because macOS caps
    AF_UNIX paths below the length of pytest's per-test tmp_path.
    """
    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        path = Path(socket_dir) / "s.sock"
        harness = DaemonHarness(
            monkeypatch, path, file, runner, clock, idle=idle, hard=hard
        )
        try:
            yield harness
        finally:
            harness.close()


def test_a_read_before_the_idle_limit_succeeds(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One second before the idle limit a read works."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "unlocked status should succeed"
        assert status.data == "unlocked", "unlocked status should say unlocked"

        clock.now = 599.0
        before = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert before.ok is True, "read just before idle limit should succeed"
        assert before.data == FIRST_VALUE, "read should return the exact value"


@pytest.mark.parametrize(
    "expired",
    [
        pytest.param(secretsd.Request(op="get", key=FIRST_KEY), id="get"),
        pytest.param(secretsd.Request(op="reverse", value=FIRST_VALUE), id="reverse"),
        pytest.param(
            secretsd.Request(op="reverse_near", value="alpha-val"), id="reverse-near"
        ),
        pytest.param(
            secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE), id="set"
        ),
        pytest.param(secretsd.Request(op="unset", key=FIRST_KEY), id="unset"),
        pytest.param(secretsd.Request(op="status"), id="status"),
    ],
)
def test_an_expired_request_answers_locked_and_then_exits(
    expired: secretsd.Request,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At the idle limit an operation refuses with no data, then the daemon stops."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    # Keep the periodic watcher out of the way so the request itself drives expiry.
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 60.0)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        clock.now = 600.0
        response = daemon.request(expired)
        assert response.ok is False, "expired operation must not succeed"
        assert response.error == "locked", "expired operation must report locked"
        assert response.data is None, "expired operation must return no data"
        daemon.thread.join(timeout=5)
        assert not daemon.thread.is_alive(), "a locked daemon must stop after answering"
        assert daemon.path.is_socket(), "expiry must not remove the socket file"


@pytest.mark.parametrize(
    ("idle", "hard", "expires_at"),
    [
        pytest.param(1.0, 60.0, 1.0, id="idle"),
        pytest.param(600.0, 2.0, 2.0, id="hard"),
    ],
)
def test_an_expired_daemon_exits_without_a_request(
    idle: float,
    hard: float,
    expires_at: float,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A daemon whose window closes stops on its own, leaving only a stale socket."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 0.01)

    with running_daemon(
        monkeypatch, file, runner, clock, idle=idle, hard=hard
    ) as daemon:
        clock.now = expires_at
        daemon.thread.join(timeout=5)
        assert not daemon.thread.is_alive(), (
            "an expired daemon must stop without waiting for a request"
        )
        assert daemon.path.is_socket(), (
            "the stopped daemon must leave its socket behind"
        )
        assert len(runner.calls) == 1, "startup must decrypt once and serve nothing"
        with pytest.raises(OSError), socket(AF_UNIX, SOCK_STREAM) as probe:
            probe.settimeout(1)
            probe.connect(fspath(daemon.path))
    captured = capsys.readouterr()
    assert captured.err == "", "proactive expiry must not print a traceback"


def test_hard_cap_locks_recent_activity(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read near the hard cap does not extend the hard cap."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    # Keep the periodic watcher out of the way so the request itself drives expiry.
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 60.0)

    with running_daemon(monkeypatch, file, runner, clock, idle=8000) as daemon:
        clock.now = 7199.0
        recent = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert recent.ok is True, "read inside the hard window should succeed"

        clock.now = 7201.0
        expired = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert expired.ok is False, "hard cap must refuse a just-refreshed value"
        assert expired.error == "locked", "hard cap must report locked"
        daemon.thread.join(timeout=5)
        assert not daemon.thread.is_alive(), "a hard-capped daemon must stop"


def test_changed_mtime_refreshes_once_before_next_read(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed file mtime causes one decrypt before the following request."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        before = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert before.data == FIRST_VALUE, "first read should use the first value"
        assert len(runner.calls) == 1, "startup should decrypt exactly once"

        runner.document[FIRST_KEY] = NEW_VALUE
        utime(file, ns=(BASE_MTIME + 1, BASE_MTIME + 1))
        clock.now = 1.0
        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.data == NEW_VALUE, "next read should use the changed value"
        assert len(runner.calls) == 2, "changed mtime should decrypt once more"
        assert runner.calls[1][0] == [
            "sops",
            "--decrypt",
            "--output-type",
            "json",
            fspath(file),
        ], "refresh should use the same decrypt invocation"


def test_a_failed_refresh_answers_once_and_keeps_the_cached_values(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A sops refusal during refresh is one error response, not a dead daemon."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    inner = RecordingRunner({FIRST_KEY: FIRST_VALUE})
    runner = FailingRunner(inner)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        first = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert first.data == FIRST_VALUE, "the first read should be served"
        assert len(inner.calls) == 1, "startup should decrypt exactly once"

        runner.failing = "--decrypt"
        utime(file, ns=(BASE_MTIME + 1, BASE_MTIME + 1))
        refusal = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert refusal.ok is False, "a failed refresh must not report success"
        assert refusal.error == "refresh failed", "a failed refresh must name itself"
        assert refusal.data is None, "a failed refresh must return no value"
        assert capsys.readouterr().err == "", (
            "a failed refresh must not print a traceback"
        )

        utime(file, ns=(BASE_MTIME, BASE_MTIME))
        cached = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert cached.ok is True, "the cached values must survive the failure"
        assert cached.data == FIRST_VALUE, "the failed refresh must not clear them"

        runner.failing = None
        inner.document[FIRST_KEY] = NEW_VALUE
        utime(file, ns=(BASE_MTIME + 2, BASE_MTIME + 2))
        recovered = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert recovered.ok is True, "the daemon must still answer after a failure"
        assert recovered.data == NEW_VALUE, "the retry must decrypt the changed file"


def test_a_write_that_lands_then_fails_to_refresh_names_both_halves(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write whose cache reload failed says the value landed before naming the failure."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    inner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    runner = FailingRunner(inner)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        runner.failing = "--decrypt"
        writes = (
            secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE),
            secretsd.Request(op="unset", key=SECOND_KEY),
        )
        for write in writes:
            refusal = daemon.request(write)
            assert refusal.ok is False, "a failed reload must not report success"
            assert refusal.error == "write applied, refresh failed", (
                "the refusal must say the value landed before the cache failed"
            )
        assert inner.document == {FIRST_KEY: NEW_VALUE}, "both writes must have landed"


def test_a_write_that_does_not_land_reports_it_without_a_traceback(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused sops write answers one error response and changes nothing."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    inner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    runner = FailingRunner(inner)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        writes = (
            ("set", secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE), False),
            ("unset", secretsd.Request(op="unset", key=SECOND_KEY), False),
            (
                "set",
                secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE),
                True,
            ),
        )
        for subcommand, write, missing in writes:
            runner.failing = subcommand
            runner.missing = missing
            refusal = daemon.request(write)
            assert refusal.ok is False, "a failed write must not report success"
            assert refusal.error == "write failed", "a failed write must name itself"
        assert inner.document == {FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE}, (
            "a failed write must leave the mapping as it was"
        )
        cached = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert cached.data == FIRST_VALUE, "a failed write must leave the cache alone"
        assert capsys.readouterr().err == "", (
            "a failed write must not print a traceback"
        )


def test_a_mapping_that_vanishes_is_one_refusal(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A mapping deleted mid-run refuses the request instead of killing the handler."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    inner = RecordingRunner({FIRST_KEY: FIRST_VALUE})
    armed = False

    def vanishing(args: list[str], input: str | None = None) -> str:
        """Serve the document, and remove the mapping once the test arms it."""
        answer = inner(args, input)
        if armed:
            file.unlink()
        return answer

    with running_daemon(monkeypatch, file, vanishing, clock) as daemon:
        first = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert first.data == FIRST_VALUE, "the first read should be served"

        armed = True
        utime(file, ns=(BASE_MTIME + 1, BASE_MTIME + 1))
        vanished = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert vanished.ok is False, "a vanished mapping must not report success"
        assert vanished.error == "refresh failed", (
            "a vanished mapping is a reload failure"
        )

        gone = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert gone.ok is False, "a missing mapping must not report success"
        assert gone.error == "refresh failed", "the daemon must still answer"
        assert capsys.readouterr().err == "", (
            "a vanished mapping must not print a traceback"
        )


def test_set_writes_with_stdin_then_refreshes(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A set passes the value on stdin and shows the new value afterwards."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        written = daemon.request(
            secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE)
        )
        assert written.ok is True, "set should succeed"
        assert runner.calls[1] == (
            [
                "sops",
                "set",
                fspath(file),
                f'["{FIRST_KEY}"]',
                "--value-stdin",
            ],
            NEW_VALUE,
        ), "set should pass the key path and the value on stdin"
        assert runner.calls[2][0] == [
            "sops",
            "--decrypt",
            "--output-type",
            "json",
            fspath(file),
        ], "set should refresh the mapping"

        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.data == NEW_VALUE, "get after set should return the new value"


def test_unset_removes_the_key_then_refreshes(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset runs sops without stdin and drops the key from answers."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        removed = daemon.request(secretsd.Request(op="unset", key=FIRST_KEY))
        assert removed.ok is True, "unset should succeed"
        assert runner.calls[1] == (
            ["sops", "unset", fspath(file), f'["{FIRST_KEY}"]'],
            None,
        ), "unset should pass the key path without stdin"

        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.ok is False, "removed key should not resolve"
        assert after.error == "unknown key", "removed key should report unknown key"


def test_reverse_returns_only_exact_key(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exact reverse returns the matching key and no value."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op="reverse", value=SECOND_VALUE))
        assert response.ok is True, "exact reverse should succeed"
        assert response.data == [SECOND_KEY], "reverse should return only the key"


def test_reverse_near_returns_key_score_and_length(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Near reverse returns rendered rows and no value."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(
            secretsd.Request(op="reverse_near", value="alpha-val")
        )
        assert response.ok is True, "near reverse should succeed"
        assert response.data == [f"{FIRST_KEY} 100 {len(FIRST_VALUE)}"], (
            "near reverse should return a rendered row"
        )


def test_reverse_near_reports_total_when_truncated(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Near reverse appends one total line only when rows were capped."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    values = {
        f"00000000-0000-0000-0000-0000000000{index:02d}": "abcdefgh"
        for index in range(12)
    }
    runner = RecordingRunner(values)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op="reverse_near", value="abcdefgh"))
        assert response.ok is True, "near reverse should succeed"
        assert response.data is not None
        assert len(response.data) == 11
        assert response.data[-1] == "total 12 shown 10"


def test_socket_path_uses_runtime_directory_when_set(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The socket lives under XDG_RUNTIME_DIR when the variable is present."""
    runtime = Path(tmp_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", fspath(runtime))
    assert secretsd.socket_path() == runtime / "ledger-secrets.sock"


def test_socket_path_falls_back_to_the_cache_directory(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without XDG_RUNTIME_DIR the socket sits under the cache directory."""
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    cache = Path(tmp_path) / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", fspath(cache))
    path = secretsd.socket_path()
    assert path == cache / "ledger" / "secrets.sock", (
        "the fallback must live in the cache directory"
    )
    assert "__pycache__" not in path.parts, (
        "a directory tooling empties must not hold the socket"
    )


def test_socket_path_falls_back_to_the_home_cache(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset XDG_CACHE_HOME falls back to ~/.cache, so the path stays per-user."""
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    home = Path(tmp_path) / "home"
    monkeypatch.setenv("HOME", fspath(home))
    assert secretsd.socket_path() == home / ".cache" / "ledger" / "secrets.sock"


def test_a_changed_tmpdir_does_not_move_the_socket(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TMPDIR must not move the fallback, so a sandboxed client agrees with the owner."""
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    cache = Path(tmp_path) / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", fspath(cache))
    # A fresh process starts with no cached temp directory, so clear it each time.
    sandbox_tmp = Path(tmp_path) / "sandbox-tmp"
    owner_tmp = Path(tmp_path) / "owner-tmp"
    sandbox_tmp.mkdir()
    owner_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setenv("TMPDIR", fspath(sandbox_tmp))
    sandboxed = secretsd.socket_path()
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setenv("TMPDIR", fspath(owner_tmp))
    owner = secretsd.socket_path()
    assert owner == sandboxed, "a changed TMPDIR must not move the socket"
    assert owner == cache / "ledger" / "secrets.sock", (
        "the socket must sit in the cache directory, not a temp directory"
    )


def test_fresh_socket_is_created_private(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new daemon socket is a file with mode 0600."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "daemon should be serving"
        assert daemon.path.is_socket(), "daemon should create a unix socket file"
        socket_mode = S_IMODE(daemon.path.stat().st_mode)
        assert socket_mode == 0o600, "socket mode should be 0600"


def test_serve_creates_the_missing_fallback_directory(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fallback socket whose cache directory is absent still serves."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        monkeypatch.setenv("XDG_CACHE_HOME", fspath(Path(socket_dir) / "cache"))
        path = secretsd.socket_path()
        assert not path.parent.exists(), "the fixture must start without the directory"
        daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
        try:
            status = daemon.request(secretsd.Request(op="status"))
            assert status.ok is True, (
                "a missing cache directory must not stop the daemon"
            )
            assert path.is_socket(), "the daemon must bind inside the created directory"
        finally:
            daemon.close()


def test_serve_leaves_a_runtime_directory_path_to_fail_at_bind(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path outside the fallback is never created, so a broken runtime path is loud."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        monkeypatch.setenv("XDG_CACHE_HOME", fspath(Path(socket_dir) / "cache"))
        absent = Path(socket_dir) / "absent"
        with pytest.raises(OSError, match="No such file or directory"):
            secretsd.serve(
                path=absent / "s.sock", file=file, runner=runner, clock=clock
            )
        assert not absent.exists(), "a refused start must leave no directory behind"


def test_a_refused_start_creates_no_fallback_directory(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decrypt that fails does so before the fallback directory is made."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)

    def failing(args: list[str], input: str | None = None) -> str:
        """Raise what sops reports when it cannot decrypt the mapping."""
        raise CalledProcessError(1, ["injected-marker"])

    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        cache = Path(socket_dir) / "cache"
        monkeypatch.setenv("XDG_CACHE_HOME", fspath(cache))
        with pytest.raises(CalledProcessError):
            secretsd.serve(
                path=secretsd.socket_path(), file=file, runner=failing, clock=clock
            )
        assert not cache.exists(), "a failed decrypt must leave no directory behind"


def test_a_request_key_must_be_a_uuid() -> None:
    """A key that could reshape the sops path is rejected before it is used."""

    with pytest.raises(ValidationError):
        secretsd.Request(op="set", key='x"] ')


def test_a_stale_socket_does_not_block_the_next_start(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A socket left by a killed daemon is replaced, not fatal."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        path = Path(socket_dir) / "s.sock"
        stale = socket(AF_UNIX, SOCK_STREAM)
        stale.bind(fspath(path))
        stale.close()
        assert path.is_socket(), "the fixture must leave a socket behind"
        daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
        try:
            status = daemon.request(secretsd.Request(op="status"))
            assert status.ok is True, "a stale socket must not block the daemon"
            assert daemon.path.is_socket(), "the stale socket must be replaced"
        finally:
            daemon.close()


def test_an_exited_daemons_socket_is_replaced_by_the_next_serve(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stale socket left by an idle exit is replaced by the next daemon."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 0.01)

    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        path = Path(socket_dir) / "s.sock"
        first = DaemonHarness(
            monkeypatch, path, file, runner, clock, idle=1.0, hard=60.0
        )
        try:
            clock.now = 2.0
            first.thread.join(timeout=5)
            assert not first.thread.is_alive(), "the first daemon must exit on idle"
            assert path.is_socket(), "the exited daemon must leave a stale socket"
            second = DaemonHarness(monkeypatch, path, file, runner, clock)
            try:
                status = second.request(secretsd.Request(op="status"))
                assert status.ok is True, "the next serve must replace the stale socket"
                assert status.data == "unlocked", "the replacement must serve requests"
            finally:
                second.close()
        finally:
            first.close()


def test_a_file_at_the_socket_path_is_refused() -> None:
    """A file parked at the socket path is reported, never destroyed."""
    with TemporaryDirectory(prefix="sd-", dir=gettempdir()) as socket_dir:
        path = Path(socket_dir) / "s.sock"
        path.write_text("parked")
        with pytest.raises(OSError, match="is not a socket"):
            secretsd._remove_stale_socket(path)
        assert path.read_text() == "parked", "the parked file must survive"


def test_a_second_daemon_refuses_a_running_socket(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start on a live socket is refused instead of stealing it."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    refusals: list[OSError] = []

    def start_again(path: Path) -> None:
        """Run a second daemon on ``path`` and keep the refusal it raises."""
        try:
            secretsd.serve(path=path, file=file, runner=runner, clock=clock)
        except OSError as exc:
            refusals.append(exc)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        second = Thread(target=start_again, args=(daemon.path,), daemon=True)
        second.start()
        second.join(timeout=5)
        assert not second.is_alive(), "the second daemon must stop instead of serving"
        assert len(refusals) == 1, "the second daemon must raise exactly once"
        assert "in use by a running daemon" in str(refusals[0])
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the running daemon must keep serving"


def test_a_connect_and_close_leaves_no_traceback(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe that connects and closes is not an error, so the daemon stays quiet."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        with socket(AF_UNIX, SOCK_STREAM) as probe:
            probe.connect(fspath(daemon.path))
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must keep serving after a probe"
    captured = capsys.readouterr()
    assert captured.err == "", "a connect-and-close probe must not print a traceback"


@pytest.mark.parametrize(
    "payload",
    [b"not json\n", b"\xff\xfe\n"],
    ids=["malformed-json", "invalid-utf8"],
)
def test_a_malformed_request_line_gets_an_error_response(
    payload: bytes,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Garbage is answered with one error line, not a traceback."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        with socket(AF_UNIX, SOCK_STREAM) as junk:
            junk.connect(fspath(daemon.path))
            junk.settimeout(5.0)
            junk.sendall(payload)
            raw = b""
            while not raw.endswith(b"\n"):
                chunk = junk.recv(4096)
                assert chunk, "a bad request must still get one line back"
                raw += chunk
        response = secretsd.Response.model_validate_json(raw.decode("utf-8"))
        assert response.ok is False, "a bad request must not succeed"
        assert response.error == "bad request", "a bad request must say bad request"
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must keep serving after a bad request"
    captured = capsys.readouterr()
    assert captured.err == "", "a bad request must not print a traceback"


def test_a_client_disconnect_after_a_request_is_quiet(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A client that disconnects after its request is answered quietly."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    inner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    waiting = Event()
    release = Event()
    calls = 0

    def clock() -> float:
        """Pause the first request until the client has closed its connection."""
        nonlocal calls
        calls += 1
        if calls == 2:
            waiting.set()
            release.wait(timeout=5.0)
        return 0.0

    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 60.0)
    with running_daemon(monkeypatch, file, inner, clock) as daemon:
        client = socket(AF_UNIX, SOCK_STREAM)
        try:
            client.connect(fspath(daemon.path))
            payload = secretsd.Request(op="status").model_dump_json() + "\n"
            client.sendall(payload.encode("utf-8"))
            assert waiting.wait(timeout=5.0), "the daemon must read the request"
        finally:
            client.close()
            release.set()
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must keep serving after a disconnect"
    captured = capsys.readouterr()
    assert captured.err == "", "a disconnected client must not print a traceback"


def test_a_silent_client_cannot_stall_the_daemon(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A connection that sends no request line is closed on its deadline."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    monkeypatch.setattr(secretsd, "_READ_TIMEOUT", 0.2)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        with socket(AF_UNIX, SOCK_STREAM) as silent:
            silent.connect(fspath(daemon.path))
            silent.settimeout(2.0)
            assert silent.recv(1) == b"", (
                "a silent client must be closed on its deadline"
            )
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must serve once the silent client is gone"
    captured = capsys.readouterr()
    assert captured.err == "", "a silent client must not print a traceback"
