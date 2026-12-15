"""Contracts on the size of the instruction tree that loads as agent context.

`AGENTS.md` and every file under `.agents/instructions/` load almost always, so
their combined size is a budget rather than a preference. 1 kB means 1000
bytes, and the ceiling is measured in bytes because that is what a reader pays.
Skill files and data files load on demand and stay outside this contract.
"""

from collections.abc import Sequence
from os import PathLike, fspath, readlink
from pathlib import Path
from subprocess import run

from pytest import MonkeyPatch, raises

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

"""The path that points into the private workspace."""
WORKSPACE_REFERENCE = ".agents/workspace"

"""Tracked files that must name the workspace to govern, exclude, or guard it."""
_WORKSPACE_NAMING_FILES = frozenset(
    {
        ".agents/instructions/workspace.instructions.md",
        ".gitignore",
        ".prettierignore",
        "pyproject.toml",
        "tests/docs/test_doc_contracts.py",
        "tests/docs/test_instruction_budget.py",
    }
)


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


def _tracked_files(root: PathLike[str]) -> list[str]:
    """Return the repository-relative path of every file git tracks under ``root``."""
    result = run(
        ["git", "ls-files", "-z"],
        cwd=fspath(root),
        check=True,
        capture_output=True,
    )
    return [name.decode("UTF-8") for name in result.stdout.split(b"\0") if name]


def _workspace_violations(root: PathLike[str], tracked: Sequence[str]) -> list[str]:
    """Return every tracked file line that points into the private workspace.

    Each tracked file is decoded as UTF-8; a tracked symlink is checked
    through its link target, and a path that is not a file, or whose bytes are
    not UTF-8, is skipped rather than guessed at by suffix. Files that must
    name the workspace to govern, exclude, or guard it are exempt; every other
    tracked file must leave it unnamed.
    """
    base = Path(root)
    violations: list[str] = []
    for relative in tracked:
        if relative in _WORKSPACE_NAMING_FILES:
            continue
        path = base / relative
        if path.is_symlink():
            target = readlink(path)
            if WORKSPACE_REFERENCE in target:
                violations.append(f"{relative}:1: links to `{target}`")
        if not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("UTF-8")
        except UnicodeDecodeError:
            continue
        violations.extend(
            f"{relative}:{number}: names `{WORKSPACE_REFERENCE}`"
            for number, line in enumerate(text.splitlines(), 1)
            if WORKSPACE_REFERENCE in line
        )
    return violations


def test_no_tracked_file_points_into_the_private_workspace() -> None:
    """No tracked file points into the gitignored workspace.

    The scan covers every tracked file `git ls-files -z` lists and can read,
    decoded as UTF-8, and reports each offending file and line. The list must
    be non-empty, so a root nested under a worktree that does not track it
    cannot pass silently. The workspace policy, the two ignore files,
    `pyproject.toml`, and the two contract modules name the folder to govern,
    exclude, or guard it, so they are exempt.
    """
    tracked = _tracked_files(REPO_ROOT)
    assert tracked, f"{REPO_ROOT}: git tracks no files here"
    offenders = _workspace_violations(REPO_ROOT, tracked)
    assert not offenders, (
        f"these tracked file lines point into the workspace: {offenders}"
    )


def test_a_tracked_python_file_pointing_into_the_workspace_is_reported(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """A non-Markdown tracked file is scanned too, and its line is reported."""
    root = Path(tmp_path)
    fixture = root / "probe.py"
    monkeypatch.setattr("tests.docs.test_instruction_budget.REPO_ROOT", root)
    monkeypatch.setattr(
        "tests.docs.test_instruction_budget._tracked_files",
        lambda _root: ["probe.py"],
    )
    fixture.write_text('POINTER = ".agents/workspace/note.md"\n', encoding="UTF-8")
    with raises(AssertionError, match=r"probe\.py:1"):
        test_no_tracked_file_points_into_the_private_workspace()
    fixture.write_text("POINTER = None\n", encoding="UTF-8")
    test_no_tracked_file_points_into_the_private_workspace()


def test_a_tracked_file_naming_the_workspace_without_a_slash_is_reported(
    tmp_path: PathLike[str],
) -> None:
    """The bare directory path is reported, not only the form with a trailing slash."""
    root = Path(tmp_path)
    (root / "ruff.toml").write_text(
        'extend-exclude = [".agents/workspace"]\n', encoding="UTF-8"
    )
    assert _workspace_violations(root, ["ruff.toml"]) == [
        "ruff.toml:1: names `.agents/workspace`"
    ]


def test_pyproject_is_exempt_when_it_names_the_workspace_exclude(
    tmp_path: PathLike[str],
) -> None:
    """`pyproject.toml` names the workspace to exclude it, so it is exempt."""
    root = Path(tmp_path)
    (root / "pyproject.toml").write_text(
        'extend-exclude = [".agents/workspace"]\n', encoding="UTF-8"
    )
    assert _workspace_violations(root, ["pyproject.toml"]) == []


def test_a_tracked_symlink_pointing_into_the_workspace_is_reported(
    tmp_path: PathLike[str],
) -> None:
    """A symlink to the workspace is reported even when its file is absent."""
    root = Path(tmp_path)
    link = root / "probe-link"
    link.symlink_to(".agents/workspace/note.md")
    assert _workspace_violations(root, ["probe-link"]) == [
        "probe-link:1: links to `.agents/workspace/note.md`"
    ]


def test_the_workspace_scan_skips_undecodable_bytes(
    tmp_path: PathLike[str],
) -> None:
    """A tracked file whose bytes are not UTF-8 is skipped, not guessed at."""
    root = Path(tmp_path)
    fixture = root / "probe.py"
    fixture.write_bytes(b"\xff\xfe\n.agents/workspace/note.md\n")
    assert _workspace_violations(root, ["probe.py"]) == []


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
