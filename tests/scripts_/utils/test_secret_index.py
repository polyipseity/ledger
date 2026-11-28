"""Tests for :mod:`scripts.utils.secret_index`.

Fixtures use UUID keys and ``ENC[...]`` placeholders; no confidential value is
written into this module.
"""

from typing import cast

import pytest
from pydantic import BaseModel
from pydantic_yaml import parse_yaml_raw_as
from ruamel.yaml.error import YAMLError

from scripts.utils import secret_index

"""Public symbols exported by this module (none)."""
__all__ = ()

"""SOPS-shaped fixture: UUID keys with encrypted placeholders plus metadata."""
_SOPS_TEXT = """\
11111111-1111-1111-1111-111111111111: ENC[one]
22222222-2222-2222-2222-222222222222: ENC[two]
sops:
  version: 3.9.0
  note: metadata only
"""

"""Hand-checked thresholds: needle length, required substring length, floor %."""
_THRESHOLDS: tuple[tuple[int, int, int], ...] = (
    (1, 1, 100),
    (2, 2, 100),
    (3, 3, 100),
    (4, 4, 100),
    (5, 5, 100),
    (6, 6, 100),
    (7, 7, 100),
    (8, 7, 87),
    (9, 8, 88),
    (10, 8, 80),
    (11, 9, 81),
    (12, 10, 83),
    (13, 11, 84),
    (14, 12, 85),
    (15, 12, 80),
    (16, 13, 81),
    (17, 14, 82),
    (18, 15, 83),
    (19, 16, 84),
    (20, 16, 80),
)


def test_flatten_code_words_returns_only_uuid_pairs() -> None:
    """Only the nested UUID-to-value pairs survive flattening."""
    document = {
        "code words": {
            "11111111-1111-1111-1111-111111111111": "ENC[one]",
            "22222222-2222-2222-2222-222222222222": "ENC[two]",
        }
    }
    assert secret_index.flatten_code_words(document) == {
        "11111111-1111-1111-1111-111111111111": "ENC[one]",
        "22222222-2222-2222-2222-222222222222": "ENC[two]",
    }


def test_flatten_code_words_names_an_unexpected_key() -> None:
    """An unexpected top-level key raises ValueError naming that key."""
    document = {
        "code words": {"11111111-1111-1111-1111-111111111111": "ENC[one]"},
        "surprise": "ENC[unexpected]",
    }
    with pytest.raises(ValueError, match="surprise"):
        secret_index.flatten_code_words(document)


def test_read_keys_returns_uuid_keys_in_file_order() -> None:
    """read_keys yields top-level UUID keys in order, not values or sops metadata."""
    assert secret_index.read_keys(_SOPS_TEXT) == (
        "11111111-1111-1111-1111-111111111111",
        "22222222-2222-2222-2222-222222222222",
    )


def test_read_keys_propagates_parser_error_unchanged() -> None:
    """Malformed YAML raises the parser's own exception, not a wrapper."""
    malformed = "a: [1, 2\n"
    # The BaseModel-bound TypeVar does not match the TypeAdapter-based runtime
    # path that accepts this plain container type, so the model argument is
    # cast to the bound without changing what the call receives.
    with pytest.raises(YAMLError) as direct:
        parse_yaml_raw_as(cast("type[BaseModel]", dict[str, object]), malformed)
    with pytest.raises(type(direct.value)) as through:
        secret_index.read_keys(malformed)
    assert str(through.value) == str(direct.value)


def test_longest_common_substring_finds_the_contiguous_run() -> None:
    """The longest contiguous shared run between the two strings is returned."""
    assert secret_index.longest_common_substring("abcdef", "xxcdeyy") == 3


@pytest.mark.parametrize(("length", "required", "percentage"), _THRESHOLDS)
def test_near_match_threshold_at_each_length(
    length: int, required: int, percentage: int
) -> None:
    """A needle matches only once the shared run reaches its required length."""
    needle = "a" * length
    below = "a" * (required - 1) + "z" * max(0, 8 - (required - 1))
    at = "a" * required + "z" * max(0, 8 - required)
    assert secret_index.near_matches(needle, {"key": below}) == ((), 0)
    expected = ((("key", percentage, len(at)),), 1) if length >= 8 else ((), 0)
    assert secret_index.near_matches(needle, {"key": at}) == expected


def test_near_matches_ignore_short_needles() -> None:
    """A needle under eight characters never produces a near match."""
    assert secret_index.near_matches("abcdefg", {"key": "abcdefgh"}) == ((), 0)


def test_near_matches_ignore_short_values() -> None:
    """A value under eight characters is excluded even at a full-length match."""
    assert secret_index.near_matches("abcdefgh", {"key": "abcdefg"}) == ((), 0)


def test_near_match_percentage_floors() -> None:
    """A seven-of-eight match reports 87, never a rounded-up 88."""
    assert secret_index.near_matches("abcdefgh", {"key": "abcdefgz"}) == (
        (("key", 87, 8),),
        1,
    )


def test_near_matches_sort_by_percentage_then_key() -> None:
    """Results order by descending percentage, then by key for ties."""
    values = {
        "33333333-3333-3333-3333-333333333333": "abcdefgz",
        "11111111-1111-1111-1111-111111111111": "abcdefgh",
        "22222222-2222-2222-2222-222222222222": "abcdefgy",
    }
    assert secret_index.near_matches("abcdefgh", values) == (
        (
            ("11111111-1111-1111-1111-111111111111", 100, 8),
            ("22222222-2222-2222-2222-222222222222", 87, 8),
            ("33333333-3333-3333-3333-333333333333", 87, 8),
        ),
        3,
    )


def test_near_matches_cap_at_ten() -> None:
    """At most ten rows are returned, keeping the lowest keys among ties."""
    values = {
        f"00000000-0000-0000-0000-0000000000{index:02d}": "abcdefgh"
        for index in reversed(range(12))
    }
    rows, total = secret_index.near_matches("abcdefgh", values)
    assert rows == tuple(
        (f"00000000-0000-0000-0000-0000000000{index:02d}", 100, 8)
        for index in range(10)
    )
    assert total == 12


def test_near_matches_reports_total_before_cap() -> None:
    """The matcher returns capped rows and the full match count."""
    values = {
        f"00000000-0000-0000-0000-0000000000{index:02d}": "abcdefgh"
        for index in reversed(range(12))
    }
    rows, total = secret_index.near_matches("abcdefgh", values)
    assert total == 12
    assert rows == tuple(
        (f"00000000-0000-0000-0000-0000000000{index:02d}", 100, 8)
        for index in range(10)
    )
