"""Tests for :mod:`scripts.sort_mapping`."""

from os import PathLike, fspath
from pathlib import Path

import pytest
from pydantic import RootModel
from pydantic_yaml import parse_yaml_raw_as

from scripts import sort_mapping

"""Public symbols exported by this module."""
__all__ = ()


class _Mapping(RootModel[dict[str, str]]):
    """A flat string mapping for reading sorted test output."""


def test_sort_text_orders_keys_and_preserves_values() -> None:
    """Sorting changes only key order and keeps every value exact."""
    text = '33333333-3333-4333-8333-333333333333: "third"\n11111111-1111-4111-9111-111111111111: "first: with colon"\n22222222-2222-4222-8222-222222222222: "second # hash"\n'
    sorted_text = sort_mapping.sort_text(text)
    parsed = parse_yaml_raw_as(_Mapping, sorted_text).root
    assert list(parsed) == [
        "11111111-1111-4111-9111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        "33333333-3333-4333-8333-333333333333",
    ], "keys must sort ascending"
    assert parsed == {
        "11111111-1111-4111-9111-111111111111": "first: with colon",
        "22222222-2222-4222-8222-222222222222": "second # hash",
        "33333333-3333-4333-8333-333333333333": "third",
    }, "sorting must preserve every value"
    assert sorted_text.endswith("\n"), "the sorted mapping must end with a newline"


def test_main_sorts_one_file_in_place(tmp_path: PathLike[str]) -> None:
    """The editor entry point rewrites a file with its keys sorted."""
    path = Path(tmp_path) / "mappings.yml"
    path.write_text('b: "two"\na: "one"\n', encoding="utf-8")
    assert sort_mapping.main([fspath(path)]) == 0, "sorting a mapping should succeed"
    assert path.read_text(encoding="utf-8").splitlines()[0].startswith("a:"), (
        "the file must hold the smaller key first"
    )


def test_main_rejects_wrong_argument_count(capsys: pytest.CaptureFixture[str]) -> None:
    """The editor entry point requires exactly one path and exits 2 otherwise."""
    assert sort_mapping.main([]) == 2, "no path must be a usage error"
    assert sort_mapping.main(["one", "two"]) == 2, "two paths must be a usage error"
    assert "usage:" in capsys.readouterr().err, "usage errors must name the form"


def test_main_reports_an_invalid_mapping_without_echoing_it(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-mapping document returns 1 and does not leak its contents."""
    path = Path(tmp_path) / "mappings.yml"
    path.write_text("- synthetic-secret-sentinel\n", encoding="utf-8")
    assert sort_mapping.main([fspath(path)]) == 1, "a list must be refused"
    assert "synthetic-secret-sentinel" not in capsys.readouterr().err, (
        "the refusal must not echo document text"
    )


def test_main_returns_three_for_a_missing_file(
    tmp_path: PathLike[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing input file is an IO error with exit code 3."""
    path = Path(tmp_path) / "missing.yml"
    assert sort_mapping.main([fspath(path)]) == 3, "a missing file must exit 3"
    assert "cannot read mapping" in capsys.readouterr().err, (
        "the error must use the module's fixed wording"
    )
