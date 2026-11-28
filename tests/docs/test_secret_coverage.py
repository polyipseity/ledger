"""Coverage contract for UUID placeholders used by journals and the secret mapping.

Only key text is read. Values stay encrypted and no plaintext command runs.
"""

from __future__ import annotations

import re
from os import PathLike
from pathlib import Path

"""Public symbols exported by this module (none)."""
__all__ = ()

"""Repository root resolved from this test module."""
REPO_ROOT = Path(__file__).resolve().parents[2]

"""Pattern that matches a canonical UUID anywhere in journal text."""
UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

"""Pattern that matches a top-level UUID key and its encrypted value line."""
KEY_PATTERN = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}):.*"
)

"""The encrypted mapping file, read for keys only."""
MAPPING_FILE = REPO_ROOT / "secrets" / "mappings.yml"


def _mapped_uuids(path: Path) -> set[str]:
    """Return only the UUID keys written at the top level of ``path``."""
    keys: set[str] = set()
    for line in path.read_text().splitlines():
        match = KEY_PATTERN.fullmatch(line)
        if match is not None:
            keys.add(match.group(1))
    return keys


def _journal_uuids() -> set[str]:
    """Return every UUID-shaped token written in journals or preludes."""
    used: set[str] = set()
    for folder in ("ledger", "preludes"):
        for journal in (REPO_ROOT / folder).rglob("*.journal"):
            used.update(UUID_PATTERN.findall(journal.read_text()))
    return used


def test_missing_mapping_key_is_reported(tmp_path: PathLike[str]) -> None:
    """A missing key must show up as a set difference."""
    mapping = Path(tmp_path) / "mappings.yml"
    mapping.write_text("11111111-1111-4111-8111-111111111111: ENC[...]\n")
    used = {"22222222-2222-4222-8222-222222222222"}
    assert used - _mapped_uuids(mapping) == used


def test_every_journal_uuid_is_mapped() -> None:
    """Every UUID-shaped journal token must have a key in the mapping."""
    used = _journal_uuids()
    mapped = _mapped_uuids(MAPPING_FILE)
    assert used, "no journal UUIDs found"
    assert mapped, "no mapping keys found"
    assert not used - mapped, f"unmapped UUIDs: {sorted(used - mapped)}"


def test_every_mapping_key_is_used() -> None:
    """Every mapping key must resolve a UUID the journals actually use."""
    assert not _mapped_uuids(MAPPING_FILE) - _journal_uuids()


def test_mapping_ends_with_a_newline() -> None:
    """The encrypted mapping must end with a newline byte."""
    assert MAPPING_FILE.read_bytes().endswith(b"\n")
