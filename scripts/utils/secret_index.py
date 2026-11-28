"""Pure helpers for reading SOPS key sets and scoring near value matches."""

from collections.abc import Mapping
from math import ceil
from typing import cast

from pydantic import BaseModel
from pydantic_yaml import parse_yaml_raw_as

"""Public symbols exported by this module."""
__all__ = (
    "flatten_code_words",
    "longest_common_substring",
    "near_matches",
    "read_keys",
)

"""Top-level section that carries the nested UUID-to-code-word mapping."""
_CODE_WORDS = "code words"

"""SOPS metadata key, which is never a UUID."""
_SOPS_METADATA = "sops"

"""Shortest needle or value considered by a near search."""
_MIN_LENGTH = 8


def flatten_code_words(document: Mapping[str, object]) -> dict[str, str]:
    """Flatten the `code words` section into a flat UUID-to-value mapping.

    An unexpected top-level key is reported by name instead of being dropped,
    since silently skipping it would lose entries during migration.
    """
    unexpected = next((key for key in document if key != _CODE_WORDS), None)
    if unexpected is not None:
        raise ValueError(f"unexpected top-level key: {unexpected}")

    raw_section = document.get(_CODE_WORDS, {})
    if not isinstance(raw_section, Mapping):
        raise TypeError(f"{_CODE_WORDS} must be a mapping")
    section = cast(Mapping[str, object], raw_section)

    flat: dict[str, str] = {}
    for key, value in section.items():
        if not isinstance(value, str):
            raise TypeError(f"non-string value for key: {key}")
        flat[key] = value
    return flat


def read_keys(text: str) -> tuple[str, ...]:
    """Return the top-level mapping keys from SOPS YAML in file order.

    Only keys are read: values and the `sops` metadata block never appear in
    the result, and a parser error propagates unchanged to the caller.
    """
    # pydantic_yaml's TypeVar is BaseModel-bound, but its parse path validates
    # through TypeAdapter, which accepts this plain container type. The casts
    # bridge that annotation gap; the call itself passes the same type object.
    document = cast(
        "dict[str, object]",
        parse_yaml_raw_as(cast("type[BaseModel]", dict[str, object]), text),
    )
    return tuple(key for key in document if key != _SOPS_METADATA)


def longest_common_substring(left: str, right: str) -> int:
    """Return the length of the longest contiguous run shared by both strings."""
    previous = [0] * (len(right) + 1)
    best = 0
    for left_char in left:
        current = [0] * (len(right) + 1)
        for index, right_char in enumerate(right, start=1):
            if left_char == right_char:
                current[index] = previous[index - 1] + 1
                best = max(best, current[index])
        previous = current
    return best


def near_matches(
    needle: str, values: Mapping[str, str], cap: int = 10
) -> tuple[tuple[tuple[str, int, int], ...], int]:
    """Score values against a needle by their longest contiguous shared run.

    Each row is `(key, floor percentage, value length)`, ordered by descending
    percentage and then key, with at most `cap` rows. The second result is the
    number of matches before the cap. Needles and values under eight characters
    are skipped; percentages use the needle's length.
    """
    if len(needle) < _MIN_LENGTH:
        return (), 0
    required = max(ceil(0.8 * len(needle)), min(6, len(needle)))

    ranked: list[tuple[int, str, int]] = []
    for key, value in values.items():
        if len(value) < _MIN_LENGTH:
            continue
        matched = longest_common_substring(needle, value)
        if matched < required:
            continue
        percentage = 100 * matched // len(needle)
        ranked.append((-percentage, key, len(value)))

    ranked.sort()
    rows = tuple((key, -negative, length) for negative, key, length in ranked[:cap])
    return rows, len(ranked)
