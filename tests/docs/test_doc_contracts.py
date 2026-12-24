"""Documentation-contract tests for this repository's agent customization tree.

The restructure produced twenty skills, eleven instruction files, three agent
definitions, and two mirrored prompts. The properties that
keep that tree coherent — every documented command exists, each skill stays
inside its budget, every asset is routed from its ``SKILL.md``, the prompt
mirror is the prompt directory itself — hold only because every author was
careful. Each test below turns one property into a contract. Most report
every violation at once and name the file and the rule that broke; the
statement-window guard stops at its first failure instead.

Nearly every contract reads a structure and never searches prose. Four read
prose instead, because a structure cannot show that a name is gone or that a
passage still says what it no longer says: the retirement guard, the gate-name
guard, the agent-layer inventory guard, and the statement-window guard.
``package.json`` goes through `json`, frontmatter and the payee data files
through `pydantic_yaml`, the scoped YAML mapping order through a parse of the
secrets, skill, and fixture YAML trees, the budget table through the fenced
block that carries it, headings and table rows through the lines that state
them, prelude payees through the directive each line spells, and the assets a
``SKILL.md`` routes and the paths a document names through the link targets
and inline-code spans it quotes. A formatting change moves none of those, so
a green run states that the structure holds rather than that some phrase
survived a search.
"""

import json
import os
import re
from contextlib import redirect_stderr
from io import StringIO
from os import PathLike
from pathlib import Path

from pydantic import BaseModel, RootModel, ValidationError
from pydantic_yaml import parse_yaml_raw_as
from pytest import MonkeyPatch
from ruamel.yaml.error import YAMLError

from scripts import clopen
from scripts.format import _sort_props

"""Public symbols exported by this module (none)."""
__all__ = ()

"""The repository root, resolved from this test file's own location."""
REPO_ROOT = Path(__file__).parents[2]

"""The agent-customization tree every contract below governs."""
AGENTS_DIR = REPO_ROOT / ".agents"

"""The gitignored private workspace, which no documentation contract reads."""
WORKSPACE_DIR = AGENTS_DIR / "workspace"

"""The prompt sources, which the OpenCode command mirror must copy byte for byte."""
PROMPTS_DIR = AGENTS_DIR / "prompts"

"""The skill directories, each a folder carrying its own `SKILL.md`."""
SKILLS_DIR = AGENTS_DIR / "skills"

"""The OpenCode command mirror, a tracked symlink to the prompt sources."""
MIRROR_DIR = REPO_ROOT / ".opencode" / "commands"

"""The instruction file that owns the skill layout, budgets, and data conventions."""
SKILL_AUTHORING = AGENTS_DIR / "instructions" / "skill-authoring.instructions.md"

"""The header of the budget table, as its cells read once split into words."""
BUDGET_HEADER = ("skill", "SKILL.md", "<=", "lines")

"""The header of `AGENTS.md`'s command table, in the order it declares."""
COMMAND_TABLE_HEADER = ("command", "use when")

"""The prefix every owner-run maintenance command begins with."""
MAINTENANCE_PREFIX = "uv run --locked -m scripts.clopen"

"""The command spellings this repository retired; no table cell may name one."""
RETIRED_COMMANDS = ("clopen", "verify:migration", "clopen_verify")

"""The retired names that would be a `package.json` script rather than a module."""
RETIRED_SCRIPTS = ("clopen", "verify:migration")

"""The gate spellings no document may keep; the closing section is `validation`."""
_RETIRED_GATE = re.compile(r"verification\s+(?:pass|gate|and report)", re.IGNORECASE)

"""The frontmatter keys that make a file an agent definition."""
_AGENT_KEYS = ("model", "tools")

"""The sections an `ingest-*` aspect runs, in the order `skill-authoring` states."""
_ASPECT_SECTIONS = (
    "When to use",
    "Rules",
    "Procedure",
    "Worked example",
    "Stop and ask",
)

"""The sections `add-payee` runs: the same five, with the questions before the example."""
_PAYEE_SECTIONS = (
    "When to use",
    "Rules",
    "Procedure",
    "Stop and ask",
    "Worked example",
)

"""The fence that opens and closes a markdown code block."""
_FENCE = "```"

"""The tail of a markdown link, read as the target it points at."""
_LINK_TARGET = re.compile(r"\]\(([^)\s]+)\)")

"""A markdown inline-code span, read as the text it quotes."""
_CODE_SPAN = re.compile(r"`([^`\n]+)`")

"""The spelling of an `ingest-*` aspect token inside a quoted span."""
_INGEST_TOKEN = re.compile(r"ingest-[a-z][a-z0-9-]*")

"""The punctuation a table cell wraps a command spelling in."""
_CELL_PUNCTUATION = "`*_()[],.;:'\""

"""The link prefixes exempt from path resolution.

The runtime cache and the gitignored private workspace are absent from a fresh
checkout by design, so a document may name them without resolving.
"""
_PATH_EXEMPT_PREFIXES = (
    "#",
    "http://",
    "https://",
    "mailto:",
    "scripts/utils/__pycache__/",
    ".cache/",
    ".agents/workspace/",
)

"""Characters that make an inline-code span a placeholder rather than a path."""
_PLACEHOLDER = set("<>*?{}~$|\\")

"""A leading path segment shaped like a directory of this repository."""
_REPO_SEGMENT = re.compile(r"^\.?[a-z][a-z0-9_.-]*$")


class _Frontmatter(RootModel[dict[str, str]]):
    """A document's frontmatter block: a flat ``key: value`` mapping."""


class _IdentifierOrdering(BaseModel):
    """One payee's identifier orders and the regex hint each identifier has."""

    orders: list[list[str]]
    regex: dict[str, str]


class _IdentifierMappings(RootModel[dict[str, _IdentifierOrdering]]):
    """The id mappings data file: each payee and its identifier shapes."""


class _YamlMapping(RootModel[dict[str, "_YamlValue"]]):
    """A YAML mapping whose keys and nested mappings must stay sorted."""


class _YamlSequence(RootModel[list["_YamlValue"]]):
    """A YAML sequence whose nested mappings must stay sorted."""


type _YamlValue = str | int | float | bool | None | _YamlMapping | _YamlSequence


def _read(document: Path) -> str:
    """Return ``document``'s text."""
    return document.read_text(encoding="utf-8")


def _relative(path: Path) -> str:
    """Return ``path`` as the repository-relative string a message quotes."""
    return path.relative_to(REPO_ROOT).as_posix()


def _report(document: Path, detail: str) -> str:
    """Name one violation by the file it is in and the defect it is."""
    return f"{_relative(document)}: {detail}"


def _check(rule: str, violations: list[str]) -> None:
    """Assert a contract found nothing, naming its rule and every offender."""
    detail = "\n".join(f"- {violation}" for violation in violations)
    assert not violations, f"{rule}: {len(violations)} violation(s)\n{detail}"


def _fenced_blocks(text: str) -> list[tuple[str, str]]:
    """Return each fenced block as its opening line and the text it encloses."""
    blocks: list[tuple[str, str]] = []
    opener: str | None = None
    body: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith(_FENCE):
            if opener is None:
                opener = line.strip()
            else:
                blocks.append((opener, "\n".join(body)))
                opener, body = None, []
        elif opener is not None:
            body.append(line)
    if opener is not None:
        blocks.append((opener, "\n".join(body)))
    return blocks


def _unfenced(text: str) -> str:
    """Return ``text`` without the lines that any fenced block encloses."""
    kept: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.lstrip().startswith(_FENCE):
            inside = not inside
        elif not inside:
            kept.append(line)
    return "\n".join(kept)


def _table_rows(text: str, header: tuple[str, ...]) -> list[tuple[str, ...]]:
    """Return the data rows of the table whose header cells are ``header``.

    A row is read as the cells it states: the line is split on ``|``, each cell
    is stripped, and the separator row is dropped. ``header`` is matched
    case-insensitively, and the table ends at the first line that is no row.
    """
    rows: list[tuple[str, ...]] = []
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            inside = False
            continue
        cells = tuple(cell.strip() for cell in stripped.strip("|").split("|"))
        if not inside:
            inside = tuple(cell.lower() for cell in cells) == header
            continue
        if all(cell and set(cell) <= {"-", ":"} for cell in cells):
            continue
        rows.append(cells)
    return rows


def _frontmatter(document: Path) -> dict[str, str]:
    """Return ``document``'s frontmatter, parsed as a flat YAML mapping.

    The block is the text between the first two ``---`` lines, and a file that
    does not open with one has none. The block is a mapping of scalars, so a
    block that is anything else fails the contract's parse instead of being
    read as loose text; an unclosed block is no frontmatter at all.
    """
    lines = _read(document).splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    block: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            return parse_yaml_raw_as(_Frontmatter, "\n".join(block)).root
        block.append(line)
    return {}


def _skill_dirs() -> list[Path]:
    """Return every skill directory, sorted by name."""
    skills = SKILLS_DIR.iterdir()
    return sorted(entry for entry in skills if entry.is_dir())


def _sections(text: str) -> list[str]:
    """Return ``text``'s second-level headings, in file order, outside any fence."""
    return [
        line.removeprefix("## ").strip()
        for line in _unfenced(text).splitlines()
        if line.startswith("## ")
    ]


def _file_names(directory: Path) -> set[str]:
    """Return the names of the files one prompt directory holds."""
    return {path.name for path in directory.iterdir() if path.is_file()}


def _skill_budget() -> tuple[dict[str, int], list[str]]:
    """Return each skill's line budget and every row the table states badly.

    The table is the one fenced block under ``BUDGET_HEADER``, so each row is a
    skill name and a line count; a row of any other shape is reported here
    rather than skipped, and a table declared twice leaves no budget to check.
    """
    blocks = [body.splitlines() for _, body in _fenced_blocks(_read(SKILL_AUTHORING))]
    tables = [
        lines for lines in blocks if lines and lines[0].split() == list(BUDGET_HEADER)
    ]
    if len(tables) != 1:
        return {}, [f"the budget table is declared {len(tables)} times"]
    budget: dict[str, int] = {}
    malformed: list[str] = []
    for line in tables[0][1:]:
        parts = line.split()
        if not parts:
            continue
        if len(parts) == 2 and parts[1].isdigit():
            budget[parts[0]] = int(parts[1])
        else:
            malformed.append(f"`{line.strip()}` is not a skill name and a line count")
    return budget, malformed


def _named_files(text: str) -> set[str]:
    """Return the file names ``text`` names in a link target or an inline-code span.

    A link is read as the target it points at and a code span as the text it
    quotes, so a file counts as routed when the document links to it or quotes
    it, and prose that merely contains the name does not route it.
    """
    tokens = _LINK_TARGET.findall(text)
    tokens.extend(_CODE_SPAN.findall(text))
    return {Path(token).name for token in tokens}


def _path_documents() -> list[Path]:
    """Return the agent-facing documents whose paths must resolve."""
    return [
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "README.md",
        *sorted(
            document
            for document in AGENTS_DIR.rglob("*.md")
            if WORKSPACE_DIR not in document.parents
        ),
    ]


def _span_names_a_path(span: str) -> bool:
    """Report whether an inline-code span reads as a repository path.

    A span is a path when it carries two segments, no whitespace or placeholder
    character, and a leading segment spelled like a directory of this
    repository, or a parent-directory segment. An account name, a commodity
    pair, a command, a bare directory name, and a ``YYYY`` template each fail
    one of those, so they are read as what they are rather than resolved as
    files.
    """
    target = span.partition("::")[0]
    if "/" not in target.strip("/") or any(character.isspace() for character in target):
        return False
    if any(character in _PLACEHOLDER or character == ":" for character in target):
        return False
    first = target.split("/", 1)[0]
    if first in {"..", "."}:
        return True
    return bool(_REPO_SEGMENT.fullmatch(first))


def _resolves(document: Path, token: str) -> bool:
    """Report whether ``token`` names a path that exists.

    A target that begins with ``../`` is resolved against the document's own
    directory alone, so its depth is the document's to get right. Any other
    target is resolved against that directory and against the repository
    root, so a link written from a nested skill and a path quoted the way a
    reader would type it both count.
    """
    target = token.partition("::")[0].partition("#")[0]
    if not target:
        return True
    if target.startswith("../"):
        return (document.parent / target).exists()
    return (document.parent / target).exists() or (REPO_ROOT / target).exists()


def _path_violations(document: Path) -> list[str]:
    """Return every relative path ``document`` names that cannot be opened."""
    text = _read(document)
    tokens = _LINK_TARGET.findall(text)
    tokens.extend(span for span in _CODE_SPAN.findall(text) if _span_names_a_path(span))
    return [
        _report(document, f"`{token}` names no path")
        for token in tokens
        if "YYYY" not in token
        and not token.startswith(_PATH_EXEMPT_PREFIXES)
        and not _resolves(document, token)
    ]


def _retired_tokens(cell: str) -> list[str]:
    """Return the retired command spellings ``cell`` names, wherever it names them.

    A cell is split into the words it spells, so a retired name is caught as the
    word it is whether it follows ``bun run``, stands alone, or sits inside the
    module path of a deleted file.
    """
    words = (word.strip(_CELL_PUNCTUATION) for word in cell.replace("`", " ").split())
    return sorted(
        word for word in words if word in RETIRED_COMMANDS or "clopen_verify" in word
    )


def _clopen_accepts(argv: list[str]) -> bool:
    """Report whether ``scripts/clopen.py``'s own parser accepts ``argv``.

    The subcommand names are the CLI's to state, so a documented invocation is
    handed to the parser rather than compared with a list kept here. The parser
    prints its usage before exiting, which the capture keeps out of a report.
    """
    with redirect_stderr(StringIO()):
        try:
            clopen.parser().parse_args(argv)
        except SystemExit:
            return False
    return True


def _command_violations(document: Path, cell: str, scripts: set[str]) -> list[str]:
    """Return every defect in one command-table cell's first column."""
    spelled = cell.strip("`").strip()
    words = spelled.split()
    if words[:2] == ["bun", "run"]:
        if len(words) < 3:
            return [_report(document, f"`{spelled}` names no script")]
        name = words[2]
        if name in scripts:
            return []
        return [_report(document, f"`bun run {name}` names no `package.json` script")]
    if spelled.startswith(MAINTENANCE_PREFIX):
        argv = spelled.removeprefix(MAINTENANCE_PREFIX).split()
        if not argv:
            return [_report(document, f"`{spelled}` names no subcommand")]
        if _clopen_accepts(argv):
            return []
        return [_report(document, f"`{spelled}` is no `scripts.clopen` invocation")]
    return [_report(document, f"`{spelled}` names no command this repository keeps")]


def _payee_directives(prelude: Path) -> list[tuple[int, str]]:
    """Return each ``payee`` directive's line number and value, in file order.

    The prelude grammar is one directive per line, so a line declares a payee
    when its first word is ``payee`` and its value is the rest of the line.
    """
    directives: list[tuple[int, str]] = []
    for number, line in enumerate(_read(prelude).splitlines(), 1):
        directive = line.split(maxsplit=1)
        if len(directive) == 2 and directive[0] == "payee":
            directives.append((number, directive[1]))
    return directives


def _preludes() -> list[Path]:
    """Return every prelude journal, sorted by name."""
    return sorted((REPO_ROOT / "preludes").glob("*.journal"))


def _declared_payees() -> set[str]:
    """Return every payee name the preludes declare."""
    return {name for prelude in _preludes() for _, name in _payee_directives(prelude)}


def _payee_declaration_violations() -> list[str]:
    """Return every prelude payee block out of byte order or repeating a name."""
    violations: list[str] = []
    for prelude in _preludes():
        where = _relative(prelude)
        directives = _payee_directives(prelude)
        for (number, name), (earlier, previous) in zip(directives[1:], directives):
            if name == previous:
                violations.append(f"{where}:{number}: `{name}` repeats line {earlier}")
            elif name < previous:
                violations.append(
                    f"{where}:{number}: `{name}` sorts before `{previous}`"
                )
    return violations


def _unparseable(error: Exception) -> list[str]:
    """Report a document the YAML reader refused, by the error it raised.

    ``pydantic_yaml`` declares no error type of its own: a shape violation
    arrives as pydantic's ``ValidationError`` and a syntax error from the reader
    ``pydantic_yaml`` wraps, which no manifest here declares. A repeated key is
    one of those syntax errors, so duplicates are reported here too. Both are
    reported as one violation rather than escaping the contract as a traceback.
    """
    return [f"does not parse: {error}"]


def _yaml_documents() -> list[Path]:
    """Return every YAML document in the secrets, skill, and fixture trees."""
    documents: list[Path] = []
    for root in (
        REPO_ROOT / "secrets",
        SKILLS_DIR,
        REPO_ROOT / "tests" / "fixtures" / "secrets",
    ):
        if not root.is_dir():
            continue
        documents.extend(
            path
            for path in root.rglob("*")
            if path.is_file() and path.suffix in {".yml", ".yaml"}
        )
    return sorted(documents)


def _yaml_order_violations(
    document: Path, node: _YamlValue, path: str = ""
) -> list[str]:
    """Return every mapping key out of lexicographic order beneath ``node``.

    The top-level ``sops`` metadata block is tool-owned and keeps sops' own
    field order; its UUID siblings are still checked here.
    """
    violations: list[str] = []
    if path == "/sops":
        return violations
    if isinstance(node, _YamlMapping):
        keys = list(node.root)
        for key, previous in zip(keys[1:], keys):
            if key < previous:
                where = path or "/"
                violations.append(
                    _report(
                        document,
                        f"{where}: key `{key}` sorts before `{previous}`",
                    )
                )
        for key, child in node.root.items():
            violations.extend(_yaml_order_violations(document, child, f"{path}/{key}"))
    elif isinstance(node, _YamlSequence):
        for index, child in enumerate(node.root):
            violations.extend(
                _yaml_order_violations(document, child, f"{path}/{index}")
            )
    return violations


def _yaml_document_violations(document: Path) -> list[str]:
    """Return every ordering defect in one YAML document, or a parse error."""
    try:
        parsed = parse_yaml_raw_as(_YamlMapping, _read(document))
    except (ValidationError, YAMLError) as error:
        return _unparseable(error)
    return _yaml_order_violations(document, parsed)


def _payee_mapping_violations(text: str) -> list[str]:
    """Return every mapping whose target no prelude declares or that maps to itself."""
    try:
        mappings = parse_yaml_raw_as(RootModel[dict[str, list[str]]], text).root
    except (ValidationError, YAMLError) as error:
        return _unparseable(error)
    declared = _declared_payees()
    violations: list[str] = []
    for alias, targets in sorted(mappings.items()):
        for target in targets:
            if target == alias:
                violations.append(f"`{alias}` maps to itself")
            elif target not in declared:
                violations.append(f"`{alias}` maps to undeclared `{target}`")
    return violations


def _id_mapping_violations(text: str) -> list[str]:
    """Return every defect in one payee id-mapping document's shape."""
    try:
        mappings = parse_yaml_raw_as(_IdentifierMappings, text).root
    except (ValidationError, YAMLError) as error:
        return _unparseable(error)
    violations: list[str] = []
    for payee, ordering in sorted(mappings.items()):
        if not all(ordering.orders):
            violations.append(f"`{payee}`: an `orders` row is empty")
        violations.extend(
            f"`{payee}`: `orders` names `{name}`, which `regex` does not define"
            for order in ordering.orders
            for name in order
            if name not in ordering.regex
        )
        for name, pattern in sorted(ordering.regex.items()):
            try:
                re.compile(pattern)
            except re.error as error:
                violations.append(f"`{payee}`: `regex.{name}`: {error}")
    return violations


def test_agents_command_table_matches_package_json() -> None:
    """Assert every documented command exists and no retired spelling survives.

    `AGENTS.md`'s table is the agent-facing command surface, so it is read cell
    by cell: a `bun run` cell must name a `package.json` script, an owner-run
    cell must name an invocation `scripts/clopen.py` accepts, and no cell may
    spell a retired command — the bare name included, which a contract phrased
    around the `bun run` form alone could not see.
    """
    agents_md = REPO_ROOT / "AGENTS.md"
    package_json = REPO_ROOT / "package.json"
    scripts = set(json.loads(_read(package_json))["scripts"])
    rows = _table_rows(_read(agents_md), COMMAND_TABLE_HEADER)
    violations: list[str] = []
    if not rows:
        violations.append(_report(agents_md, "declares no command table"))
    for row in rows:
        if len(row) != len(COMMAND_TABLE_HEADER):
            violations.append(
                _report(
                    agents_md,
                    f"the row `{row[0].strip('`')}` states {len(row)} cells",
                )
            )
            continue
        violations.extend(_command_violations(agents_md, row[0], scripts))
        violations.extend(
            _report(agents_md, f"the cell `{cell.strip('`')}` names `{token}`")
            for cell in row
            for token in _retired_tokens(cell)
        )
    violations.extend(
        _report(package_json, f"`{name}` must not be an agent command")
        for name in RETIRED_SCRIPTS
        if name in scripts
    )
    _check(
        "every documented command must exist, and no retired spelling may return",
        violations,
    )


def test_skill_frontmatter_and_budget() -> None:
    """Assert each skill names itself and its `SKILL.md` fits its budget.

    Rows are recognized by shape — a name and a line count — and compared with
    the tree in both directions, so a missing row and a stray row both fail.
    """
    budget, malformed = _skill_budget()
    skills = {skill.name: skill for skill in _skill_dirs()}
    violations = [_report(SKILL_AUTHORING, detail) for detail in malformed]
    for name, skill in sorted(skills.items()):
        document = skill / "SKILL.md"
        if not document.is_file():
            violations.append(_report(document, "missing"))
            continue
        fields, lines = _frontmatter(document), len(_read(document).splitlines())
        if fields.get("name") != name:
            violations.append(_report(document, f"`name` must be `{name}`"))
        if not 0 < len(fields.get("description", "")) <= 1024:
            violations.append(_report(document, "`description` is empty or too long"))
        if name not in budget:
            violations.append(_report(document, "has no row in the budget table"))
        elif lines > budget[name]:
            violations.append(
                _report(document, f"{lines} lines, budget {budget[name]}")
            )
    violations.extend(
        _report(SKILL_AUTHORING, f"`{name}` is no skill")
        for name in sorted(set(budget) - set(skills))
    )
    _check("every skill declares itself and keeps its line budget", violations)


def test_aspect_skills_run_the_five_sections_in_order() -> None:
    """Assert each aspect and `add-payee` runs its sections as the skeleton rule states.

    `skill-authoring` fixes the order for the sixteen aspects and for `add-payee`,
    which puts its questions before its example, so seventeen skills are asserted;
    `ingest`, `fix-journals`, and `migrate` are task-shaped and take the sections
    their job needs, and a rule a test can assert must not live only in prose.
    """
    targets = [
        (skill.name, _ASPECT_SECTIONS)
        for skill in _skill_dirs()
        if skill.name.startswith("ingest-")
    ]
    targets.append(("add-payee", _PAYEE_SECTIONS))
    violations: list[str] = []
    for name, expected in targets:
        document = AGENTS_DIR / "skills" / name / "SKILL.md"
        sections = _sections(_read(document))
        missing = [section for section in expected if section not in sections]
        violations.extend(
            _report(document, f"has no `## {section}` section") for section in missing
        )
        present = [section for section in sections if section in expected]
        if not missing and present != list(expected):
            violations.append(
                _report(
                    document,
                    f"runs {', '.join(present)}; the rule states {', '.join(expected)}",
                )
            )
    _check(
        "each aspect and `add-payee` must run its five sections in order", violations
    )


def test_every_skill_asset_is_routed() -> None:
    """Assert every asset beside a `SKILL.md` is named in it.

    A name counts as routed when the `SKILL.md` links to the file or quotes it as
    inline code, so the contract reads the spans the document parses into and
    not its prose: a sentence that happens to contain an asset's name routes
    nothing.
    """
    violations: list[str] = []
    for skill in _skill_dirs():
        document = skill / "SKILL.md"
        if not document.is_file():
            violations.append(_report(document, "missing, so it routes no asset"))
            continue
        named = _named_files(_read(document))
        violations.extend(
            _report(asset, f"is not named in {_relative(document)}")
            for asset in sorted(skill.rglob("*"))
            if asset.is_file() and asset.name != "SKILL.md" and asset.name not in named
        )
    _check("every skill asset must be routed from its `SKILL.md`", violations)


def test_prompt_mirror_is_the_prompt_directory() -> None:
    """Assert `.opencode/commands` is the prompt directory, or a byte-identical copy.

    The mirror is a tracked symlink, so reading both paths compares one inode
    with itself and a byte comparison could never fail. The contract therefore
    checks where a symlink points, and asks for matching names and bytes only
    when the mirror is a real directory: replacing the link with a stale copy is
    the regression, and it fails here.
    """
    violations: list[str] = []
    sources = _file_names(PROMPTS_DIR)
    if not sources:
        violations.append(_report(PROMPTS_DIR, "holds no prompt"))
    if MIRROR_DIR.is_symlink():
        if MIRROR_DIR.resolve() != PROMPTS_DIR.resolve():
            violations.append(
                _report(
                    MIRROR_DIR,
                    f"links to `{os.readlink(MIRROR_DIR)}`, not the prompt directory",
                )
            )
    elif not MIRROR_DIR.is_dir():
        violations.append(
            _report(MIRROR_DIR, "is neither the prompt directory nor a copy of it")
        )
    else:
        mirrors = _file_names(MIRROR_DIR)
        if not mirrors:
            violations.append(_report(MIRROR_DIR, "holds no prompt"))
        violations.extend(
            _report(MIRROR_DIR / name, "has no source prompt")
            for name in sorted(mirrors - sources)
        )
        violations.extend(
            _report(PROMPTS_DIR / name, "has no mirror")
            for name in sorted(sources - mirrors)
        )
        violations.extend(
            _report(MIRROR_DIR / name, f"differs from its source `{name}`")
            for name in sorted(sources & mirrors)
            if (PROMPTS_DIR / name).read_bytes() != (MIRROR_DIR / name).read_bytes()
        )
    _check(
        "`.opencode/commands` must be the prompt directory or a byte-identical copy",
        violations,
    )


def test_no_agent_frontmatter_in_skill_dirs() -> None:
    """Assert no skill asset reads as an agent definition.

    An agent definition lives in `.agents/agents/` alone, must state its `name`
    and `description`, and must take `model: inherit`: the project allows no other
    model scope, and a literal model id would abort every dispatch.
    """
    assets = [
        path
        for skill in _skill_dirs()
        for path in sorted(skill.rglob("*"))
        if path.is_file() and path.name != "SKILL.md"
    ]
    violations = [
        _report(document, f"carries `{key}`, so it reads as an agent definition")
        for document in assets
        for key in _AGENT_KEYS
        if key in _frontmatter(document)
    ]
    violations.extend(_agent_violations(AGENTS_DIR / "agents"))
    _check(
        "agent definitions live in `.agents/agents/` and take `model: inherit`",
        violations,
    )


def _agent_violations(directory: Path) -> list[str]:
    """Return every agent definition missing its name, description, or scope.

    A directory holding no agent definition is itself a violation, so deleting
    the definitions cannot turn the contract green.
    """
    documents = sorted(directory.glob("*.md"))
    if not documents:
        return [f"{directory}: holds no agent definition"]
    violations: list[str] = []
    for document in documents:
        fields = _frontmatter(document)
        violations.extend(
            _report(document, f"frontmatter `{key}` is missing")
            for key in ("name", "description")
            if not fields.get(key)
        )
        model = fields.get("model", "absent")
        if model != "inherit":
            violations.append(_report(document, f"`model` is `{model}`, not `inherit`"))
    return violations


def _instruction_violations(directory: Path) -> list[str]:
    """Return every instruction file that does not declare what and where it is.

    The walk is recursive, so an instruction file in a subdirectory is checked
    the same way the budget contract measures it. A directory holding no
    instruction file is itself a violation, so deleting the instruction tree
    cannot turn the contract green.
    """
    documents = sorted(directory.rglob("*.md"))
    if not documents:
        return [f"{directory}: holds no instruction file"]
    return [
        _report(document, f"frontmatter `{key}` is missing or empty")
        for document in documents
        for key in ("name", "description", "applyTo")
        if not _frontmatter(document).get(key)
    ]


def test_instructions_have_apply_to() -> None:
    """Assert every instruction file declares a name, a description, and a scope."""
    _check(
        "every instruction file must declare what it is and where it applies",
        _instruction_violations(AGENTS_DIR / "instructions"),
    )


def test_emptied_document_trees_fail_their_contracts(
    tmp_path: PathLike[str],
) -> None:
    """Point both document contracts at an empty tree and assert they report it.

    An instruction tree and an agent directory both reach their contracts as a
    set of documents, so an emptied tree has to fail loudly rather than pass
    with nothing to check.
    """
    empty = Path(tmp_path)
    assert _instruction_violations(empty)
    assert _agent_violations(empty)


def test_document_paths_resolve() -> None:
    """Assert every relative path an agent-facing document names can be opened.

    The documents are the ones `_path_documents()` returns: `AGENTS.md`,
    `README.md`, and every markdown file under `.agents/` outside the gitignored
    workspace. A path is a link target, or an inline-code span that reads as
    one: a fragment, a URL, and a span carrying a placeholder (`<name>`, a
    `YYYY` template) name no file by construction and are exempt.
    """
    documents = _path_documents()
    assert documents
    _check(
        "every relative path a document names must resolve",
        [
            violation
            for document in documents
            for violation in _path_violations(document)
        ],
    )


def test_runtime_cache_exemption_does_not_exempt_tracked_paths(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """Let the runtime cache pass while a missing tracked path still fails."""
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", Path(tmp_path))
    document = Path(tmp_path) / "probe.md"
    document.write_text(
        "`scripts/utils/__pycache__/cache.cache.json`\n`definitely/missing/file.txt`\n"
    )
    violations = _path_violations(document)
    assert len(violations) == 1
    assert "definitely/missing/file.txt" in violations[0]


def test_cache_exemption_does_not_exempt_tracked_paths(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """Let the daemon cache pass while a missing tracked path still fails."""
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", Path(tmp_path))
    document = Path(tmp_path) / "probe.md"
    document.write_text("`.cache/ledger/daemon.json`\n`definitely/missing/file.txt`\n")
    violations = _path_violations(document)
    assert len(violations) == 1
    assert "definitely/missing/file.txt" in violations[0]


def test_workspace_exemption_does_not_exempt_tracked_paths(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """Let the gitignored workspace pass while a missing tracked path still fails."""
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", Path(tmp_path))
    document = Path(tmp_path) / "probe.md"
    document.write_text("`.agents/workspace/probe.md`\n`definitely/missing/file.txt`\n")
    violations = _path_violations(document)
    assert len(violations) == 1
    assert "definitely/missing/file.txt" in violations[0]


def test_no_document_names_the_retired_sources_tree() -> None:
    """Assert no agent-facing document names the `sources/` tree the owner folded away.

    The originals now live inside the gitignored workspace, which no other
    document may point into by name, so a document that still says `sources/`
    sends a reader looking for a tree that is not there.
    """
    offenders = [
        document.relative_to(REPO_ROOT).as_posix()
        for document in _path_documents()
        if re.search(r"(?<![\w.-])sources/", _read(document))
    ]
    assert not offenders, f"these documents name the retired sources tree: {offenders}"


def test_ingest_tokens_name_skill_directories() -> None:
    """Assert every `ingest-*` token quoted in a document names a skill directory.

    The spans a path contract already parses are the spans read here: a link
    target or an inline-code span, never loose prose. Every token a document
    quotes is compared with the directory names, and one assertion reports each
    miss with the file that carried it.
    """
    skills = {skill.name for skill in _skill_dirs()}
    violations: list[str] = []
    for document in _path_documents():
        text = _read(document)
        spans = _LINK_TARGET.findall(text)
        spans.extend(_CODE_SPAN.findall(text))
        missing = {
            token
            for span in spans
            for token in _INGEST_TOKEN.findall(span)
            if token not in skills
        }
        violations.extend(
            _report(document, f"`{token}` names no skill directory")
            for token in sorted(missing)
        )
    _check(
        "every `ingest-*` token in a document must name a skill directory",
        violations,
    )


def test_yaml_mappings_are_sorted_by_key() -> None:
    """Assert every scoped YAML document sorts each mapping's keys."""
    documents = _yaml_documents()
    assert documents, "the scoped trees must hold at least one YAML document"
    violations = [
        violation
        for document in documents
        for violation in _yaml_document_violations(document)
    ]
    _check("every scoped YAML mapping must sort its keys lexicographically", violations)


def test_mapping_targets_are_declared_payees() -> None:
    """Assert every payee mapping names a declared payee and none maps to itself."""
    document = AGENTS_DIR / "skills" / "ingest" / "payee_mappings.yml"
    _check(
        "every mapping target must be a declared payee, and no alias maps to itself",
        [_report(document, d) for d in _payee_mapping_violations(_read(document))],
    )


def test_id_mapping_shapes() -> None:
    """Assert the id mappings parse, keep unique keys, and name compilable regexes."""
    document = AGENTS_DIR / "skills" / "ingest" / "id_mappings.yml"
    _check(
        "each payee's identifier orders must name regexes it defines",
        [_report(document, d) for d in _id_mapping_violations(_read(document))],
    )


def test_payee_declarations_are_ordered_and_unique() -> None:
    """Assert each prelude's payee block is in strict byte order and free of repeats.

    The contract covers both properties because `.agents/skills/add-payee/SKILL.md`
    mandates them together, and the duplicate is the more dangerous of the two:
    two declarations of one merchant is how a payee silently splits in two.
    """
    _check(
        "every prelude's `payee` declarations must be in strict byte order and unique",
        _payee_declaration_violations(),
    )


def test_secrets_symlinks_exist() -> None:
    """Both secrets modules have a direct human symlink with a relative target."""
    expected = {"secrets": Path("secrets.py"), "secretsd": Path("secretsd.py")}
    violations: list[str] = []
    for name, target in expected.items():
        link = REPO_ROOT / "scripts" / name
        if not link.is_symlink():
            violations.append(_relative(link) + ": missing symlink")
        elif Path(os.readlink(link)) != target:
            violations.append(_relative(link) + f": target is {os.readlink(link)}")
    _check("secrets command symlinks", violations)


def test_statement_states_the_two_minute_window_and_no_silent_update() -> None:
    """Assert the statement aspect's Rules section states the owner's window.

    A clock difference of two minutes or less is written and reported, and a
    larger one, a moved date, and a contradicted amount are confirmed first.
    The Rules section must say so, must not claim a change the report omits,
    and must not keep the field list that forbade the date and the amount it
    now governs. The frontmatter is excluded, so the description cannot
    satisfy the contract on the rules' behalf.
    """
    aspect = _read(SKILLS_DIR / "ingest-statement" / "SKILL.md")
    rules = aspect.split("## Rules", 1)[1].split("## Procedure", 1)[0]
    assert "of two minutes or less is written and reported" in rules
    assert "moves the counterpart posting" in rules
    assert "without appearing in the report" not in rules
    assert "The only fields a match may change are" not in rules
    assert "silently" not in rules


def test_examples_bank_headers_keep_the_formatter_order() -> None:
    """Assert every `;`-commented transaction header in the bank survives formatting.

    Examples are never run through the journal formatter, so nothing else
    catches a header the formatter would rewrite. Each header is compared with
    `scripts/format.py`'s own ordering, so a header this test accepts is one the
    formatter emits unchanged.
    """
    bank = (SKILLS_DIR / "ingest" / "examples.md").read_text(encoding="UTF-8")
    headers = [
        line for line in bank.splitlines() if re.match(r"^\d{4}-\d{2}-\d{2} .*;", line)
    ]
    assert headers
    offenders: list[str] = []
    for line in headers:
        formatted = _sort_props(line)
        if formatted != line:
            offenders.append(f"{line!r} would be formatted as {formatted!r}")
    assert not offenders, f"these headers are not formatter-stable: {offenders}"


def test_the_agent_layer_names_every_directory_it_counts() -> None:
    """Assert the inventory names every directory under `.agents/`.

    The count and the backticked members must agree with the tree, so a sixth
    directory or a swapped member fails. The gitignored `workspace/` is absent
    from a fresh checkout, so it may be named without being on disk.
    """
    architecture = _read(AGENTS_DIR / "instructions" / "architecture.instructions.md")
    paragraph = next(
        block
        for block in architecture.split("\n\n")
        if "directories under `.agents/`" in block
    )
    named = {
        span[:-1]
        for span in _CODE_SPAN.findall(paragraph)
        if re.fullmatch(r"[a-z][a-z0-9-]*/", span)
    }
    present = {entry.name for entry in AGENTS_DIR.iterdir() if entry.is_dir()}
    assert "Five directories under `.agents/`" in architecture
    assert "Four directories under `.agents/`" not in architecture
    assert len(named) == 5, f"the inventory names {len(named)} directories"
    assert present <= named, f"the inventory omits {sorted(present - named)}"
    assert named - present <= {"workspace"}, (
        f"the inventory names absent directories: {sorted(named - present)}"
    )


def test_no_document_calls_the_gate_a_verification_pass() -> None:
    """Assert the gate keeps one name across the agent layer.

    The `ingest` skill calls its closing section `## Validation gate`, and every
    aspect defers to that name; a heading or a rule that calls it a verification
    pass, gate, or report sends a reader to a section that is not there.
    """
    offenders = [
        _relative(document)
        for document in _path_documents()
        if _RETIRED_GATE.search(_read(document))
    ]
    assert not offenders, f"these documents keep the old gate name: {offenders}"


def test_a_parent_segment_names_a_path() -> None:
    """A pointer written from a nested skill is a path like any other."""
    assert _span_names_a_path("../ingest/examples.md")
    assert _span_names_a_path("./examples.md")
    assert not _span_names_a_path("..")
    assert not _span_names_a_path("../")


def test_a_missing_parent_pointer_is_reported(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """An admitted `../` span is resolved, so one naming nothing is reported.

    The classifier test pins only that a parent segment is admitted. This pins
    the half after it: the probe document sits one level below the patched
    repository root and names a tree that holds no `nowhere/`, so the span can
    only pass if the guard resolves it, and the guard has to report the file
    and the span it names.
    """
    root = Path(tmp_path)
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", root)
    document = root / "skill" / "probe.md"
    document.parent.mkdir()
    document.write_text("`../nowhere/missing.md`\n", encoding="UTF-8")
    assert _path_violations(document) == [
        "skill/probe.md: `../nowhere/missing.md` names no path"
    ]


def test_a_parent_pointer_with_the_wrong_depth_is_reported(
    tmp_path: PathLike[str],
    monkeypatch: MonkeyPatch,
) -> None:
    """A `../` span resolves against the document's own directory, depth included.

    The probe document sits two levels below the patched repository root and
    names a file that is two levels up, so the pointer is the one a reader at
    that depth would type. The same name one level too high names the root's
    own parent, which holds no such file, and the guard has to report it rather
    than find the tail at the root; a `./` span stays the local path it is.
    """
    root = Path(tmp_path)
    monkeypatch.setattr("tests.docs.test_doc_contracts.REPO_ROOT", root)
    journal = root / "ledger" / "self.journal"
    journal.parent.mkdir()
    journal.write_text("", encoding="UTF-8")
    document = root / "one" / "two" / "probe.md"
    document.parent.mkdir(parents=True)

    document.write_text("`../../ledger/self.journal`\n`./probe.md`\n", encoding="UTF-8")
    assert _path_violations(document) == []

    document.write_text("`../../../ledger/self.journal`\n", encoding="UTF-8")
    assert _path_violations(document) == [
        "one/two/probe.md: `../../../ledger/self.journal` names no path"
    ]


"""The fence that opens a worked block in the transaction-format canon."""
_HLEDGER_BLOCK = re.compile(r"```hledger\n(?P<body>.*?)```", re.DOTALL)

"""The gap between a posting's account and its amount: two spaces or more.

The canon mandates the gap and lets an account hold a single space, as
`assets:banks:<bank-uuid>:HKD savings` does, so the gap separates the fields
and the spaces inside an account do not.
"""
_POSTING_GAP = re.compile(r"\s{2,}")

"""What an amount begins with: a sign or a digit."""
_AMOUNT_START = re.compile(r"[-+]?\d")


def _posting_amount(line: str) -> str | None:
    """Return one posting's amount, or ``None`` when the line states none.

    A posting is a four-space-indented line whose account and amount sit across
    the two-space gap the canon mandates, and a second field that begins with
    neither a sign nor a digit states no amount this guard can read: a
    parenthesized negative and a sign set off by a space are both read that way.
    A posting that states no amount is left out because hledger infers the
    balancing one, so its sign is inferred with it and the block's other
    postings still decide the order; a block of amountless postings alone is
    skipped as one sign only, the rule that skips any block showing one sign.
    """
    if not line.startswith("    "):
        return None
    fields = _POSTING_GAP.split(line.strip(), maxsplit=1)
    if len(fields) < 2:
        return None
    amount = fields[1].split()[0]
    return amount if _AMOUNT_START.match(amount) else None


def test_transaction_format_posts_every_debit_before_every_credit() -> None:
    """Assert each worked block in the posting-order section runs debits first.

    The rule is prose, and prose drifts: this reads the blocks that illustrate
    it, so a block rewritten in the other order fails rather than teaches it. A
    debit is the positive amount and a credit the negative one throughout the
    section's blocks, and a block with one sign only is skipped because it
    cannot show the order. A run that skipped every block fails rather than
    passing with nothing read.
    """
    canon = AGENTS_DIR / "instructions" / "transaction-format.instructions.md"
    section = _read(canon).split("## Posting order", 1)[1]
    offenders: list[str] = []
    checked = 0
    for block in _HLEDGER_BLOCK.finditer(section):
        amounts = [
            amount
            for line in block.group("body").splitlines()
            if (amount := _posting_amount(line)) is not None
        ]
        signs = [amount.startswith("-") for amount in amounts]
        if len(set(signs)) < 2:
            continue
        checked += 1
        if signs != sorted(signs):
            offenders.append(block.group("body"))
    assert checked, f"{_relative(canon)}: no worked block shows the posting order"
    assert not offenders, f"these blocks post a credit before a debit: {offenders}"
