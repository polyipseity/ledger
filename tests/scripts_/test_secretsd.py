"""Tests for the in-memory value daemon in :mod:`scripts.secretsd`.

The fixtures use UUID-shaped keys and synthetic values. No test prints a
value; responses are checked through the daemon's JSON line protocol.
"""

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from json import dumps, loads
from os import PathLike, close, environ, fspath, utime
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket
from socketserver import BaseRequestHandler
from stat import S_IMODE
from subprocess import CalledProcessError, run
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import monotonic, sleep
from types import TracebackType
from typing import Literal, Self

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

"""Third synthetic UUID-shaped key used by the fixtures."""
THIRD_KEY = "33333333-3333-4333-8333-333333333333"

"""Synthetic initial value for the third key."""
THIRD_VALUE = "delta-value-0003"

"""Synthetic replacement value used by write and refresh tests."""
NEW_VALUE = "charlie-value-0003"

"""Fixed mtime used to make refresh detection deterministic."""
BASE_MTIME = 1_000_000_000


def _envelope(token: str, request: secretsd.Request) -> bytes:
    """Build one newline-terminated wire envelope for ``request``."""
    frame = dumps(
        {"token": token, "request": request.model_dump(mode="json")},
        separators=(",", ":"),
    )
    return (frame + "\n").encode("utf-8")


def _connect(port: int) -> socket:
    """Open a fresh loopback connection, retrying while the daemon accepts."""
    for _ in range(200):
        client = socket(AF_INET, SOCK_STREAM)
        client.settimeout(5)
        try:
            client.connect(("127.0.0.1", port))
            return client
        except ConnectionRefusedError:
            client.close()
            sleep(0.005)
    raise AssertionError("daemon did not accept a connection")


def _exchange(port: int, payload: bytes) -> secretsd.Response:
    """Send one raw request line to ``port`` and parse one response line."""
    client = _connect(port)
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
        if args[0] == "/usr/bin/env":
            if args[2] != "sops" or args[3] != "edit":
                raise AssertionError("env must wrap sops edit")
            self.document = {key: self.document[key] for key in sorted(self.document)}
        elif args[1] == "set":
            if input is None:
                raise AssertionError("sops set expects a JSON string on stdin")
            try:
                decoded = loads(input)
            except ValueError as exc:
                raise AssertionError("sops set stdin is not valid JSON") from exc
            if not isinstance(decoded, str):
                raise AssertionError("sops set stdin must decode to a JSON string")
            self.document[args[3][2:-2]] = decoded
        elif args[1] == "unset":
            del self.document[args[3][2:-2]]
        return dumps(self.document)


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
        if self.failing is not None and self.failing in args:
            if self.missing:
                raise FileNotFoundError("sops")
            raise CalledProcessError(1, args, stderr="boom")
        return self.inner(args, input)


class DaemonHarness:
    """Run the real daemon in a thread and speak its newline protocol."""

    path: Path
    endpoint: secretsd.Endpoint
    thread: Thread
    server: secretsd._TcpServer
    errors: list[BaseException]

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
        """Start ``secretsd.serve`` against a fresh loopback endpoint file."""
        servers: list[secretsd._TcpServer] = []
        published: list[secretsd.Endpoint] = []
        real_server = secretsd._TCPServer
        real_write_endpoint = secretsd._write_endpoint

        def record_write_endpoint(path: Path, endpoint: secretsd.Endpoint) -> None:
            """Write the endpoint and record what the new daemon published."""
            real_write_endpoint(path, endpoint)
            published.append(endpoint)

        class RecordingServer:
            """Wrap a real TCP server so the harness can stop it later."""

            inner: secretsd._TcpServer

            def __init__(
                self,
                server_address: tuple[str, int],
                RequestHandlerClass: type[BaseRequestHandler],
            ) -> None:
                """Bind a real server and register the wrapper."""
                self.inner = real_server(server_address, RequestHandlerClass)
                servers.append(self)

            @property
            def server_address(self) -> tuple[str, int]:
                """Return the address the wrapped server bound."""
                return self.inner.server_address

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

            def server_close(self) -> None:
                """Close the wrapped listener."""
                self.inner.server_close()

        def factory(
            server_address: tuple[str, int], handler: type[BaseRequestHandler]
        ) -> secretsd._TcpServer:
            """Build a recording server in place of the real one."""
            return RecordingServer(server_address, handler)

        monkeypatch.setattr(secretsd, "_TCPServer", factory)
        monkeypatch.setattr(secretsd, "_write_endpoint", record_write_endpoint)
        self.path = Path(path)
        self.errors = []

        def run_daemon() -> None:
            """Run the daemon and record any exception that escapes it."""
            try:
                secretsd.serve(
                    path=path,
                    file=file,
                    runner=runner,
                    clock=clock,
                    idle=idle,
                    hard=hard,
                )
            except BaseException as exc:
                self.errors.append(exc)
                raise

        self.thread = Thread(target=run_daemon, daemon=True)
        self.thread.start()
        deadline = monotonic() + 5
        endpoint: secretsd.Endpoint | None = None
        while monotonic() < deadline:
            if servers and published:
                endpoint = published[0]
                if endpoint.port == servers[0].server_address[1]:
                    break
                endpoint = None
            if not self.thread.is_alive():
                break
            sleep(0.005)
        if not servers or endpoint is None:
            raise AssertionError("daemon did not publish its loopback endpoint")
        self.server = servers[0]
        self.endpoint = endpoint

    def exchange(self, payload: bytes) -> secretsd.Response:
        """Send one raw request line and parse one response line."""
        return _exchange(self.endpoint.port, payload)

    def request(self, request: secretsd.Request) -> secretsd.Response:
        """Send one token-enveloped request line and parse one response line."""
        return self.exchange(_envelope(self.endpoint.token, request))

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
    """Yield a started daemon and always shut it down afterwards."""
    with TemporaryDirectory(prefix="sd-") as endpoint_dir:
        path = Path(endpoint_dir) / "daemon.json"
        harness = DaemonHarness(
            monkeypatch, path, file, runner, clock, idle=idle, hard=hard
        )
        try:
            yield harness
        finally:
            harness.close()


@pytest.mark.parametrize(
    ("started", "touched", "locked", "now", "expected"),
    [
        pytest.param(0.0, 0.0, False, 599.0, False, id="fresh"),
        pytest.param(0.0, 0.0, False, 600.0, True, id="idle"),
        pytest.param(0.0, 7199.0, False, 7200.0, True, id="hard"),
        pytest.param(0.0, 0.0, True, 1.0, True, id="locked"),
    ],
)
def test_expired_covers_the_idle_window_the_hard_window_and_a_locked_state(
    started: float,
    touched: float,
    locked: bool,
    now: float,
    expected: bool,
) -> None:
    """The expiry predicate reports fresh, idle, hard, and locked states."""
    state = secretsd._State(
        values={},
        mtime_ns=BASE_MTIME,
        started=started,
        touched=touched,
        locked=locked,
    )
    assert secretsd._expired(state, now, 600.0, 7200.0) is expected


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
    ("op", "key", "value"),
    [
        pytest.param("get", FIRST_KEY, None, id="get"),
        pytest.param("reverse", None, FIRST_VALUE, id="reverse"),
        pytest.param("reverse_near", None, "alpha-val", id="reverse-near"),
        pytest.param("reverse_prefix", None, "alpha", id="reverse-prefix"),
        pytest.param("reverse_suffix", None, "0001", id="reverse-suffix"),
        pytest.param("set", FIRST_KEY, NEW_VALUE, id="set"),
        pytest.param("unset", FIRST_KEY, None, id="unset"),
        pytest.param("status", None, None, id="status"),
    ],
)
def test_an_expired_request_answers_locked_and_then_exits(
    op: Literal[
        "get",
        "reverse",
        "reverse_near",
        "reverse_prefix",
        "reverse_suffix",
        "set",
        "unset",
        "status",
    ],
    key: str | None,
    value: str | None,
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
        response = daemon.request(secretsd.Request(op=op, key=key, value=value))
        assert response.ok is False, "expired operation must not succeed"
        assert response.error == "locked", "expired operation must report locked"
        assert response.data is None, "expired operation must return no data"
        daemon.thread.join(timeout=5)
        assert not daemon.thread.is_alive(), "a locked daemon must stop after answering"
        assert not daemon.path.exists(), "clean shutdown must remove the endpoint file"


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
    """A daemon whose window closes stops on its own and removes its endpoint."""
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
        assert not daemon.path.exists(), (
            "the stopped daemon must remove its own endpoint file"
        )
        assert len(runner.calls) == 1, "startup must decrypt once and serve nothing"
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
            dumps(NEW_VALUE),
        ), "set should pass the key path and the JSON-encoded value on stdin"
        assert runner.calls[2][0] == [
            "sops",
            "--decrypt",
            "--output-type",
            "json",
            fspath(file),
        ], "set should refresh the mapping"

        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.data == NEW_VALUE, "get after set should return the new value"


def test_set_of_a_new_key_sorts_the_mapping_before_refreshing(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new key is sorted through the sops editor before the refresh."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        written = daemon.request(
            secretsd.Request(op="set", key=FIRST_KEY, value=FIRST_VALUE)
        )
        assert written.ok is True, "adding a key should succeed"
        assert runner.calls[1] == (
            [
                "sops",
                "set",
                fspath(file),
                f'["{FIRST_KEY}"]',
                "--value-stdin",
            ],
            dumps(FIRST_VALUE),
        ), "the new key must first land through sops set"
        edit_args = runner.calls[2][0]
        assert edit_args[0] == "/usr/bin/env", "the sort must set SOPS_EDITOR"
        assert edit_args[1].startswith("SOPS_EDITOR="), (
            "the sort must pass the editor module to sops"
        )
        assert "-m scripts.sort_mapping" in edit_args[1], (
            "the editor must invoke the sorting module"
        )
        assert edit_args[2:] == ["sops", "edit", fspath(file)], (
            "the sort must edit the encrypted mapping itself"
        )
        assert runner.calls[3][0] == [
            "sops",
            "--decrypt",
            "--output-type",
            "json",
            fspath(file),
        ], "the edit should refresh the mapping"
        assert list(runner.document) == [FIRST_KEY, SECOND_KEY], (
            "the edited mapping must keep its sorted order"
        )
        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.data == FIRST_VALUE, "get after set should return the new value"


def test_a_write_to_an_unsorted_mapping_sorts_it_before_refreshing(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Editing or deleting in an unsorted mapping sorts it before the refresh."""
    for op in ("set", "unset"):
        file = Path(tmp_path) / f"{op}-mappings.yml"
        file.write_text("placeholder")
        utime(file, ns=(BASE_MTIME, BASE_MTIME))
        clock = Clock(0.0)
        runner = RecordingRunner(
            {
                SECOND_KEY: SECOND_VALUE,
                THIRD_KEY: THIRD_VALUE,
                FIRST_KEY: FIRST_VALUE,
            }
        )
        request = (
            secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE)
            if op == "set"
            else secretsd.Request(op="unset", key=THIRD_KEY)
        )
        expected_document = (
            {
                FIRST_KEY: NEW_VALUE,
                SECOND_KEY: SECOND_VALUE,
                THIRD_KEY: THIRD_VALUE,
            }
            if op == "set"
            else {FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE}
        )
        with running_daemon(monkeypatch, file, runner, clock) as daemon:
            response = daemon.request(request)
            assert response.ok is True, f"{op} on an unsorted mapping should succeed"
            assert runner.calls[1][0][0] == "sops", (
                f"{op} must first change the mapping through sops"
            )
            assert runner.calls[2][0][0] == "/usr/bin/env", (
                f"{op} on an unsorted mapping must sort it through sops edit"
            )
            assert runner.calls[2][0][2:] == ["sops", "edit", fspath(file)], (
                "the sort must edit the encrypted file"
            )
            assert runner.calls[3][0][1] == "--decrypt", (
                "the sorted mapping must refresh the cache"
            )
            assert runner.document == expected_document, (
                "the refreshed document must hold the edited values"
            )
            assert list(runner.document) == sorted(expected_document), (
                "the refreshed document must keep the sorted order"
            )


def test_a_sort_edit_failure_names_the_landed_write(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed sort reports that the write landed and keeps the old cache."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    inner = RecordingRunner({SECOND_KEY: SECOND_VALUE, FIRST_KEY: FIRST_VALUE})
    runner = FailingRunner(inner)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        runner.failing = "edit"
        refusal = daemon.request(
            secretsd.Request(op="set", key=FIRST_KEY, value=NEW_VALUE)
        )
        assert refusal.ok is False, "a failed sort must not report success"
        assert refusal.error == "write applied, sort failed", (
            "the refusal must say the change landed before the sort failed"
        )
        assert inner.document[FIRST_KEY] == NEW_VALUE, (
            "the mutation must have landed before the sort failed"
        )
        cached = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert cached.data == FIRST_VALUE, "a failed sort must keep the old cache"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param('say "hi" \\ bye', id="quotes-and-backslash"),
    ],
)
def test_set_sends_json_encoded_stdin_for_special_values(
    value: str,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A set JSON-encodes empty and metacharacter values and reads them back."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        written = daemon.request(secretsd.Request(op="set", key=FIRST_KEY, value=value))
        assert written.ok is True, "set should succeed"
        stdin = runner.calls[1][1]
        assert stdin is not None, "set must pass a value on stdin"
        assert loads(stdin) == value, "stdin must be JSON that decodes to the value"
        after = daemon.request(secretsd.Request(op="get", key=FIRST_KEY))
        assert after.ok is True, "get after set should succeed"
        assert after.data == value, "get after set should return the value unchanged"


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


@pytest.mark.parametrize(
    ("op", "needle"),
    [
        pytest.param("reverse_prefix", "alph", id="prefix"),
        pytest.param("reverse_suffix", "tail", id="suffix"),
    ],
)
def test_reverse_prefix_and_suffix_return_every_matching_key_in_mapping_order(
    op: Literal["reverse_prefix", "reverse_suffix"],
    needle: str,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Literal edge reverse returns every matching key in mapping order and no value."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    document = {
        f"00000000-0000-0000-0000-0000000000{index:02d}": f"alph-{index:02d}-tail"
        for index in reversed(range(12))
    }

    def runner(args: list[str], input: str | None = None) -> str:
        """Return the synthetic document in insertion order."""
        del args, input
        return dumps(document)

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op=op, value=needle))
        assert response.ok is True, "literal edge reverse should succeed"
        assert response.data == list(document), (
            "every matching key must return in mapping order without a cap"
        )
        rendered = response.model_dump_json()
        assert all(value not in rendered for value in document.values()), (
            "literal edge reverse must return no value"
        )


@pytest.mark.parametrize(
    ("op", "needle"),
    [
        pytest.param("reverse_prefix", "alp", id="prefix"),
        pytest.param("reverse_suffix", "001", id="suffix"),
    ],
)
def test_reverse_prefix_and_suffix_ignore_short_needles_at_the_wire_boundary(
    op: Literal["reverse_prefix", "reverse_suffix"],
    needle: str,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A three-character matching edge needle returns no keys at the daemon boundary."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op=op, value=needle))
        assert response.ok is True, "short edge reverse should succeed"
        assert response.data == [], "a needle under four characters returns no keys"


@pytest.mark.parametrize(
    "op",
    [
        pytest.param("reverse_prefix", id="prefix"),
        pytest.param("reverse_suffix", id="suffix"),
    ],
)
def test_reverse_prefix_and_suffix_return_an_empty_list_when_nothing_matches(
    op: Literal["reverse_prefix", "reverse_suffix"],
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A literal edge needle with no match returns an empty key list."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op=op, value="zzzz"))
        assert response.ok is True, "literal edge reverse should succeed"
        assert response.data == [], "no matching edge should return an empty list"


@pytest.mark.parametrize(
    "op",
    [
        pytest.param("reverse_prefix", id="prefix"),
        pytest.param("reverse_suffix", id="suffix"),
    ],
)
def test_reverse_prefix_and_suffix_report_missing_value(
    op: Literal["reverse_prefix", "reverse_suffix"],
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A literal edge request without a value keeps the missing value refusal."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.request(secretsd.Request(op=op))
        assert response.ok is False, "a request without a value must not succeed"
        assert response.error == "missing value", (
            "a request without a value keeps the existing refusal"
        )
        assert response.data is None, "a refused request must return no data"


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


def test_endpoint_path_is_repo_local() -> None:
    """The endpoint file lives inside this checkout's cache directory."""
    repository = Path(__file__).resolve().parents[2]
    path = secretsd.endpoint_path()
    assert path == repository / ".cache" / "ledger" / "daemon.json"
    assert path.is_relative_to(repository)


def test_endpoint_path_ignores_environment_directories(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """HOME, TMPDIR, and XDG directories never move the repo-local endpoint."""
    repository = Path(__file__).resolve().parents[2]
    expected = repository / ".cache" / "ledger" / "daemon.json"
    environment = {
        variable: fspath(Path(tmp_path) / variable.lower())
        for variable in ("HOME", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME")
    }
    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    assert secretsd.endpoint_path() == expected, (
        "environment directories must not move the repo-local endpoint"
    )
    completed = run(
        [
            sys.executable,
            "-c",
            "from scripts import secretsd; print(secretsd.endpoint_path())",
        ],
        cwd=fspath(repository),
        env={**environ, **environment},
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    assert completed.stdout.decode("utf-8").strip() == fspath(expected), (
        "a fresh interpreter must resolve the same repo-local endpoint"
    )


@pytest.mark.parametrize(
    ("port", "token"),
    [
        pytest.param(0, "token", id="port-zero"),
        pytest.param(65536, "token", id="port-high"),
        pytest.param(1234, "", id="empty-token"),
    ],
)
def test_endpoint_rejects_invalid_port_or_token(port: int, token: str) -> None:
    """The endpoint model bounds the port and requires a non-empty token."""
    with pytest.raises(ValidationError):
        secretsd.Endpoint(port=port, token=token)


def test_endpoint_publishes_a_port_and_hex_token(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A serving daemon publishes a loopback port and a 256-bit hex token."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        assert 1 <= daemon.endpoint.port <= 65535, "the port must be usable"
        assert len(daemon.endpoint.token) == 64, "the token must be 32 bytes of hex"
        assert set(daemon.endpoint.token) <= set("0123456789abcdef")
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "a token-authenticated request should succeed"


def test_endpoint_file_is_created_private(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new daemon endpoint file has mode 0600."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "daemon should be serving"
        assert daemon.path.is_file(), "daemon should create a regular endpoint file"
        endpoint_mode = S_IMODE(daemon.path.stat().st_mode)
        assert endpoint_mode == 0o600, "endpoint mode should be 0600"


def test_endpoint_directory_is_created_only_after_decrypt(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing endpoint directory is created privately once decrypt succeeds."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"
    assert not path.parent.exists(), "the fixture must start without the directory"

    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon should serve from the created directory"
        assert path.is_file(), "the endpoint should live inside the created directory"
        assert S_IMODE(path.parent.stat().st_mode) == 0o700, (
            "the endpoint directory should be private"
        )
    finally:
        daemon.close()


def test_a_refused_start_creates_no_endpoint_directory(
    tmp_path: PathLike[str],
) -> None:
    """A decrypt that fails does so before the endpoint directory is made."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"

    def failing(args: list[str], input: str | None = None) -> str:
        """Raise what sops reports when it cannot decrypt the mapping."""
        raise CalledProcessError(1, ["injected-marker"])

    with pytest.raises(CalledProcessError):
        secretsd.serve(path=path, file=file, runner=failing, clock=clock)
    assert not path.parent.exists(), "a failed decrypt must leave no directory behind"


def test_detached_env_constant_names_the_literal() -> None:
    """The detached daemon environment flag keeps its literal contract name."""
    assert secretsd.DETACHED_ENV == "LEDGER_SECRETS_DETACHED"


@pytest.mark.parametrize(
    ("detached", "expected"),
    [
        pytest.param("1", [True], id="detached"),
        pytest.param(None, [], id="attached"),
    ],
)
def test_stderr_redirects_only_for_a_detached_daemon(
    detached: str | None,
    expected: list[bool],
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A detached daemon redirects stderr once, after publishing its endpoint."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE})
    path = Path(tmp_path) / "daemon.json"
    published: list[bool] = []

    def record_detach() -> None:
        """Record whether the endpoint was already published."""
        published.append(path.is_file())

    if detached is None:
        monkeypatch.delenv(secretsd.DETACHED_ENV, raising=False)
    else:
        monkeypatch.setenv(secretsd.DETACHED_ENV, detached)
    monkeypatch.setattr(secretsd, "_detach_stderr", record_detach, raising=False)
    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must serve after its startup hook"
    finally:
        daemon.close()
    assert published == expected


def test_detached_stderr_writes_are_discarded() -> None:
    """After detaching, writes to fd 2 go to the null device, not the caller's stderr."""
    repository = Path(__file__).resolve().parents[2]
    script = (
        "import os\n"
        "from scripts import secretsd\n"
        "secretsd._detach_stderr()\n"
        "os.write(2, b'synthetic-detached-marker')\n"
    )
    completed = run(
        [sys.executable, "-c", script],
        cwd=fspath(repository),
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert completed.returncode == 0
    assert completed.stderr == b""


def test_decrypt_refuses_a_malformed_mapping_without_echoing_it() -> None:
    """A decrypted document of the wrong shape raises a fixed error, never its content."""
    sentinel = "synthetic-decrypted-sentinel"

    def malformed(args: list[str], input: str | None = None) -> str:
        """Return a decrypted document whose value is not a string."""
        del args, input
        return dumps({FIRST_KEY: {"nested": sentinel}})

    with pytest.raises(
        ValueError, match="decrypted mapping is not a JSON string map"
    ) as caught:
        secretsd._decrypt(malformed, "synthetic.yml")
    assert sentinel not in str(caught.value)


def test_a_request_key_must_be_a_uuid() -> None:
    """A key that could reshape the sops path is rejected before it is used."""

    with pytest.raises(ValidationError):
        secretsd.Request(op="set", key='x"] ')


def test_a_stale_endpoint_is_replaced_by_the_next_start(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid endpoint left by a killed daemon is replaced, not fatal."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"
    path.parent.mkdir(parents=True)
    with socket(AF_INET, SOCK_STREAM) as closed:
        closed.bind(("127.0.0.1", 0))
        stale_port = closed.getsockname()[1]
    stale = secretsd.Endpoint(port=stale_port, token="stale-token")
    path.write_text(stale.model_dump_json(), encoding="utf-8")

    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "a stale endpoint must not block the daemon"
        assert daemon.endpoint.token != stale.token, (
            "the stale endpoint must be replaced"
        )
    finally:
        daemon.close()


def test_a_stale_endpoint_with_a_reused_port_is_replaced(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale endpoint whose port now belongs to another listener is replaced."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"
    path.parent.mkdir(parents=True)
    with socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        reused_port = listener.getsockname()[1]
        stale = secretsd.Endpoint(port=reused_port, token="reused-port-token")
        path.write_text(stale.model_dump_json(), encoding="utf-8")
        daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
        try:
            status = daemon.request(secretsd.Request(op="status"))
            assert status.ok is True, "the daemon must serve its own endpoint"
            assert daemon.endpoint != stale, "the stale endpoint must be replaced"
            published = secretsd.Endpoint.model_validate_json(
                path.read_text(encoding="utf-8")
            )
            assert published == daemon.endpoint, (
                "the published endpoint must belong to the new daemon"
            )
        finally:
            daemon.close()


def test_endpoint_removal_waits_for_the_startup_lock(
    tmp_path: PathLike[str],
) -> None:
    """Removing an endpoint waits until the startup lock is released."""
    path = Path(tmp_path) / "daemon.json"
    endpoint = secretsd.Endpoint(port=12345, token="removal-token")
    path.write_text(endpoint.model_dump_json(), encoding="utf-8")
    held = Event()
    release = Event()

    def hold() -> None:
        """Hold the startup lock until the test releases it."""
        with secretsd._startup_lock(path.parent / secretsd._LOCK_FILE_NAME):
            held.set()
            release.wait(timeout=5.0)

    holder = Thread(target=hold, daemon=True)
    remover = Thread(
        target=secretsd._remove_endpoint,
        args=(path, endpoint),
        daemon=True,
    )
    holder.start()
    try:
        assert held.wait(timeout=5.0), "the test must acquire the startup lock"
        remover.start()
        deadline = monotonic() + 0.2
        while remover.is_alive() and monotonic() < deadline:
            sleep(0.005)
        assert path.exists(), "removal must wait while the startup lock is held"
        assert remover.is_alive(), "removal must still be waiting for the lock"
    finally:
        release.set()
    holder.join(timeout=5.0)
    remover.join(timeout=5.0)
    assert not holder.is_alive(), "the lock holder must stop"
    assert not remover.is_alive(), "the remover must finish after the lock is free"
    assert not path.exists(), "removal must unlink the endpoint once unlocked"


def test_release_endpoint_closes_the_owner_while_holding_the_startup_lock(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner fd closes while the startup lock is still held."""
    path = Path(tmp_path) / "daemon.json"
    endpoint = secretsd.Endpoint(port=12345, token="release-lock-token")
    path.write_text(endpoint.model_dump_json(), encoding="utf-8")
    owner = secretsd._acquire_owner_lock(Path(tmp_path) / "owner.lock")
    assert owner is not None, "the test must open a synthetic owner fd"
    real_startup_lock = secretsd._startup_lock
    lock_state = {"inside": False}

    @contextmanager
    def tracking_startup_lock(lock_file: Path) -> Iterator[None]:
        """Record whether the startup lock is held during the block."""
        with real_startup_lock(lock_file):
            lock_state["inside"] = True
            try:
                yield
            finally:
                lock_state["inside"] = False

    real_close = secretsd.os.close
    closes: list[tuple[int, bool]] = []

    def recording_close(descriptor: int) -> None:
        """Record the owner close and whether the startup lock was held."""
        if descriptor == owner:
            closes.append((descriptor, lock_state["inside"]))
        real_close(descriptor)

    monkeypatch.setattr(secretsd, "_startup_lock", tracking_startup_lock)
    monkeypatch.setattr(secretsd.os, "close", recording_close)
    secretsd._release_endpoint(path, endpoint, owner)
    assert closes == [(owner, True)], (
        "the owner fd must close before the startup lock is released"
    )
    assert lock_state["inside"] is False, "release must let go of the startup lock"
    assert not path.exists(), "release must remove its own endpoint"


def test_release_endpoint_propagates_an_owner_close_failure_and_retries_the_close(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed owner close propagates after the fallback close releases the fd."""
    path = Path(tmp_path) / "daemon.json"
    endpoint = secretsd.Endpoint(port=12345, token="release-failure-token")
    path.write_text(endpoint.model_dump_json(), encoding="utf-8")
    owner = secretsd._acquire_owner_lock(Path(tmp_path) / "owner.lock")
    assert owner is not None, "the test must open a synthetic owner fd"
    real_close = secretsd.os.close
    attempts: list[int] = []

    def flaky_close(descriptor: int) -> None:
        """Fail the first owner close, then delegate to the real close."""
        if descriptor == owner:
            attempts.append(descriptor)
            if len(attempts) == 1:
                raise OSError("injected owner close failure")
        real_close(descriptor)

    monkeypatch.setattr(secretsd.os, "close", flaky_close)
    with pytest.raises(OSError, match="injected owner close failure"):
        secretsd._release_endpoint(path, endpoint, owner)
    assert attempts == [owner, owner], "the fallback close must retry the owner fd"
    assert not path.exists(), "release must still remove its own endpoint"
    with pytest.raises(OSError):
        secretsd.os.fstat(owner)


def test_acquire_owner_lock_retries_past_a_concurrent_probe(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lock held briefly by a client probe is retried before refusing."""
    lock_file = Path(tmp_path) / secretsd._OWNER_LOCK_FILE_NAME
    held = secretsd._acquire_owner_lock(lock_file)
    assert held is not None, "the test must hold the owner lock"
    held_fd: int = held
    sleeps: list[float] = []

    def release_on_first_sleep(interval: float) -> None:
        """Release the held lock on the first retry delay."""
        sleeps.append(interval)
        if len(sleeps) == 1:
            close(held_fd)

    monkeypatch.setattr(secretsd, "sleep", release_on_first_sleep, raising=False)
    acquired: int | None = None
    try:
        acquired = secretsd._acquire_owner_lock(lock_file)
        assert acquired is not None, "a probe-held lock must be retried, not refused"
        assert sleeps == [secretsd._OWNER_LOCK_RETRY_INTERVAL]
    finally:
        if not sleeps:
            close(held_fd)
        if acquired is not None:
            close(acquired)


def test_a_corrupt_endpoint_is_replaced_by_the_next_start(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A corrupt endpoint file is overwritten with a fresh endpoint."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not-json", encoding="utf-8")

    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "a corrupt endpoint must not block the daemon"
        published = secretsd.Endpoint.model_validate_json(
            path.read_text(encoding="utf-8")
        )
        assert published == daemon.endpoint, "the endpoint must be replaced"
    finally:
        daemon.close()


def test_clean_shutdown_removes_its_endpoint(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clean shutdown removes the endpoint file it published."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "daemon.json"

    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        assert path.is_file(), "a serving daemon must publish its endpoint"
    finally:
        daemon.close()
    assert not path.exists(), "clean shutdown must remove its own endpoint"


def test_a_clean_exit_succeeds_when_the_endpoint_directory_vanished(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clean exit still closes the owner fd after its endpoint directory vanishes."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "cache" / "ledger" / "daemon.json"
    renamed = Path(tmp_path) / "vanished"
    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    try:
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must serve before its directory vanishes"
        daemon.path.parent.rename(renamed)
    finally:
        daemon.close()
    assert daemon.errors == [], (
        "a vanished endpoint directory must not fail clean daemon exit"
    )
    owner = secretsd._acquire_owner_lock(renamed / secretsd._OWNER_LOCK_FILE_NAME)
    assert owner is not None, "cleanup must close the owner lock fd"
    close(owner)


def test_a_failure_after_claim_releases_the_endpoint_and_owner_lock(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exception after claiming the endpoint still releases ownership."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE})
    path = Path(tmp_path) / "daemon.json"

    def fail_shutdown(target: Callable[[], None]) -> secretsd._Shutdown:
        """Raise instead of constructing the shutdown controller."""
        del target
        raise RuntimeError("injected shutdown failure")

    monkeypatch.setattr(secretsd, "_Shutdown", fail_shutdown)
    with pytest.raises(RuntimeError, match="injected shutdown failure"):
        secretsd.serve(path=path, file=file, runner=runner, clock=clock)
    assert not path.exists(), "the claimed endpoint must be released"
    owner = secretsd._acquire_owner_lock(path.parent / secretsd._OWNER_LOCK_FILE_NAME)
    assert owner is not None, "the owner lock fd must be closed after the failure"
    close(owner)


def test_shutdown_request_runs_once() -> None:
    """A second shutdown request does not run the callback again."""
    done = Event()
    calls = 0

    def target() -> None:
        """Count the callback run and signal completion."""
        nonlocal calls
        calls += 1
        done.set()

    shutdown = secretsd._Shutdown(target)
    shutdown.request()
    shutdown.request()
    assert done.wait(timeout=5.0), "the shutdown callback must run"
    assert calls == 1, "the shutdown callback must run once"
    assert shutdown.wait(0) is True, "shutdown must be observable after request"


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param("token", id="token"),
        pytest.param("port", id="port"),
    ],
)
def test_shutdown_keeps_a_replacement_daemons_endpoint(
    changed: str,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shutdown never unlinks an endpoint that differs in port or token."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "daemon.json"

    daemon = DaemonHarness(monkeypatch, path, file, runner, clock)
    if changed == "token":
        replacement = secretsd.Endpoint(
            port=daemon.endpoint.port, token="replacement-token"
        )
    elif changed == "port":
        other_port = 1 if daemon.endpoint.port != 1 else 2
        replacement = secretsd.Endpoint(port=other_port, token=daemon.endpoint.token)
    else:
        raise AssertionError("unknown replacement field")
    try:
        path.write_text(replacement.model_dump_json(), encoding="utf-8")
    finally:
        daemon.close()
    current = secretsd.Endpoint.model_validate_json(path.read_text(encoding="utf-8"))
    assert current == replacement, "a replacement endpoint must survive shutdown"


def test_an_exited_daemons_endpoint_is_replaced_by_the_next_serve(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an idle exit removes its endpoint, the next serve starts cleanly."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 0.01)
    path = Path(tmp_path) / "daemon.json"

    first = DaemonHarness(monkeypatch, path, file, runner, clock, idle=1.0, hard=60.0)
    try:
        clock.now = 2.0
        first.thread.join(timeout=5)
        assert not first.thread.is_alive(), "the first daemon must exit on idle"
        assert not path.exists(), "the exited daemon must remove its endpoint"
        second = DaemonHarness(monkeypatch, path, file, runner, clock)
        try:
            status = second.request(secretsd.Request(op="status"))
            assert status.ok is True, "the next serve must publish a new endpoint"
            assert status.data == "unlocked", "the replacement must serve requests"
        finally:
            second.close()
    finally:
        first.close()


def test_a_directory_at_the_endpoint_path_is_refused(
    tmp_path: PathLike[str],
) -> None:
    """A directory parked at the endpoint path is reported, never destroyed."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "daemon.json"
    path.mkdir()

    with pytest.raises(OSError, match="is not a regular file"):
        secretsd.serve(path=path, file=file, runner=runner, clock=clock)
    assert path.is_dir(), "the parked directory must survive"


def test_a_symlink_at_the_endpoint_path_is_refused(
    tmp_path: PathLike[str],
) -> None:
    """A symlink at the endpoint path is refused without touching its target."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    path = Path(tmp_path) / "daemon.json"
    target = Path(tmp_path) / "parked.txt"
    target.write_text("parked", encoding="utf-8")
    path.symlink_to(target)

    with pytest.raises(OSError, match="is not a regular file"):
        secretsd.serve(path=path, file=file, runner=runner, clock=clock)
    assert path.is_symlink(), "the parked symlink must survive"
    assert target.read_text(encoding="utf-8") == "parked", (
        "the symlink target must survive"
    )


def test_a_second_daemon_refuses_a_running_endpoint(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start against a live endpoint is refused instead of stealing it."""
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
        assert str(refusals[0]) == "another daemon is already running"
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the running daemon must keep serving"


def test_a_live_daemon_is_refused_even_when_its_endpoint_port_is_unreachable(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live owner lock refuses a second daemon without probing its endpoint port."""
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
        with socket(AF_INET, SOCK_STREAM) as closed:
            closed.bind(("127.0.0.1", 0))
            closed_port = closed.getsockname()[1]
        unreachable = secretsd.Endpoint(port=closed_port, token="unreachable-token")
        daemon.path.write_text(unreachable.model_dump_json(), encoding="utf-8")
        second = Thread(target=start_again, args=(daemon.path,), daemon=True)
        second.start()
        second.join(timeout=5)
        assert not second.is_alive(), "the second daemon must stop instead of serving"
        assert len(refusals) == 1, "the second daemon must raise exactly once"
        assert str(refusals[0]) == "another daemon is already running"
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the original daemon must keep serving"


def test_two_simultaneous_daemons_leave_one_live_endpoint(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A startup race leaves one live endpoint and a loser that refuses intact."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    path = Path(tmp_path) / "daemon.json"
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE})
    barrier = Barrier(2)
    outcomes: list[str] = []
    real_claim = secretsd._claim_server

    def synchronized_claim(
        endpoint_file: Path, handler: type[BaseRequestHandler]
    ) -> tuple[secretsd._TcpServer, secretsd.Endpoint, int]:
        """Hold both startups at claim time before calling the real claim."""
        barrier.wait(timeout=5.0)
        return real_claim(endpoint_file, handler)

    def start() -> None:
        """Run one daemon to completion, recording whether it served or refused."""
        try:
            secretsd.serve(
                path=path,
                file=file,
                runner=runner,
                clock=clock,
                idle=1.0,
                hard=60.0,
            )
        except OSError as exc:
            outcomes.append(str(exc))
        else:
            outcomes.append("served")

    monkeypatch.setattr(secretsd, "_EXPIRY_INTERVAL", 0.01)
    monkeypatch.setattr(secretsd, "_claim_server", synchronized_claim)
    threads = [Thread(target=start, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    try:
        deadline = monotonic() + 5.0
        while monotonic() < deadline and not outcomes:
            sleep(0.005)
        assert outcomes == ["another daemon is already running"], (
            "the losing daemon must refuse while the winner keeps serving"
        )
        assert path.is_file(), "the loser must not remove the winner's endpoint"
        endpoint = secretsd.Endpoint.model_validate_json(
            path.read_text(encoding="utf-8")
        )
        status = _exchange(
            endpoint.port, _envelope(endpoint.token, secretsd.Request(op="status"))
        )
        assert status.ok is True, "the published endpoint must belong to the winner"
        assert status.data == "unlocked", "the winner must serve its own token"
    finally:
        clock.now = 2.0
        for thread in threads:
            thread.join(timeout=5.0)
    assert not any(thread.is_alive() for thread in threads), (
        "the winner must stop once its window closes"
    )
    assert sorted(outcomes) == [
        "another daemon is already running",
        "served",
    ], "exactly one daemon must serve and one must refuse"
    assert not path.exists(), "clean shutdown must remove the endpoint"
    assert capsys.readouterr().err == "", "the startup race must not print a traceback"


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
        with socket(AF_INET, SOCK_STREAM) as probe:
            probe.connect(("127.0.0.1", daemon.endpoint.port))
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
        response = daemon.exchange(payload)
        assert response.ok is False, "a bad request must not succeed"
        assert response.error == "bad request", "a bad request must say bad request"
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must keep serving after a bad request"
    captured = capsys.readouterr()
    assert captured.err == "", "a bad request must not print a traceback"


@pytest.mark.parametrize(
    ("payload", "marker"),
    [
        (b'{"request":{"op":"status"}}\n', ""),
        (b'{"token":123,"request":{"op":"status"}}\n', ""),
        (b'{"token":"hidden-marker"}\n', "hidden-marker"),
        (
            b'{"token":"hidden-marker","request":{"op":"not-an-op"}}\n',
            "hidden-marker",
        ),
    ],
    ids=["missing-token", "invalid-token", "missing-request", "invalid-request"],
)
def test_a_malformed_envelope_gets_a_bad_request(
    payload: bytes,
    marker: str,
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An envelope missing fields or carrying a bad request is refused generically."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.exchange(payload)
        assert response.ok is False, "a malformed envelope must not succeed"
        assert response.error == "bad request", "a malformed envelope is a bad request"
        if marker:
            assert marker not in response.model_dump_json(), (
                "a token must never be echoed"
            )
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, (
            "the daemon must keep serving after a malformed envelope"
        )
    captured = capsys.readouterr()
    assert captured.err == "", "a malformed envelope must not print a traceback"


def test_a_wrong_token_is_unauthorized_without_leaking_a_token(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A wrong token is refused as unauthorized and neither token is echoed."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    wrong = "wrong-token-marker"

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.exchange(_envelope(wrong, secretsd.Request(op="status")))
        assert response.ok is False, "a wrong token must not succeed"
        assert response.error == "unauthorized", "a wrong token must be unauthorized"
        rendered = response.model_dump_json()
        assert wrong not in rendered, "the presented token must not be echoed"
        assert daemon.endpoint.token not in rendered, (
            "the daemon token must not be leaked"
        )
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must keep serving after a wrong token"
    captured = capsys.readouterr()
    assert captured.err == "", "a wrong token must not print a traceback"


def test_wrong_token_with_non_ascii_is_unauthorized(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-ASCII wrong token is refused as unauthorized rather than raising."""
    file = Path(tmp_path) / "mappings.yml"
    file.write_text("placeholder")
    utime(file, ns=(BASE_MTIME, BASE_MTIME))
    clock = Clock(0.0)
    runner = RecordingRunner({FIRST_KEY: FIRST_VALUE, SECOND_KEY: SECOND_VALUE})
    wrong = "wrong-token-\u00e9"

    with running_daemon(monkeypatch, file, runner, clock) as daemon:
        response = daemon.exchange(_envelope(wrong, secretsd.Request(op="status")))
        assert response.ok is False, "a non-ASCII wrong token must not succeed"
        assert response.error == "unauthorized", (
            "a non-ASCII wrong token must be unauthorized"
        )
        assert wrong not in response.model_dump_json(), (
            "the presented token must not be echoed"
        )
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, (
            "the daemon must keep serving after a non-ASCII wrong token"
        )
    captured = capsys.readouterr()
    assert captured.err == "", "a non-ASCII wrong token must not print a traceback"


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
        client = socket(AF_INET, SOCK_STREAM)
        try:
            client.connect(("127.0.0.1", daemon.endpoint.port))
            payload = _envelope(daemon.endpoint.token, secretsd.Request(op="status"))
            client.sendall(payload)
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
        with socket(AF_INET, SOCK_STREAM) as silent:
            silent.connect(("127.0.0.1", daemon.endpoint.port))
            silent.settimeout(2.0)
            assert silent.recv(1) == b"", (
                "a silent client must be closed on its deadline"
            )
        status = daemon.request(secretsd.Request(op="status"))
        assert status.ok is True, "the daemon must serve once the silent client is gone"
    captured = capsys.readouterr()
    assert captured.err == "", "a silent client must not print a traceback"
