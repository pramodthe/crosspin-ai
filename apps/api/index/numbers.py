"""Compare sheet numbers the way drawing lists and callouts write them.

A practice often prints a stage code in front of the number on the sheet
("DD-A2011", "CD-S-301") but leaves it out of the drawing list and of the
callout bubbles ("A2011", "S-301"). Those name the same sheet. Separators
and spacing never matter ("A-101", "A101", "A 101").
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_STAGE_PREFIX = re.compile(r"^[A-Z]{2,3}$")


def number_key(number: str | None) -> str:
    """Return a sheet number's letters and digits, upper case: "DD-A 2011" -> "DDA2011"."""
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def same_sheet(a: str | None, b: str | None) -> bool:
    """Return whether two sheet numbers name the same sheet.

    They do when their letters and digits are equal, or when one is the other
    with a stage code of two or three letters in front ("DD-A2011" and
    "A2011"). A single letter in front is not a stage code but part of the
    number ("SA101" is not "A101"), and the shorter number must start with a
    letter and have at least four characters, so "2011" matches nothing.

    Args:
        a: A sheet number, e.g. "DD-A2011".
        b: Another, e.g. "A2011".

    Returns:
        True when they name the same sheet.
    """
    ka, kb = number_key(a), number_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long = sorted((ka, kb), key=len)
    if len(short) < 4 or not short[0].isalpha() or not long.endswith(short):
        return False
    return bool(_STAGE_PREFIX.match(long[: -len(short)]))


def find_sheet(number: str | None, numbers: Iterable[str]) -> str | None:
    """Return the sheet number in `numbers` that `number` names, or None.

    An exact match wins over a match through a stage code.

    Args:
        number: The number as written, e.g. "A2011" in a callout.
        numbers: The sheet numbers of the set, e.g. {"DD-A2011", "DD-A2012"}.

    Returns:
        The matching sheet number as it is in `numbers`; None when none matches.
    """
    key = number_key(number)
    candidates = list(numbers)
    for n in candidates:
        if number_key(n) == key and key:
            return n
    for n in candidates:
        if same_sheet(number, n):
            return n
    return None
