"""Tests for :mod:`scripts.utils.files`.

These exercises test the stack-inspection-based helpers and the
`file_update_if_changed` async updater using both concrete and property-based
inputs.
"""

from collections.abc import Callable
from datetime import timedelta
from os import PathLike

import pytest
from anyio import Path, TemporaryDirectory
from hypothesis import given, settings
from hypothesis import strategies as st

from scripts.utils import files

"""Public symbols exported by this module (none)."""
__all__ = ()


def test_get_script_folder_returns_pathlike() -> None:
    """get_script_folder returns a path-like object that contains a module name."""
    p = files.get_script_folder()
    assert isinstance(Path(p).name, str) and Path(p).name


def test_get_script_folder_depth() -> None:
    """get_script_folder(depth=1) returns the parent of the caller's folder."""
    p0 = files.get_script_folder()
    p1 = files.get_script_folder(depth=1)
    assert Path(p1) == Path(p0).parent


def test_get_script_folder_negative_raises() -> None:
    """Negative depth values raise a ValueError."""
    with pytest.raises(ValueError):
        files.get_script_folder(depth=-1)


@pytest.mark.anyio
async def test_get_ledger_folder_points_to_ledger() -> None:
    """get_ledger_folder() returns an existing path named 'ledger'."""
    ledger = files.get_ledger_folder()
    assert await Path(ledger).exists()
    assert Path(ledger).name == "ledger"


def test_get_script_folder_frame_none_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """When inspect.currentframe() returns None, get_script_folder must raise ValueError."""
    monkeypatch.setattr(files, "currentframe", lambda: None)
    with pytest.raises(ValueError):
        files.get_script_folder()


def test_get_script_folder_no_caller_frame_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the caller frame is missing (f_back is None) get_script_folder raises ValueError."""

    class FakeFrame:
        """Fake frame object with no caller to simulate inspect.currentframe() returning a frame without f_back."""

        f_back = None

    monkeypatch.setattr(files, "currentframe", lambda: FakeFrame())
    with pytest.raises(ValueError):
        files.get_script_folder()


@pytest.mark.anyio
async def test_file_update_if_changed_roundtrip(tmp_path: PathLike[str]) -> None:
    """file_update_if_changed should write new content and leave unchanged files alone."""
    fp = Path(tmp_path) / "test.journal"
    await fp.write_text("original\n")

    changed = await files.file_update_if_changed(
        fp, lambda s: s.replace("original", "modified")
    )
    assert changed
    assert await fp.read_text() == "modified\n"

    not_changed = await files.file_update_if_changed(fp, lambda s: s)
    assert not not_changed
    assert await fp.read_text() == "modified\n"


def test_get_script_folder_basic() -> None:
    """get_script_folder() returns a Path and rejects negative depth."""
    p = files.get_script_folder()
    assert isinstance(p, PathLike)

    with pytest.raises(ValueError):
        files.get_script_folder(depth=-1)


def test_get_ledger_folder_contains_ledger_name() -> None:
    """get_ledger_folder() returns a Path whose last part is ``ledger``."""
    p = files.get_ledger_folder()
    assert Path(p).name == "ledger"


@pytest.mark.anyio
async def test_file_update_if_changed_true_and_false(tmp_path: PathLike[str]) -> None:
    """file_update_if_changed writes only when the updater changes the text."""
    p = Path(tmp_path) / "journal.journal"
    await p.write_text("original\n")

    res = await files.file_update_if_changed(p, lambda s: s)
    assert res is False
    assert await p.read_text() == "original\n"

    res = await files.file_update_if_changed(p, lambda s: s.replace("original", "new"))
    assert res is True
    assert await p.read_text() == "new\n"


@pytest.mark.anyio
async def test_file_update_if_changed_normalizes_trailing_newlines(
    tmp_path: PathLike[str],
) -> None:
    """The boundary must guarantee exactly one terminating newline.

    This guards against updaters (e.g. an empty body) producing files that end
    with several blank lines, and against content without a trailing newline.
    Every file written through the boundary ends with exactly one ``"\\n"``.
    """
    p = Path(tmp_path) / "journal.journal"
    await p.write_text("body\n")

    # Updater returns content with multiple trailing newlines; the boundary
    # collapses them to one, so the on-disk result matches the existing file
    # (no spurious change is written).
    changed = await files.file_update_if_changed(p, lambda s: "body\n\n\n")
    assert changed is False
    text = await p.read_text()
    assert text.endswith("\n")
    assert not text.endswith("\n\n")

    # A body that genuinely changes still collapses excess trailing newlines.
    p2 = Path(tmp_path) / "journal2.journal"
    await p2.write_text("old\n")
    changed2 = await files.file_update_if_changed(p2, lambda s: "new\n\n\n")
    assert changed2 is True
    text2 = await p2.read_text()
    assert text2 == "new\n"
    assert not text2.endswith("\n\n")

    # Content without a trailing newline gains exactly one.
    p3 = Path(tmp_path) / "journal3.journal"
    await p3.write_text("nonewline")
    changed3 = await files.file_update_if_changed(p3, lambda s: s)
    assert changed3 is True
    assert await p3.read_text() == "nonewline\n"


# Property-based tests for files
@pytest.mark.anyio
@settings(deadline=timedelta(seconds=1))  # increase deadline for async property tests
@given(st.text(max_size=200))
async def test_file_update_if_changed_with_random_text(s: str) -> None:
    """Property-based async test: file updater handles random text values using a real tempfile."""

    def normalize(t: str) -> str:
        """Normalize all newline variants (\r\n, \r) to a single LF (\n)."""
        return t.replace("\r\n", "\n").replace("\r", "\n")

    async with TemporaryDirectory() as td:
        p = Path(td) / "f.journal"
        # write without newline translation so the file contains exactly `s`
        async with await p.open("w", encoding="UTF-8", newline="") as f:
            await f.write(s)

        # The boundary reads with universal newlines, reverses, then guarantees
        # exactly one trailing newline.
        changed = await files.file_update_if_changed(p, lambda text: text[::-1])
        assert isinstance(changed, bool)
        read = normalize(s)
        expected = files._ensure_single_trailing_newline(read[::-1])
        # The changed flag reflects whether the normalized result differs from
        # the normalized input; the on-disk content matches the expected result.
        assert changed == (expected != read)
        actual = await p.read_text(encoding="UTF-8")
        assert normalize(actual) == normalize(expected)


# Property test: updater semantics
@st.composite
def text_and_updater(draw: st.DrawFn) -> tuple[str, Callable[[str], str]]:
    """Hypothesis strategy producing (text, updater) pairs for property tests."""
    s = draw(st.text(max_size=200))
    updater_choice = draw(
        st.sampled_from(["identity", "reverse", "prefix", "suffix", "shorten"])
    )
    if updater_choice == "identity":

        def _u_identity(x: str) -> str:
            """Identity updater - returns input unchanged."""
            return x

        updater = _u_identity
    elif updater_choice == "reverse":

        def _u_reverse(x: str) -> str:
            """Reverse updater - returns the reversed input string."""
            return x[::-1]

        updater = _u_reverse
    elif updater_choice == "prefix":
        prefix = draw(st.text(min_size=0, max_size=5))

        def _u_prefix(x: str, p: str = prefix) -> str:
            """Prefix updater - prepends the supplied prefix to the input."""
            return p + x

        updater = _u_prefix
    elif updater_choice == "suffix":
        suffix = draw(st.text(min_size=0, max_size=5))

        def _u_suffix(x: str, sfx: str = suffix) -> str:
            """Suffix updater - appends the supplied suffix to the input."""
            return x + sfx

        updater = _u_suffix
    else:
        a = draw(st.integers(min_value=0, max_value=5))
        b = draw(st.integers(min_value=a, max_value=a + 5))

        def shorten(x: str, a: int = a, b: int = b) -> str:
            """Shorten updater - removes the slice [a:b] from the input string."""
            if not x:
                return x
            a_clamped = min(a, len(x))
            b_clamped = min(b, len(x))
            if a_clamped > b_clamped:
                a_clamped, b_clamped = b_clamped, a_clamped
            return x[:a_clamped] + x[b_clamped:]

        updater = shorten
    return s, updater


@pytest.mark.anyio
@given(text_and_updater())
@settings(deadline=None)
async def test_file_update_if_changed_semantics(
    pair: tuple[str, Callable[[str], str]],
) -> None:
    """Property-based async test: updater semantics are preserved for random updaters.

    Uses a temporary file on-disk so the async updater runs against a
    concrete anyio.Path object and avoids mixing Hypothesis with pytest fixtures.
    """
    orig, updater = pair

    # Normalize newlines to avoid platform-specific CR/LF issues
    def normalize(t: str) -> str:
        """Normalize newlines to a single LF for cross-platform comparisons."""
        return t.replace("\r\n", "\n").replace("\r", "\n")

    async with TemporaryDirectory() as td:
        p = Path(td) / "g.journal"
        # avoid any newline conversion when seeding the file for semantics tests
        async with await p.open("w", encoding="UTF-8", newline="") as f:
            await f.write(orig)

        changed = await files.file_update_if_changed(p, updater)
        # The boundary reads with universal newlines, runs the updater, then
        # guarantees exactly one trailing newline.
        read = normalize(orig)
        expected = files._ensure_single_trailing_newline(updater(read))

        # The changed flag reflects whether the normalized result differs from
        # the normalized input; the on-disk content matches the expected result.
        assert changed == (expected != read)
        assert normalize(await p.read_text()) == normalize(expected)
