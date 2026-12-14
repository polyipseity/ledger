"""Contracts on the size of the instruction tree that loads as agent context.

`AGENTS.md` and every file under `.agents/instructions/` load almost always, so
their combined size is a budget rather than a preference. 1 kB means 1000
bytes, and the ceiling is measured in bytes because that is what a reader pays.
Skill files and data files load on demand and stay outside this contract.
"""

from os import PathLike
from pathlib import Path

from pytest import MonkeyPatch

from tests.docs.test_doc_contracts import _path_documents

"""Public symbols exported by this module (none)."""
__all__ = ()

"""The repository root, resolved from this test file's own location."""
REPO_ROOT = Path(__file__).parents[2]

"""The combined byte ceiling for `AGENTS.md` and the instruction files."""
INSTRUCTION_BUDGET_BYTES = 100_000

"""The repository's git ignore file, which is what keeps a workspace note uncommitted."""
GIT_IGNORE = REPO_ROOT / ".gitignore"

"""The formatter's ignore file, which keeps the formatters out of a workspace note."""
PRETTIER_IGNORE = REPO_ROOT / ".prettierignore"

"""The line both ignore files carry so the workspace is ignored as a directory."""
WORKSPACE_IGNORE_LINE = "/.agents/workspace/"


def instruction_files(root: PathLike[str]) -> list[Path]:
    """Return the always-loaded instruction files under `root`, in stable order."""
    base = Path(root)
    instructions = base / ".agents" / "instructions"
    return [base / "AGENTS.md", *sorted(instructions.rglob("*.md"))]


def instruction_bytes(root: PathLike[str]) -> int:
    """Return the combined size of the always-loaded instruction files, in bytes."""
    return sum(path.stat().st_size for path in instruction_files(root))


def test_instruction_bytes_counts_agents_md_and_instructions(
    tmp_path: PathLike[str],
) -> None:
    """The measurement covers `AGENTS.md` and each instruction file, and no skill."""
    root = Path(tmp_path)
    (root / ".agents" / "instructions").mkdir(parents=True)
    (root / ".agents" / "skills" / "one").mkdir(parents=True)
    (root / "AGENTS.md").write_bytes(b"a" * 10)
    (root / ".agents" / "instructions" / "one.instructions.md").write_bytes(b"b" * 20)
    (root / ".agents" / "skills" / "one" / "SKILL.md").write_bytes(b"c" * 30)
    assert instruction_bytes(root) == 30


def test_instruction_bytes_counts_a_nested_instruction_file(
    tmp_path: PathLike[str],
) -> None:
    """A nested instruction file is measured, not only the ones at the top level."""
    root = Path(tmp_path)
    (root / ".agents" / "instructions" / "sub").mkdir(parents=True)
    (root / "AGENTS.md").write_bytes(b"a" * 10)
    (root / ".agents" / "instructions" / "sub" / "nested.instructions.md").write_bytes(
        b"b" * 20
    )
    assert instruction_bytes(root) == 30


def test_instruction_bytes_exceeds_the_ceiling_on_an_oversized_tree(
    tmp_path: PathLike[str],
) -> None:
    """The measurement is exact at the ceiling, and one byte over is one byte over."""
    root = Path(tmp_path)
    (root / "AGENTS.md").write_bytes(b"a" * INSTRUCTION_BUDGET_BYTES)
    assert instruction_bytes(root) == INSTRUCTION_BUDGET_BYTES
    (root / ".agents" / "instructions").mkdir(parents=True)
    over = root / ".agents" / "instructions" / "over.instructions.md"
    over.write_bytes(b"a")
    assert instruction_bytes(root) == INSTRUCTION_BUDGET_BYTES + 1


def test_the_budget_is_the_one_hundred_kilobytes_the_docstring_states() -> None:
    """The ceiling itself is pinned, so raising the constant cannot widen the budget.

    Every other test here measures the tree against `INSTRUCTION_BUDGET_BYTES`,
    which leaves the constant free to move: a ceiling of a million bytes would
    keep the whole file green. The module docstring and the budget test name
    both state 100 kB, so this pins the number they mean.
    """
    assert INSTRUCTION_BUDGET_BYTES == 100_000


def test_the_instruction_tree_stays_inside_the_budget() -> None:
    """The tracked instruction tree holds at or below 100 kB combined."""
    total = instruction_bytes(REPO_ROOT)
    assert total <= INSTRUCTION_BUDGET_BYTES, (
        f"{total} bytes exceeds the {INSTRUCTION_BUDGET_BYTES} byte instruction budget"
    )


def test_no_document_links_the_private_workspace() -> None:
    """A scanned document never points into the gitignored workspace.

    The scan covers the document set `_path_documents()` returns — `AGENTS.md`,
    `README.md`, and every markdown file under `.agents/` outside the workspace
    itself — and it exempts the workspace policy, which has to name the folder
    it governs. The workspace policy binds every tracked file, while this guard
    covers documents only.
    """
    sources = _path_documents()
    policy = REPO_ROOT / ".agents" / "instructions" / "workspace.instructions.md"
    offenders = [
        document
        for document in sources
        if ".agents/workspace/" in document.read_text(encoding="UTF-8")
        and document != policy
    ]
    assert not offenders, f"these files point into the workspace: {offenders}"


def test_the_document_scan_skips_the_private_workspace(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """A workspace note full of unresolvable paths never fails a contract.

    The tree is a temporary one, because the real workspace is empty and
    gitignored: a scan of it holds no workspace document whether the filter
    runs or not. The last assertion names the note the unfiltered scan would
    return, so removing the filter fails this test.
    """
    root = Path(tmp_path)
    agents = root / ".agents"
    instruction = agents / "instructions" / "one.instructions.md"
    note = agents / "workspace" / "documents" / "note.md"
    instruction.parent.mkdir(parents=True)
    note.parent.mkdir(parents=True)
    (root / "AGENTS.md").write_text("# Agents\n", encoding="UTF-8")
    instruction.write_text("# One\n", encoding="UTF-8")
    note.write_text("`nowhere/missing.md`\n", encoding="UTF-8")
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", root)
    monkeypatch.setattr("tests.docs.test_doc_contracts.AGENTS_DIR", agents)
    monkeypatch.setattr(
        "tests.docs.test_doc_contracts.WORKSPACE_DIR", agents / "workspace"
    )
    scanned = _path_documents()
    assert root / "AGENTS.md" in scanned
    assert instruction in scanned
    assert note not in scanned
    assert note in sorted(agents.rglob("*.md"))


def test_both_ignore_files_exclude_the_private_workspace() -> None:
    """`.gitignore` and `.prettierignore` each ignore the workspace as a directory.

    The privacy design rests on two mechanisms rather than one: git must not
    commit a workspace note, and a formatter must not read one. Both files
    state the same anchored directory line, so losing it from either one opens
    the workspace to that tool.
    """
    for path in (GIT_IGNORE, PRETTIER_IGNORE):
        assert WORKSPACE_IGNORE_LINE in path.read_text(encoding="UTF-8").splitlines(), (
            f"{path.name} does not carry {WORKSPACE_IGNORE_LINE}"
        )
