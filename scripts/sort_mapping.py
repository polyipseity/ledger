#!/usr/bin/env python
"""Sort the top-level keys of a decrypted mapping file in place.

``scripts.secretsd`` passes this module to ``sops edit`` as the editor for the
temporary decrypted YAML file. It rewrites that file with keys in ascending
lexicographic order and never prints a key's value.
"""

import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import RootModel, ValidationError
from pydantic_yaml import parse_yaml_raw_as, to_yaml_str
from ruamel.yaml.error import YAMLError

"""Public symbols exported by this module."""
__all__ = ("main", "sort_text")


class _Mapping(RootModel[dict[str, str]]):
    """A flat mapping from UUID keys to string values."""


def sort_text(text: str) -> str:
    """Return ``text`` with its mapping keys in ascending order.

    Raises:
        ValidationError: When the document is not a flat string mapping.
        YAMLError: When the document is not valid YAML.
    """
    parsed = parse_yaml_raw_as(_Mapping, text)
    ordered = _Mapping({key: parsed.root[key] for key in sorted(parsed.root)})
    rendered = to_yaml_str(ordered)
    return rendered if rendered.endswith("\n") else rendered + "\n"


def _read_file(path: Path) -> str:
    """Read one UTF-8 mapping file.

    Raises:
        OSError: When the file cannot be read.
        ValueError: When the file is not UTF-8.
    """
    return path.read_text(encoding="utf-8")


def main(argv: Sequence[str]) -> int:
    """Sort the one mapping file named in ``argv`` in place and return its exit code."""
    if len(argv) != 1:
        print("usage: python -m scripts.sort_mapping <file>", file=sys.stderr)
        return 2
    path = Path(argv[0])
    try:
        text = _read_file(path)
    except (OSError, ValueError):
        print("error: cannot read mapping", file=sys.stderr)
        return 3
    try:
        sorted_text = sort_text(text)
    except (ValidationError, YAMLError):
        print("error: document is not a flat YAML string mapping", file=sys.stderr)
        return 1
    try:
        path.write_text(sorted_text, encoding="utf-8")
    except OSError:
        print("error: cannot write mapping", file=sys.stderr)
        return 3
    return 0


def __main__() -> None:
    """Run the sorter from ``sys.argv`` and exit with its code."""
    raise SystemExit(main(sys.argv[1:]))


if __name__ == "__main__":
    __main__()
