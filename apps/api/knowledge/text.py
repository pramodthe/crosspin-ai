"""Small text helpers shared by the knowledge base: words, identifiers, snippets.

Everything here is plain string work with no model and no database:

    words("General notes shall include waterproofing")  # ["general", "note", ...]
    identifiers("Is W3 on A-501?")                      # ["W3", "A-501"]
    snippet(long_text, "waterproofing wet areas")       # about 400 characters

Used by the hash embedding (`knowledge.embeddings`), the keyword side of the
search on SQLite (`knowledge.search`) and the chunkers (`knowledge.indexing`).
"""

from __future__ import annotations

import hashlib
import json
import re

# Words that carry no meaning for a search. Kept short on purpose: drawing
# words such as "all", "no" or "not" matter ("no revision"), so they stay.
STOP_WORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with",
        "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these",
        "those", "as", "from", "do", "does", "did", "we", "our", "us", "i", "you", "your",
        "what", "which", "who", "how", "where", "when", "why", "have", "has", "had", "say",
        "says", "about", "there", "any", "me", "my", "can", "could", "would", "should",
        "tell", "show", "s", "t",
    }
)  # fmt: skip

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*")
# A tag such as W3, D12 or L3A, and a sheet number such as A-501 or S-101.
_TAG_RE = re.compile(r"(?<![\w/-])([A-Za-z]{1,2})(\d{1,3}[A-Za-z]?)(?![\w-])")
_SHEET_RE = re.compile(r"(?<![\w/])([A-Za-z]{1,2})-(\d{2,4})(?![\w-])")
SNIPPET_CHARS = 400


def stem(word: str) -> str:
    """Return a crude stem of a lower-case word, e.g. "lintels" -> "lintel".

    A plural "s" comes off words as short as "rows" and "tags"; the longer
    endings ("ing", "ed", "es") only when four letters are left. Words with
    a digit ("w3", "1200") are returned unchanged.
    """
    if any(ch.isdigit() for ch in word):
        return word
    for suffix in ("ing", "ed", "es", "s"):
        least = 3 if suffix == "s" else 4
        if word.endswith(suffix) and len(word) - len(suffix) >= least:
            return word[: -len(suffix)]
    return word


def words(text: str) -> list[str]:
    """Return the meaningful words of a text, lower case and stemmed, in order.

    Hyphenated and slashed tokens are kept whole and also split, so "A-501"
    gives "a-501" and "501", and "5/A-301" gives "5/a-301", "a-301" and
    "301". Stop words and single letters are dropped.

    Args:
        text: Any text, e.g. "ALL LINTELS HOT-DIP GALVANISED".

    Returns:
        e.g. ["all", "lintel", "hot-dip", "hot", "dip", "galvanis"]. Empty
        if the text has no meaningful word.
    """
    out: list[str] = []
    for match in _WORD_RE.finditer(text or ""):
        token = match.group(0).lower()
        parts = [token]
        if "/" in token:
            parts += token.split("/")
        for piece in list(parts):
            if "-" in piece:
                parts += piece.split("-")
        for piece in dict.fromkeys(parts):
            if piece in STOP_WORDS or (len(piece) == 1 and not piece.isdigit()):
                continue
            out.append(stem(piece))
    return out


def identifiers(text: str) -> list[str]:
    """Return the tags and sheet numbers a text names, upper case, without repeats.

    Args:
        text: e.g. "Is w3 scheduled on A-501?".

    Returns:
        e.g. ["A-501", "W3"]: sheet numbers first, then tags, each in the
        order found. Empty if the text names none.
    """
    sheets = [f"{m.group(1).upper()}-{m.group(2)}" for m in _SHEET_RE.finditer(text or "")]
    tags = [f"{m.group(1).upper()}{m.group(2).upper()}" for m in _TAG_RE.finditer(text or "")]
    return list(dict.fromkeys(sheets + tags))


def mentions(text: str, identifier: str) -> bool:
    """Return whether a text names an identifier exactly, e.g. "W3" but not "W30".

    Args:
        text: The text to look in; case does not matter.
        identifier: A tag or sheet number, e.g. "W3" or "A-501".

    Returns:
        True when the identifier appears as a whole token.
    """
    pattern = r"(?<![\w-])" + re.escape(identifier) + r"(?![\w-])"
    return re.search(pattern, text or "", re.IGNORECASE) is not None


def snippet(text: str, query: str = "", limit: int = SNIPPET_CHARS) -> str:
    """Return a short piece of a text for a search result.

    A text within the limit comes back whole. A longer one is cut to a
    window of about `limit` characters around the first word it shares with
    the query (or its start when it shares none), on word boundaries, with
    "..." where text was left out.

    Args:
        text: The chunk's full text.
        query: What was searched for, e.g. "waterproofing wet areas".
        limit: The most characters to return, e.g. 400.

    Returns:
        The snippet. Empty if the text is empty.
    """
    flat = " ".join((text or "").split())
    if len(flat) <= limit:
        return flat
    wanted = set(words(query))
    start = 0
    if wanted:
        for match in _WORD_RE.finditer(flat):
            if wanted & set(words(match.group(0))):
                start = max(0, match.start() - limit // 4)
                break
    start = min(start, len(flat) - limit)
    if start > 0:
        space = flat.find(" ", start)
        start = space + 1 if 0 <= space < start + 40 else start
    piece = flat[start : start + limit]
    if start + limit < len(flat):
        cut = piece.rfind(" ")
        piece = (piece[:cut] if cut > limit // 2 else piece).rstrip(" ,;:") + " ..."
    return ("... " if start > 0 else "") + piece


def content_hash(*parts: object) -> str:
    """Return a stable 40-character digest of some values, e.g. a chunk's text and meta.

    Args:
        *parts: Strings, numbers, lists or dicts (dict key order does not matter).

    Returns:
        A SHA-1 hex digest; equal inputs always give the same digest.
    """
    blob = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def and_list(items: list[str]) -> str:
    """Join names for a sentence, e.g. ["A-101", "A-201"] -> "A-101 and A-201"."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
