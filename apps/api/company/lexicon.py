"""Names for the company context graph: merge keys, standard references, a small lexicon.

`entity_key(type, name)` is the normalised name entities are merged by: lower
case, spacing collapsed, edge punctuation and a trailing qualifier in brackets
dropped ("Northgate Windows (made-up)" -> "northgate windows"); a standard
also loses its edition year ("AS 1288-2021" -> "as 1288"), a detail or product
is known by its leading code ("TD-14 Lintel over opening" -> "td-14"), and an
element type, material or discipline loses its plural ("Windows" -> "window").

`find_standards(text)` finds standard references by pattern: AS, NZS,
AS/NZS, ISO, EN and BS numbers, the NCC (with year and volume when given) and
the BCA. `find_terms(text, LEXICON)` finds element types, materials and
disciplines from a small fixed word list. Both return what the text says,
with its position, so the caller can quote it.

The lexicon is deliberately small and Australian-construction specific; the
AI extraction finds what it misses.
"""

from __future__ import annotations

import re

from company.ingest import normalise

# Canonical name -> pattern (case-insensitive, whole words).
ELEMENT_TYPES: dict[str, str] = {
    "Window": r"windows?",
    "Door": r"doors?",
    "Lintel": r"lintels?",
    "Stair": r"stairs?|stairways?|staircases?",
    "Balustrade": r"balustrades?",
    "Handrail": r"handrails?",
    "Wet area": r"wet[- ]areas?",
    "Roof": r"roofs?",
    "Wall": r"walls?",
    "Slab": r"slabs?",
    "Footing": r"footings?",
    "Beam": r"beams?",
    "Ceiling": r"ceilings?",
    "Skylight": r"skylights?",
    "Ramp": r"ramps?",
    "Deck": r"decks?|decking",
}
MATERIALS: dict[str, str] = {
    "Timber": r"timber|hardwood|softwood|treated pine|lvl",
    "Steel": r"steel",
    "Concrete": r"concrete",
    "Glass": r"glass|glazing|glazed",
    "Aluminium": r"aluminium|aluminum",
    "Masonry": r"masonry|bricks?|brickwork|blockwork",
    "Plasterboard": r"plasterboard",
    "Waterproofing membrane": r"waterproofing(?: membranes?)?|membranes?",
    "Fibre cement": r"fib(?:re|er)[- ]cement",
    "Insulation": r"insulation",
    "Sealant": r"sealants?",
}
DISCIPLINES: dict[str, str] = {
    "Architecture": r"architect(?:ure|ural|s)?",
    "Structure": r"structural(?: engineer(?:ing|s)?)?|structure",
    "Hydraulics": r"hydraulics?|plumbing",
    "Mechanical": r"mechanical",
    "Electrical": r"electrical",
    "Civil": r"civil",
    "Landscape": r"landscap(?:e|ing)",
    "Fire": r"fire (?:engineer(?:ing)?|services?)",
    "Certification": r"certifier|building surveyor",
}

_COMPILED: dict[int, list[tuple[str, re.Pattern]]] = {}

_STANDARD_RE = re.compile(
    r"\b(?:"
    r"(?:AS/NZS|AS|NZS|ISO|EN|BS)\s?\d{3,5}(?:\.\d{1,3})*(?:\s?[-:–]\s?(?:19|20)\d{2})?"
    r"|NCC(?:\s+(?:19|20)\d{2})?(?:\s+(?:Volume|Vol\.?)\s+(?:One|Two|Three|[123]))?"
    r"|BCA"
    r")\b"
)
_EDITION_RE = re.compile(r"\s*[-:–]\s*(?:19|20)\d{2}$|\s+\((?:19|20)\d{2}\)$")
_CODE_GAP_RE = re.compile(r"^(as/nzs|as|nzs|iso|en|bs)\s*(?=\d)")
_EDGE = " \t.,;:-–—'\"()[]{}*_#"
_QUALIFIER_RE = re.compile(r"\s*\([^()]*\)$")
_CODE_RE = re.compile(r"^([a-z]{1,4}-?\d{1,4}[a-z]?)(?:\s|$)")


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def entity_key(type_: str, name: str) -> str:
    """Return the key entities are merged by: the name normalised for comparison.

    Args:
        type_: The entity type, e.g. "standard".
        name: The name as found, e.g. "AS 1288-2021" or "Windows".

    Returns:
        The key, e.g. "as 1288", "td-14" or "window"; at most 200
        characters. Empty when the name has no letters or digits.
    """
    raw = normalise(name).lower().strip(" \t.,;:*_#")
    # A trailing qualifier in brackets is not part of the name:
    # "Northgate Windows (made-up)" and "Northgate Windows" are one supplier.
    bare = _QUALIFIER_RE.sub("", raw).strip(_EDGE)
    key = bare if re.search(r"[a-z0-9]", bare) else raw.strip(_EDGE)
    if type_ in ("detail", "product"):
        # A detail or schedule type is known by its code: "TD-14 Lintel over ..." is "td-14".
        code = _CODE_RE.match(key)
        if code:
            key = code.group(1)
    if type_ == "standard":
        key = _CODE_GAP_RE.sub(r"\1 ", key)
        key = _EDITION_RE.sub("", key).strip(_EDGE)
    elif type_ in ("element_type", "material", "discipline"):
        words = key.split(" ")
        key = " ".join([*words[:-1], _singular(words[-1])])
    if not re.search(r"[a-z0-9]", key):
        return ""
    return key[:200]


def clean_name(name: str) -> str:
    """Return a name fit to show: spacing collapsed, edge punctuation dropped, ≤ 200 chars."""
    text = normalise(name).strip(_EDGE.replace("(", "").replace(")", "")).strip()
    text = re.sub(r"^\*\*|\*\*$", "", text).strip()
    return text[:200]


def standard_name(found: str) -> str:
    """Return a standard reference as it should read, e.g. "AS1288" -> "AS 1288"."""
    text = normalise(found)
    return re.sub(r"^(AS/NZS|AS|NZS|ISO|EN|BS)(?=\d)", r"\1 ", text)


def find_standards(text: str) -> list[tuple[str, int]]:
    """Find standard references in a line of text.

    Args:
        text: e.g. "Glazing shall comply with AS 1288-2021 and NCC 2022 Volume Two."

    Returns:
        [(reference as written, start position), ...] in reading order, e.g.
        [("AS 1288-2021", 26), ("NCC 2022 Volume Two", 43)]. Empty if none.
    """
    return [(m.group(0), m.start()) for m in _STANDARD_RE.finditer(text or "")]


def find_terms(text: str, lexicon: dict[str, str]) -> list[str]:
    """Find lexicon words in a line of text.

    Args:
        text: e.g. "Every window and door tag must have a schedule row."
        lexicon: `ELEMENT_TYPES`, `MATERIALS` or `DISCIPLINES`.

    Returns:
        The canonical names found, each once, in lexicon order, e.g.
        ["Window", "Door"]. Empty if none.
    """
    compiled = _COMPILED.get(id(lexicon))
    if compiled is None:
        compiled = [
            (name, re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE))
            for name, pattern in lexicon.items()
        ]
        _COMPILED[id(lexicon)] = compiled
    return [name for name, pattern in compiled if pattern.search(text or "")]


def match_term(value: str, lexicon: dict[str, str]) -> str | None:
    """Return the canonical name of a cell value that is a lexicon word, e.g. "Windows".

    Args:
        value: A short value, e.g. a spreadsheet cell "Window".
        lexicon: `ELEMENT_TYPES`, `MATERIALS` or `DISCIPLINES`.

    Returns:
        The first canonical name the value contains; None if none.
    """
    found = find_terms(value, lexicon)
    return found[0] if found else None
