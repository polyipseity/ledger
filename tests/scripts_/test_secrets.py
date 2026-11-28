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

"""Exact line printed when the daemon refuses every operation."""
LOCKED_LINE = (
    "Mapping is locked. Pause and wait for the owner to restart scripts.secrets daemon."
)

"""Placeholder age recipient written to the test's SOPS config."""
AGE_RECIPIENT = "age1example0000000000000000000000000000000000000000"

"""Placeholder PGP fingerprint written to the test's SOPS config."""
PGP_FINGERPRINT = "F000000000000000000000000000000000000000000000000000000000000000"

"""Nested migration source with one container and two UUID pairs."""
NESTED_SOURCE = """\
code words:
  11111111-1111-1111-1111-111111111111: ENC[alpha]
  22222222-2222-2222-2222-222222222222: ENC[bravo]
"""

"""Config shape that Task 5 will write, with two recipients in one group."""
SOPS_CONFIG = f"""\
keys:
  age_primary: &age_primary
    - {AGE_RECIPIENT}
  pgp_primary: &pgp_primary
    - {PGP_FINGERPRINT}
creation_rules:
  - path_regex: secrets[/\\\\].*\\.yml$
    key_groups:
      - age: *age_primary
        pgp: *pgp_primary
"""

"""Typeshed omits the POSIX-only constant on Windows; these tests run on POSIX."""
AF_UNIX = cast(int, vars(socket_module)["AF_UNIX"])


def _wire(op: str, key: str | None, value: str | None) -> bytes:
    """Build an expected request line from the protocol's three fields."""
    line = dumps({"op": op, "key": key, "value": value}, separators=(",", ":"))
    return (line + "\n").encode("utf-8")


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
def fake_daemon(
    monkeypatch: pytest.MonkeyPatch,
    response: secretsd.Response,
    count: int = 1,
) -> Iterator[FakeDaemon]:
    """Point the CLI at a real short-path socket with canned responses."""
    with TemporaryDirectory(prefix="secrets-cli-", dir=gettempdir()) as temp:
        path = Path(temp) / "s.sock"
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


def test_reverse_near_prints_key_score_and_length(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Near reverse sends the near op and prints rows without values."""
    response = secretsd.Response(ok=True, data=[(FIRST_KEY, 100, len(FIRST_VALUE))])
    with fake_daemon(monkeypatch, response) as daemon:
        assert secrets.reverse_main(FIRST_VALUE, near=True) == 0
        printed = capsys.readouterr().out
    assert daemon.received == [_wire("reverse_near", None, FIRST_VALUE)]
    assert printed == f"{FIRST_KEY} 100 {len(FIRST_VALUE)}\n"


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
            assert captured.out == f"{LOCKED_LINE}\n"
            assert captured.err == ""


def test_absent_daemon_exits_three(
    tmp_path: PathLike[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A socket that cannot be reached is an IO failure with code 3."""
    monkeypatch.setattr(secretsd, "socket_path", lambda: Path(tmp_path) / "absent")
    assert secrets.get_main(FIRST_KEY) == 3
    assert capsys.readouterr().out == ""


def test_migrate_main_flattens_source_and_encrypts_with_config_recipients(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Migration flattens, encrypts with configured recipients, and counts keys."""
    root = Path(tmp_path)
    (root / "secrets").mkdir()
    source = root / "private.yml"
    source.write_text(NESTED_SOURCE, encoding="utf-8")
    config = root / ".sops.yaml"
    config.write_text(SOPS_CONFIG, encoding="utf-8")
    target = root / "secrets" / "mappings.yml"
    runner = RecordingRunner()

    assert secrets.migrate_main(source, root=root, runner=runner) == 0
    assert capsys.readouterr().out == "2\n"
    assert target.read_text(encoding="utf-8") == "encrypted marker\n"
    assert runner.calls[0][1] is None
    args = runner.calls[0][0]
    assert args[:-1] == [
        "sops",
        "encrypt",
        "--config",
        fspath(config),
        "--age",
        AGE_RECIPIENT,
        "--pgp",
        PGP_FINGERPRINT,
        "--input-type",
        "yaml",
        "--output-type",
        "yaml",
        "--output",
        fspath(target),
    ]
    assert runner.temp_text == (f"{FIRST_KEY}: ENC[alpha]\n{SECOND_KEY}: ENC[bravo]\n")
    assert Path(args[-1]) != target


def test_migrate_main_refuses_to_overwrite(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing encrypted mapping is never replaced by migration."""
    root = Path(tmp_path)
    (root / "secrets").mkdir()
    source = root / "private.yml"
    source.write_text(NESTED_SOURCE, encoding="utf-8")
    (root / ".sops.yaml").write_text(SOPS_CONFIG, encoding="utf-8")
    target = root / "secrets" / "mappings.yml"
    target.write_text("unchanged\n", encoding="utf-8")
    runner = RecordingRunner()

    assert secrets.migrate_main(source, root=root, runner=runner) == 3
    assert runner.calls == []
    assert target.read_text(encoding="utf-8") == "unchanged\n"
    assert capsys.readouterr().out == ""


def test_migrate_main_missing_source_exits_three(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing migration source is a file failure with code 3."""
    root = Path(tmp_path)
    runner = RecordingRunner()
    assert secrets.migrate_main(root / "absent.yml", root=root, runner=runner) == 3
    assert runner.calls == []
    assert capsys.readouterr().out == ""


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
