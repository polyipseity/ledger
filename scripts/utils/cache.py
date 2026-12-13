"""Script-level cache helpers.

This module implements the simple per-script cache used by scripts. The
cache file is placed in ``./__pycache__`` and its name is derived
from the module's filename: ``{stem}.cache.json`` (for example: ``cache.cache.json``).
Setting ``PI_LEDGER_CACHE_FILE`` moves it, which the test suite does so that a
run never writes into the package tree.
"""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from json import JSONDecodeError
from logging import getLogger
from os import PathLike, environ, fspath, makedirs, walk
from os.path import basename, dirname, isdir, join, relpath, splitext
from types import TracebackType
from typing import Self

from anyio import Lock, Path
from pydantic import BaseModel, Field, RootModel, ValidationError

"""Public symbols exported by this module."""
__all__ = (
    "CACHE_FILE_VARIABLE",
    "CacheModel",
    "FileEntryModel",
    "JournalRunContext",
    "ScriptEntryModel",
    "cache_file_path",
    "evict_old_scripts",
    "file_hash",
    "journal_hash",
    "mark_journal_processed",
    "read_script_cache",
    "script_key_from",
    "should_skip_journal",
    "write_script_cache",
)

"""Logger for cache parse and validation warnings."""
logger = getLogger(__name__)


# Cache filename derived from this module's filename (e.g. "cache.cache.json").
"""Stem of this module's filename, used to build cache filenames."""
_MODULE_STEM = splitext(basename(__file__))[0]
"""Cache filename for this script (e.g. cache.cache.json)."""
_SCRIPT_CACHE_NAME = f"{_MODULE_STEM}.cache.json"
"""Anyio lock protecting concurrent reads/writes of the script cache file."""
_CACHE_LOCK: Lock = Lock()


# Pydantic models for typed cache -------------------------------------------
class FileEntryModel(BaseModel):
    """Per-file cache entry model.

    Attributes:
        hash: SHA256 hex digest of the file content when it was processed.
        last_success: UTC datetime of the last successful processing for this file.
    """

    hash: str | None = None
    last_success: datetime | None = None


class ScriptEntryModel(BaseModel):
    """Per-script cache entry model.

    Attributes:
        last_access: UTC datetime when the script was last run or accessed.
        files: Mapping from journal path (string) to :class:`FileEntryModel`.
    """

    last_access: datetime | None = None
    files: dict[str, FileEntryModel] = Field(default_factory=dict)


class CacheModel(RootModel[dict[str, ScriptEntryModel]]):
    """Root model mapping script keys to :class:`ScriptEntryModel`.

    Using a RootModel lets us validate the entire cache file as a mapping and
    keep a strongly-typed in-memory representation accessible as ``cache.root``.
    """

    root: dict[str, ScriptEntryModel]


"""Environment variable naming an alternate cache file."""
CACHE_FILE_VARIABLE = "PI_LEDGER_CACHE_FILE"


def cache_file_path() -> PathLike[str]:
    """Return the Path of the cache file.

    The path is the value of ``PI_LEDGER_CACHE_FILE`` when that variable is
    set, which lets a test or another caller keep its cache writes out of the
    package tree, and ``./__pycache__`` otherwise. The parent directory is
    created when it is missing.
    """
    override = environ.get(CACHE_FILE_VARIABLE)
    cache_file = (
        Path(override)
        if override is not None
        else Path(join(dirname(__file__), "__pycache__", _SCRIPT_CACHE_NAME))
    )
    makedirs(fspath(cache_file.parent), exist_ok=True)
    return cache_file


async def read_script_cache() -> CacheModel:
    """Read and validate the cache file and return a :class:`CacheModel`.

    A missing file, a blank file, and a file that fails the model's parse or
    validation each return an empty cache, and a parse or validation failure
    logs a warning that names the file. Any other read error propagates,
    because a permissions or IO fault is not an absent cache.
    """
    cache_path = Path(cache_file_path())
    try:
        async with await cache_path.open(mode="r+t", encoding="utf-8") as fh:
            text = await fh.read()
            if not text.strip():
                return CacheModel(root={})
            try:
                model = CacheModel.model_validate_json(text)
            except (JSONDecodeError, ValidationError):
                logger.warning(
                    "Cache file %s is invalid (parse/validation error); invalidating all caches",
                    cache_path,
                )
                return CacheModel(root={})
            return model
    except FileNotFoundError:
        return CacheModel(root={})


async def write_script_cache(content: CacheModel) -> None:
    """Write ``content`` (a :class:`CacheModel`) to disk.

    Pydantic's `model_dump_json` will serialize nested datetimes as ISO strings
    by default, producing the same on-disk format used previously.
    """
    cache_path = Path(cache_file_path())
    # Use Pydantic's JSON serialization to produce stable ISO-formatted datetimes
    # and to ensure any future fields are serialized consistently.
    json_text = content.model_dump_json(indent=2, exclude_none=True)
    async with await cache_path.open(mode="w+t", encoding="utf-8") as fh:
        await fh.write(json_text)


async def file_hash(path: PathLike[str]) -> str:
    """Return the SHA256 hex digest of ``path``'s current bytes.

    This helper is used for generic files such as script sources. Journal files
    are text-oriented and have their own hashing logic; see
    :func:`journal_hash` for that behaviour.
    """
    async with await Path(path).open(mode="rb") as fh:
        data = await fh.read()
    return sha256(data).hexdigest()


async def journal_hash(path: PathLike[str]) -> str:
    """Compute a SHA256 digest of a journal-style text file.

    Journal files (including those in ``preludes/``) are logically a list of
    lines. When hashing we read the file as text, split into lines *without*
    retaining the line endings, then remove any *leading* or *trailing* lines
    that are empty or consist solely of whitespace.  Interior blank lines are
    preserved so that indentation and deliberate spacing in the middle of the
    file still affect the hash.  The digest is computed over the
    ``"\n".join(trimmed_lines)`` byte sequence encoded as UTF-8. This keeps the
    hash stable across platform newline differences and ignores extraneous
    blank lines at the file edges.

    A ``FileNotFoundError`` is raised if the path cannot be opened, matching
    :func:`file_hash`.
    """
    # Read in text mode so we can splitlines() reliably.
    # ``splitlines()`` removes line endings, exactly what we want.
    async with await Path(path).open(mode="rt", encoding="utf-8") as fh:
        text = await fh.read()
    # ``splitlines()`` gives us the raw lines without endings.  We now trim
    # *only* leading/trailing lines that are empty or whitespace-only; interior
    # lines are left untouched to preserve indentation.  This matches the
    # documented behaviour above.
    all_lines = text.splitlines()
    start = 0
    end = len(all_lines)
    while start < end and not all_lines[start].strip():
        start += 1
    while end > start and not all_lines[end - 1].strip():
        end -= 1
    trimmed = all_lines[start:end]
    joined = "\n".join(trimmed).encode("utf-8")
    return sha256(joined).hexdigest()


# Path to the project's `preludes/` directory (resolved relative to the
# repository root). Exposed as a module-level variable so tests can override
# it when needed. Use an anyio `Path` so callers/tests can work with a
# path-like object directly.
"""Path to the preludes directory (repository root / preludes)."""
_PRELUDES_DIR: Path = Path(__file__).parent.parent.parent / "preludes"


async def _preludes_hash() -> str:
    """Return a deterministic SHA256 hex digest of all files under
    ``preludes/``.

    The digest is computed over each file's relative path (to the preludes
    directory) followed by its bytes, iterating files in sorted order to
    guarantee reproducibility.

    If the preludes directory does not exist or contains no files an empty
    string is returned.
    """
    # Walk synchronously to collect paths, read file bytes asynchronously

    if not isdir(fspath(_PRELUDES_DIR)):
        return ""

    files: list[str] = []
    for root, _dirs, names in walk(fspath(_PRELUDES_DIR)):
        for name in names:
            files.append(join(root, name))
    if not files:
        return ""

    files.sort()
    h = sha256()
    for full in files:
        # incorporate the file's relative path so renames change the hash
        rel = relpath(full, fspath(_PRELUDES_DIR))
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        async with await Path(full).open(mode="rb") as fh:
            data = await fh.read()
        h.update(data)
    return h.hexdigest()


async def script_key_from(script_id: PathLike[str]) -> str:
    """Return a script key in the form ``<filename>@<sha256(contents)>+preludes@<sha256>``.

    ``script_id`` must be an :class:`os.PathLike` pointing at the invoking
    script. The file is read asynchronously; if the file cannot be read the
    function fails fast and raises :class:`FileNotFoundError`.

    The project's ``preludes/`` files are also included in the key so that any
    change to preludes forces a cache miss and triggers reprocessing of
    journals.

    Raises
    ------
    FileNotFoundError
        If ``script_id`` does not exist or cannot be opened for reading.
    """
    try:
        async with await Path(script_id).open(mode="rb") as fh:
            data = await fh.read()
    except Exception as exc:
        raise FileNotFoundError(f"script file {script_id} not readable: {exc}") from exc

    script_hash = sha256(data).hexdigest()
    preludes_hash = await _preludes_hash()
    # Always include the preludes hash in the key (may be empty). This guarantees
    # that changes under `preludes/` always affect the script cache key and
    # therefore force reprocessing of journals when preludes change.
    return f"{Path(script_id).name}@{script_hash}+preludes@{preludes_hash}"


async def should_skip_journal(script_id: PathLike[str], journal: PathLike[str]) -> bool:
    """Return True if ``journal`` can be safely skipped for ``script_id``.

    ``script_id`` must be an :class:`os.PathLike` pointing at the invoking script.
    The function compares the cached file hash against the current file hash.
    """
    async with _CACHE_LOCK:
        cache = await read_script_cache()
        key = await script_key_from(script_id)
        entry = cache.root.get(key)
        if entry is None:
            return False

        try:
            cur_hash = await journal_hash(journal)
        except FileNotFoundError:
            return False

        files = entry.files
        file_entry = files.get(fspath(journal))
        if not file_entry:
            return False
        return file_entry.hash == cur_hash


async def mark_journal_processed(
    script_id: PathLike[str], journal: PathLike[str]
) -> None:
    """Record the journal's current content hash as processed for ``script_id``.

    This function immediately persists the change and updates the script's
    ``last_access`` timestamp.
    """
    async with _CACHE_LOCK:
        cache = await read_script_cache()
        key = await script_key_from(script_id)
        now = datetime.now(UTC)
        entry = cache.root.setdefault(key, ScriptEntryModel())
        entry.last_access = now
        try:
            cur_hash = await journal_hash(journal)
        except FileNotFoundError:
            return
        entry.files[fspath(journal)] = FileEntryModel(hash=cur_hash, last_success=now)

        evict_old_scripts(cache)
        await write_script_cache(cache)


def evict_old_scripts(
    cache: CacheModel,
    *,
    script_age_seconds: float = 24 * 3600.0,
    file_age_seconds: float = 30 * 24 * 3600.0,
) -> None:
    """Evict script keys and old file entries from the cache.

    Parameters
    ----------
    cache:
        The :class:`CacheModel` to mutate in-place.
    script_age_seconds:
        The age threshold in *seconds* after which a script's ``last_access``
        will cause the entire script entry to be removed. Defaults to 1 day.
    file_age_seconds:
        The age threshold in *seconds* after which per-file ``last_success``
        timestamps are considered stale and removed. Defaults to 30 days.

    Modifies ``cache`` in-place.
    """
    now_ts = datetime.now(UTC).timestamp()

    script_threshold = now_ts - script_age_seconds
    file_threshold = now_ts - file_age_seconds

    for k in list(cache.root.keys()):
        entry = cache.root.get(k)
        if not isinstance(entry, ScriptEntryModel):
            del cache.root[k]
            continue

        # If last_access exists and is too old, evict entire script
        last_access = entry.last_access
        if last_access is not None:
            try:
                t = last_access.timestamp()
            except (AttributeError, OverflowError, OSError, ValueError):
                # Malformed timestamp; evict the script entry
                del cache.root[k]
                continue
            if t < script_threshold:
                del cache.root[k]
                continue

        # Evict old or malformed file entries based on last_success
        files = entry.files
        for f in list(files.keys()):
            f_entry = files.get(f)
            if not isinstance(f_entry, FileEntryModel):
                del files[f]
                continue
            last_success = f_entry.last_success
            if last_success is None:
                # No success timestamp -> treat as stale and remove
                del files[f]
                continue
            try:
                t = last_success.timestamp()
            except (AttributeError, OverflowError, OSError, ValueError):
                # Malformed timestamp -> remove file entry
                del files[f]
                continue
            if t < file_threshold:
                del files[f]


class JournalRunContext:
    """Async context manager to coordinate per-script journal processing.

    Usage:
        async with JournalRunContext(Path(__file__), journals) as run:
            # run.to_process contains journals that need processing
            for journal in run.to_process:
                ...process journal...
                run.report_success(journal)

    Behavior:
    - On entry the context manager checks the cache to split journals into
      ``to_process`` (need processing) and ``skipped`` (unchanged since last
      successful run).
    - Call :meth:`report_success` for each successfully processed journal.
    - On exit the manager will always update the script's ``last_access``
      timestamp.
    - If the body completed successfully (no exception) it will also record any
      reported journal file hashes and update ``last_success`` for skipped files.
    - If the body raised an exception only ``last_access`` is persisted; no
      file hashes or per-file ``last_success`` timestamps are recorded.
    """

    def __init__(
        self,
        script_id: PathLike[str],
        journals: Iterable[PathLike[str]],
        *,
        cache: bool = True,
    ) -> None:
        """Create a JournalRunContext.

        Parameters:
            script_id: Path to the invoking script (used to compute a cache key).
            journals: Iterable of journal Path objects to consider for processing.
            cache: When ``False`` the context disables all cache lookups and
                writes. This mode is used by ``clopen.py`` where a full run is
                always required and caching is unnecessary. The default ``True``
                preserves the existing behaviour for other scripts.
        """
        """Create a JournalRunContext.

        Parameters:
            script_id: Path to the invoking script (used to compute a cache key).
            journals: Iterable of journal Path objects to consider for processing.

        The context will compute which journals need processing and provide
        methods to report successful processing so that the cache can be
        updated on exit.
        """
        self.script_id = script_id
        self._journals = list(journals)
        self.to_process: list[PathLike[str]] = []
        self.skipped: list[PathLike[str]] = []
        self._reported: set[PathLike[str]] = set()
        self._script_key: str | None = None
        # disable cache operations when False
        self._cache = cache

    async def __aenter__(self) -> Self:
        """Enter the async context.

        On entry this either partitions the provided journals via the cache (the
        original behaviour) or, when caching is disabled, treats every journal as
        needing processing.
        """
        if not self._cache:
            # skip loading/writing cache entirely
            self.to_process = list(self._journals)
            self.skipped = []
            return self

        async with _CACHE_LOCK:
            cache = await read_script_cache()
            key = await script_key_from(self.script_id)
            self._script_key = key
            entry = cache.root.setdefault(key, ScriptEntryModel())
            entry.files = entry.files or {}

            for j in self._journals:
                files = entry.files
                file_entry = files.get(fspath(j))
                try:
                    cur_hash = await journal_hash(j)
                except FileNotFoundError:
                    self.to_process.append(j)
                    continue
                if file_entry and file_entry.hash == cur_hash:
                    self.skipped.append(j)
                else:
                    self.to_process.append(j)

        return self

    def report_success(self, journal: PathLike[str]) -> None:
        """Record that ``journal`` was successfully processed in this session."""
        if journal not in self._journals:
            raise ValueError("journal not managed by this JournalRunContext instance")
        self._reported.add(journal)

    @property
    def reported(self) -> Sequence[PathLike[str]]:
        """Return a sorted list of :class:`os.PathLike` objects that were processed successfully.

        This property provides a convenient, read-only view over the internal
        ``_reported`` set preserving a stable ordering for display purposes.
        """
        return sorted(self._reported, key=lambda p: fspath(p))

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        """Exit the context and persist results.

        On successful exit (no exception) this updates the cache with hashes and
        per-file `last_success` timestamps for reported and skipped files. If an
        exception occurred during the context body, only the script's
        ``last_access`` is updated.

        The cache is then pruned via :func:`evict_old_scripts` and written to
        disk using :func:`write_script_cache`.
        """
        # If caching is disabled there is nothing to persist.
        if not self._cache:
            return False

        # Always update last_access so we record when the script was last run.
        async with _CACHE_LOCK:
            cache = await read_script_cache()
            key = self._script_key or await script_key_from(self.script_id)
            now = datetime.now(UTC)
            entry = cache.root.setdefault(key, ScriptEntryModel())
            entry.last_access = now

            # If the body completed successfully, record processed file hashes
            # and update per-file last_success for reported and skipped files.
            if exc_type is None:
                # Record hashes and per-file last_success for files we processed
                for j in sorted(self._reported, key=lambda p: fspath(p)):
                    try:
                        h = await journal_hash(j)
                    except FileNotFoundError:
                        # Missing files should simply be skipped
                        continue
                    entry.files[fspath(j)] = FileEntryModel(hash=h, last_success=now)

                # Skipped files are treated as successful as well; update their last_success
                for j in sorted(self.skipped, key=lambda p: fspath(p)):
                    files = entry.files
                    f_entry = files.get(fspath(j))
                    if isinstance(f_entry, FileEntryModel):
                        f_entry.last_success = now
                        # This should not normally happen: a skipped file without an
                        # existing cache entry. Do not create a new entry; simply skip.
            evict_old_scripts(cache)
            await write_script_cache(cache)
        return False
