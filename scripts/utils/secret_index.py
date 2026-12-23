"""Pure helpers for reading SOPS key sets and scoring value matches."""

from collections.abc import Mapping
from math import ceil
from typing import cast

from pydantic import BaseModel
from pydantic_yaml import parse_yaml_raw_as
from ruamel.yaml.error import YAMLError

"""Public symbols exported by this module."""
__all__ = (
    "longest_common_substring",
    "near_matches",
    "prefix_matches",
    "read_keys",
    "suffix_matches",
)

"""SOPS metadata key, which is never a UUID."""
_SOPS_METADATA = "sops"

"""Shortest needle or value considered by a near search (six characters)."""
_MIN_LENGTH = 6

"""Shortest needle accepted by prefix and suffix matching (four characters)."""
_MIN_EDGE_LENGTH = 4


def read_keys(text: str) -> tuple[str, ...]:
    """Return the top-level mapping keys from SOPS YAML in file order.

    Only keys are read: values and the `sops` metadata block never appear in
    the result. Text that does not parse raises `ValueError`, the same type a
    document of the wrong shape already raises, so a caller handles both with
    one handler instead of the YAML library's exception types.
    """
    # pydantic_yaml's TypeVar is BaseModel-bound, but its parse path validates
    # through TypeAdapter, which accepts this plain container type. The casts
    # bridge that annotation gap; the call itself passes the same type object.
    try:
        document = cast(
            "dict[str, object]",
            parse_yaml_raw_as(cast("type[BaseModel]", dict[str, object]), text),
        )
    except YAMLError as exc:
        raise ValueError(str(exc)) from exc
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
    number of matches before the cap. Needles and values under six characters
    are skipped; percentages use the needle's length.
    """
    if len(needle) < _MIN_LENGTH:
        return (), 0
    required = max(ceil(0.8 * len(needle)), min(_MIN_LENGTH, len(needle)))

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


def prefix_matches(needle: str, values: Mapping[str, str]) -> tuple[str, ...]:
    """Return keys whose values start with the literal needle, in mapping order.

    Matching is exact: no trimming, mask stripping, case folding, or other
    normalization. A needle shorter than four characters returns no keys.
    """
    if len(needle) < _MIN_EDGE_LENGTH:
        return ()
    return tuple(key for key, value in values.items() if value.startswith(needle))


def suffix_matches(needle: str, values: Mapping[str, str]) -> tuple[str, ...]:
    """Return keys whose values end with the literal needle, in mapping order.

    Matching is exact: no trimming, mask stripping, case folding, or other
    normalization. A needle shorter than four characters returns no keys.
    """
    if len(needle) < _MIN_EDGE_LENGTH:
        return ()
    return tuple(key for key, value in values.items() if value.endswith(needle))
