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
    (7, 6, 85),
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


def test_read_keys_returns_uuid_keys_in_file_order() -> None:
    """read_keys yields top-level UUID keys in order, not values or sops metadata."""
    assert secret_index.read_keys(_SOPS_TEXT) == (
        "11111111-1111-1111-1111-111111111111",
        "22222222-2222-2222-2222-222222222222",
    )


def test_read_keys_reports_a_parser_error_as_a_value_error() -> None:
    """Malformed YAML raises the ValueError its callers handle, message intact."""
    malformed = "a: [1, 2\n"
    # The BaseModel-bound TypeVar does not match the TypeAdapter-based runtime
    # path that accepts this plain container type, so the model argument is
    # cast to the bound without changing what the call receives.
    with pytest.raises(YAMLError) as direct:
        parse_yaml_raw_as(cast("type[BaseModel]", dict[str, object]), malformed)
    with pytest.raises(ValueError) as through:
        secret_index.read_keys(malformed)
    assert type(through.value) is ValueError, (
        "callers handle ValueError, so the parser's own type must not escape"
    )
    assert str(through.value) == str(direct.value), (
        "the message must be the parser's, not a paraphrase"
    )


def test_longest_common_substring_finds_the_contiguous_run() -> None:
    """The longest contiguous shared run between the two strings is returned."""
    assert secret_index.longest_common_substring("abcdef", "xxcdeyy") == 3


@pytest.mark.parametrize(("length", "required", "percentage"), _THRESHOLDS)
def test_near_match_threshold_at_each_length(
    length: int, required: int, percentage: int
) -> None:
    """A needle matches only once the shared run reaches its required length."""
    key = "11111111-1111-1111-1111-111111111111"
    needle = "a" * length
    below = "a" * (required - 1) + "z" * max(0, 6 - (required - 1))
    at = "a" * required + "z" * max(0, 6 - required)
    assert secret_index.near_matches(needle, {key: below}) == ((), 0)
    expected = (((key, percentage, len(at)),), 1) if length >= 6 else ((), 0)
    assert secret_index.near_matches(needle, {key: at}) == expected


def test_near_matches_accept_six_character_needle() -> None:
    """A six-character needle matches a value that holds its full run."""
    assert secret_index.near_matches(
        "abcdef", {"11111111-1111-1111-1111-111111111111": "abcdefgh"}
    ) == (
        (("11111111-1111-1111-1111-111111111111", 100, 8),),
        1,
    )


def test_near_matches_accept_seven_character_needle() -> None:
    """A seven-character needle matches on its six-character required run."""
    assert secret_index.near_matches(
        "abcdefg", {"11111111-1111-1111-1111-111111111111": "zabcdefz"}
    ) == (
        (("11111111-1111-1111-1111-111111111111", 85, 8),),
        1,
    )


def test_near_matches_reject_five_character_needle() -> None:
    """A five-character needle returns no rows even at an exact run."""
    assert secret_index.near_matches(
        "abcde", {"11111111-1111-1111-1111-111111111111": "abcdef"}
    ) == ((), 0)


def test_near_matches_skip_five_character_value() -> None:
    """A five-character value is skipped before scoring."""
    assert secret_index.near_matches(
        "abcdef", {"11111111-1111-1111-1111-111111111111": "abcde"}
    ) == ((), 0)


def test_near_matches_include_six_character_value() -> None:
    """A six-character value participates once the needle reaches the floor."""
    assert secret_index.near_matches(
        "abcdef", {"11111111-1111-1111-1111-111111111111": "abcdef"}
    ) == (
        (("11111111-1111-1111-1111-111111111111", 100, 6),),
        1,
    )


def test_near_match_percentage_floors() -> None:
    """A seven-of-eight match reports 87, never a rounded-up 88."""
    assert secret_index.near_matches(
        "abcdefgh", {"11111111-1111-1111-1111-111111111111": "abcdefgz"}
    ) == (
        (("11111111-1111-1111-1111-111111111111", 87, 8),),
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


def test_prefix_matches_returns_literal_prefix_keys_in_mapping_order() -> None:
    """Values starting with the literal needle return keys in mapping order."""
    values = {
        "33333333-3333-3333-3333-333333333333": "ENC[alpha-one]",
        "11111111-1111-1111-1111-111111111111": "ENC[alpha-two]",
        "22222222-2222-2222-2222-222222222222": "ENC[beta-alpha]",
    }
    assert secret_index.prefix_matches("ENC[alpha", values) == (
        "33333333-3333-3333-3333-333333333333",
        "11111111-1111-1111-1111-111111111111",
    )


def test_prefix_matches_accepts_four_character_needle() -> None:
    """A four-character needle participates in prefix matching."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.prefix_matches("ENC[", values) == (
        "11111111-1111-1111-1111-111111111111",
    )


def test_prefix_matches_rejects_three_character_needle() -> None:
    """A needle under four characters returns no keys."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.prefix_matches("ENC", values) == ()


def test_prefix_matches_is_literal_without_normalization() -> None:
    """A needle with a leading space or different case does not match."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.prefix_matches(" ENC[", values) == ()
    assert secret_index.prefix_matches("enc[", values) == ()


def test_suffix_matches_returns_literal_suffix_keys_in_mapping_order() -> None:
    """Values ending with the literal needle return keys in mapping order."""
    values = {
        "33333333-3333-3333-3333-333333333333": "ENC[one-value]",
        "11111111-1111-1111-1111-111111111111": "ENC[two-value]",
        "22222222-2222-2222-2222-222222222222": "value-ENC[three]",
        "44444444-4444-4444-4444-444444444444": "ENC[value]x",
    }
    assert secret_index.suffix_matches("value]", values) == (
        "33333333-3333-3333-3333-333333333333",
        "11111111-1111-1111-1111-111111111111",
    )


def test_suffix_matches_accepts_four_character_needle() -> None:
    """A four-character needle participates in suffix matching."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.suffix_matches("lue]", values) == (
        "11111111-1111-1111-1111-111111111111",
    )


def test_suffix_matches_rejects_three_character_needle() -> None:
    """A needle under four characters returns no keys."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.suffix_matches("ue]", values) == ()


def test_suffix_matches_is_literal_without_normalization() -> None:
    """A needle with trailing space or different case does not match."""
    values = {"11111111-1111-1111-1111-111111111111": "ENC[value]"}
    assert secret_index.suffix_matches("ue] ", values) == ()
    assert secret_index.suffix_matches("LUE]", values) == ()
