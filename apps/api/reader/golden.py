"""Reader evaluation against hand-checked lists (R23.4).

Compares what `read_page` finds on each sample sheet with
`samples/<set>/expected/<SHEET>.yaml`: tags, schedule rows and gridlines
(plus references and title fields), and reports found, missed and extra.

Run from `apps/api`:

    uv run python -m reader.golden ../../samples/set-a
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from reader.extract import PageReading, read_page
from reader.pymupdf_backend import PyMuPdfBackend

CATEGORIES = ("tags", "schedule_rows", "gridlines", "references")


@dataclass
class CategoryScore:
    """Found, missed and extra items of one kind on one sheet."""

    found: int = 0
    missed: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)

    @property
    def expected(self) -> int:
        """How many items the hand-checked list has."""
        return self.found + len(self.missed)


@dataclass
class SheetScore:
    """The comparison for one sheet."""

    sheet: str
    status: str
    seconds: float
    categories: dict[str, CategoryScore] = field(default_factory=dict)
    attribute_errors: list[str] = field(default_factory=list)
    title_errors: list[str] = field(default_factory=list)


def _compare(expected: list[str], got: list[str]) -> CategoryScore:
    e, g = Counter(expected), Counter(got)
    found = sum((e & g).values())
    return CategoryScore(found, sorted((e - g).elements()), sorted((g - e).elements()))


def _discipline(path: Path) -> str | None:
    name = path.name.lower()
    return "structural" if "struct" in name else ("architectural" if "arch" in name else None)


def read_set(set_dir: Path) -> dict[str, tuple[PageReading, float]]:
    """Read every page of every PDF in a sample set.

    Returns:
        "<SHEET>" for revision A files and "<SHEET>-rev-B" for revision B
        files, mapped to (reading, seconds taken).
    """
    out: dict[str, tuple[PageReading, float]] = {}
    backend = PyMuPdfBackend()
    for pdf in sorted(set_dir.glob("*.pdf")):
        doc = backend.open(pdf.read_bytes())
        try:
            for page in range(doc.page_count()):
                start = time.perf_counter()
                reading = read_page(doc, page, _discipline(pdf))
                secs = time.perf_counter() - start
                number = reading.title.value("sheet_number") if reading.title else None
                key = f"{number or f'{pdf.stem}#{page}'}" + (
                    "-rev-B" if "rev-b" in pdf.name else ""
                )
                out[key] = (reading, secs)
        finally:
            doc.close()
    return out


def score_sheet(
    name: str, expected: dict, reading: PageReading | None, seconds: float
) -> SheetScore:
    """Compare one reading with its hand-checked list."""
    if reading is None:
        score = SheetScore(name, "missing", 0.0)
        for cat in CATEGORIES:
            items = expected.get(cat) or []
            labels = [r["mark"] for r in items] if cat == "schedule_rows" else list(items)
            score.categories[cat] = CategoryScore(0, labels, [])
        return score
    score = SheetScore(name, reading.status, seconds)
    score.categories["tags"] = _compare(
        expected.get("tags") or [], [e.tag for e in reading.of_type("tag")]
    )
    score.categories["gridlines"] = _compare(
        [str(g) for g in expected.get("gridlines") or []],
        [e.tag for e in reading.of_type("gridline")],
    )
    score.categories["references"] = _compare(
        expected.get("references") or [],
        [
            e.attributes["target_sheet"] if not e.attributes.get("detail_number") else e.text
            for e in reading.of_type("reference")
        ],
    )
    exp_rows = expected.get("schedule_rows") or []
    got_rows = reading.of_type("schedule_row")
    score.categories["schedule_rows"] = _compare(
        [r["mark"] for r in exp_rows], [e.tag for e in got_rows]
    )
    by_mark = {e.tag: e for e in got_rows}
    for row in exp_rows:
        got = by_mark.get(row["mark"])
        if got is None:
            continue
        for k, v in row.items():
            if k == "mark":
                continue
            gv = got.attributes.get(k)
            if str(gv) != str(v):
                score.attribute_errors.append(f"{row['mark']}.{k}: expected {v!r}, got {gv!r}")
    for k, v in (expected.get("title_fields") or {}).items():
        gv = reading.title.value(k) if reading.title else None
        if (gv or None) != (v or None):
            score.title_errors.append(f"{k}: expected {v!r}, got {gv!r}")
    return score


def score_set(set_dir: Path, include_rev_b: bool = False) -> list[SheetScore]:
    """Score every expected sheet of a sample set.

    Args:
        set_dir: e.g. samples/set-a.
        include_rev_b: Also score the revision B sheets.

    Returns:
        One score per expected sheet, in file name order.
    """
    readings = read_set(set_dir)
    scores = []
    for path in sorted((set_dir / "expected").glob("*.yaml")):
        if path.stem.endswith("-rev-B") and not include_rev_b:
            continue
        expected = yaml.safe_load(path.read_text())
        reading, secs = readings.get(path.stem, (None, 0.0))
        scores.append(score_sheet(path.stem, expected, reading, secs))
    return scores


def totals(scores: list[SheetScore]) -> dict[str, CategoryScore]:
    """Sum the category scores over sheets."""
    out = {c: CategoryScore() for c in CATEGORIES}
    for s in scores:
        for c, cs in s.categories.items():
            out[c].found += cs.found
            out[c].missed += [f"{s.sheet}:{m}" for m in cs.missed]
            out[c].extra += [f"{s.sheet}:{x}" for x in cs.extra]
    return out


def report(scores: list[SheetScore]) -> str:
    """Return a plain-text table of the scores."""
    lines = [
        f"{'sheet':<14}{'status':<12}{'secs':>6}  " + "  ".join(f"{c:<22}" for c in CATEGORIES)
    ]
    for s in scores:
        cells = []
        for c in CATEGORIES:
            cs = s.categories[c]
            cells.append(f"{cs.found}/{cs.expected} +{len(cs.extra)} extra".ljust(22))
        lines.append(f"{s.sheet:<14}{s.status:<12}{s.seconds:>6.2f}  " + "  ".join(cells))
        for c in CATEGORIES:
            cs = s.categories[c]
            if cs.missed:
                lines.append(f"    missed {c}: {', '.join(cs.missed)}")
            if cs.extra:
                lines.append(f"    extra {c}: {', '.join(cs.extra)}")
        for err in s.attribute_errors + s.title_errors:
            lines.append(f"    {err}")
    tot = totals(scores)
    lines.append("")
    for c, cs in tot.items():
        pct = 100.0 * cs.found / cs.expected if cs.expected else 100.0
        lines.append(
            f"{c:<16} found {cs.found}/{cs.expected} ({pct:.0f}%), missed {len(cs.missed)}, "
            f"extra {len(cs.extra)}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "../../samples/set-a")
    print(report(score_set(target, include_rev_b="--rev-b" in sys.argv)))
