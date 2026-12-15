"""Tests for the agent-facing secrets command in :mod:`scripts.secrets`.

Fixtures use UUID-shaped keys, ``ENC[...]`` placeholders, and synthetic
values. Nothing here decrypts real data, encrypts real data, or inspects
``secrets/mappings.yml``.
"""

import socket as socket_module
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from io import StringIO
from json import dumps
from os import PathLike, fspath
from pathlib import Path
from socket import SOCK_STREAM, socket
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory, gettempdir
from threading import Thread
from typing import cast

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

"""Exact pause line printed for unavailable values."""
PAUSE_LINE = (
    "Values are unavailable. Pause and wait for the owner to start "
    "or restart scripts.secrets daemon."
)

"""Typeshed omits the POSIX-only constant on Windows; these tests run on POSIX."""
AF_UNIX = cast(int, vars(socket_module)["AF_UNIX"])


def _wire(op: str, key: str | None, value: str | None) -> bytes:
    """Build an expected request line from the protocol's three fields."""
    line = dumps({"op": op, "key": key, "value": value}, separators=(",", ":"))
    return (line + "\n").encode("utf-8")


def _assert_unreachable(out: str, path: Path) -> None:
    """Assert the pause line and one line naming ``path`` with the OS error."""
    lines = out.splitlines()
    assert len(lines) == 2, "an unreachable daemon prints the pause line and one more"
    assert lines[0] == secrets.PAUSE_LINE, (
        "the pause line must stay first and unchanged"
    )
    assert lines[1].startswith(f"daemon at {path} failed: "), (
        "the second line must name the socket path the client tried"
    )
    assert "No such file or directory" in lines[1], (
        "the second line must carry the OS error"
    )


class FakeDaemon:
    """Answer one canned response for each connection and record requests."""

    path: Path
    received: list[bytes]
    sock: socket
    thread: Thread
    count: int
    response: secretsd.Response

    def __init__(self, path: Path, response: secretsd.Response, count: int = 1) -> None:
        """Bind a short unix socket and start the serving thread."""
        self.path = path
        self.response = response
        self.count = count
        self.received = []
        self.sock = socket(AF_UNIX, SOCK_STREAM)
        self.sock.bind(fspath(path))
        self.sock.listen(count)
        self.thread = Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        """Read one JSON line per connection and write one JSON line back."""
        for _ in range(self.count):
            connection, _ = self.sock.accept()
            with connection:
                stream = connection.makefile("rb")
                self.received.append(stream.readline())
                stream.close()
                connection.sendall(
                    (self.response.model_dump_json() + "\n").encode("utf-8")
                )

    def close(self) -> None:
        """Close the listener and join the serving thread."""
        self.sock.close()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise AssertionError("fake daemon did not stop")


@contextmanager
def short_socket_path(name: str = "s.sock") -> Iterator[Path]:
    """Yield a unix socket path inside a short temporary directory.

    macOS caps AF_UNIX paths below the length of pytest's per-test ``tmp_path``,
    so socket tests keep their paths under the temporary directory root.
    """
    with TemporaryDirectory(prefix="secrets-cli-", dir=gettempdir()) as temp:
        yield Path(temp) / name


@contextmanager
def fake_daemon(
    monkeypatch: pytest.MonkeyPatch,
    response: secretsd.Response,
    count: int = 1,
) -> Iterator[FakeDaemon]:
    """Point the CLI at a real short-path socket with canned responses."""
    with short_socket_path() as path:
        monkeypatch.setattr(secretsd, "socket_path", lambda: path)
        daemon = FakeDaemon(path, response, count)
        try:
            yield daemon
        finally:
            daemon.close()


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


def test_locked_response_exits_four_with_exact_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every value-dependent command refuses a locked daemon with one line."""
    calls: tuple[Callable[[], int], ...] = (
        lambda: secrets.get_main(FIRST_KEY),
        lambda: secrets.reverse_main(FIRST_VALUE),
        lambda: secrets.reverse_main(FIRST_VALUE, near=True),
        lambda: secrets.set_main(FIRST_KEY, stdin=StringIO("new-value\n")),
        lambda: secrets.unset_main(FIRST_KEY),
        secrets.status_main,
    )
    for call in calls:
        with fake_daemon(monkeypatch, secretsd.Response(ok=False, error="locked")):
            assert call() == 4
            captured = capsys.readouterr()
            assert captured.out == f"{secrets.PAUSE_LINE}\n"
            assert captured.err == ""


def test_absent_daemon_exits_three_with_pause_line_and_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A socket that cannot be reached prints the pause line and the path it tried."""
    with short_socket_path("absent") as absent:
        monkeypatch.setattr(secretsd, "socket_path", lambda: absent)
        assert secrets.get_main(FIRST_KEY) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent)
    assert captured.err == ""


def test_status_reports_an_unreachable_daemon_with_its_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Status names the socket it could not reach and keeps exit code 3."""
    with short_socket_path("absent") as absent:
        assert secrets.status_main(path=absent) == 3
        captured = capsys.readouterr()
    _assert_unreachable(captured.out, absent)
    assert captured.err == ""


def test_daemon_main_calls_serve_with_cli_dependencies(
    tmp_path: PathLike[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The daemon subcommand forwards the socket, file, runner, and clock."""
    calls: list[dict[str, object]] = []

    def serve(**kwargs: object) -> None:
        """Record the arguments passed to the daemon."""
        calls.append(kwargs)

    monkeypatch.setattr(secrets.secretsd, "serve", serve)

    def clock() -> float:
        """Return a fixed time for the forwarded daemon."""
        return 0.0

    runner = RecordingRunner()
    path = Path(tmp_path) / "s.sock"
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
        secrets.daemon_main(file=bad, path=Path(tmp_path) / "s.sock", runner=broken)
        == 3
    )
    captured = capsys.readouterr()
    assert captured.out == f"{secrets.PAUSE_LINE}\n"
    assert captured.err.startswith("error: ")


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
    assert secrets.daemon_main(file=FIXTURE, path=Path(tmp_path) / "s.sock") == 3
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
