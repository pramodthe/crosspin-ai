"""Measure title block reading on a flattened set: OCR alone against OCR plus vision.

Reads every page of a PDF that has no text layer once. For each page it keeps
the title block as OCR read it, then as the vision reader left it (only
confirmed values used), and scores both against an answer key of sheet numbers
and titles taken from the set's own drawing list. Revision and scale have no
key here, so the report counts how often each is filled.

Sends one title block crop per page to the configured model (`LLM_PROVIDER`,
`VISION_MODEL` or `LLM_MODEL`), so it needs a model key and costs a little.

Usage (from apps/api):

    uv run python ../../evals/vision_titleblocks.py --pdf PATH --key KEY.json [--out OUT.json]

KEY.json: {"pages": [{"page": 1, "number": "A0000", "title": "DRAWING SCHEDULE"}, ...]}
A page whose title is null is scored on its number only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from sqlmodel import Session, select  # noqa: E402

from db import get_engine  # noqa: E402
from index.models import LlmCall  # noqa: E402
from reader.extract import read_page  # noqa: E402
from reader.pipeline import vision_client  # noqa: E402
from reader.pymupdf_backend import PyMuPdfBackend  # noqa: E402
from reader.vision import PURPOSE, VisionTitleReader  # noqa: E402


def core(number: str | None) -> str:
    """The sheet number's letters and digits without a stage prefix: "DD-A2011" -> "A2011"."""
    n = re.sub(r"[^A-Z0-9]", "", (number or "").upper())
    return re.sub(r"^(DD|CD|DA|SD|TD)(?=[A-Z]\d)", "", n)


def words(text: str | None) -> set[str]:
    """The distinct words of a text, upper case."""
    return set(re.findall(r"[A-Z0-9]+", (text or "").upper()))


def title_ok(got: str | None, want: str) -> bool:
    """A title is right when the two share at least 80 percent of their words (F1)."""
    g, w = words(got), words(want)
    if not g or not w:
        return False
    both = len(g & w)
    return 2 * both / (len(g) + len(w)) >= 0.8


def grade(value: str | None, ok: bool) -> str:
    """Return "blank", "right" or "wrong" for one value."""
    if not value:
        return "blank"
    return "right" if ok else "wrong"


def main() -> None:
    """Run the comparison and print the summary."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    key = {p["page"]: p for p in json.loads(Path(args.key).read_text())["pages"]}
    client = vision_client()
    if client.offline:
        sys.exit("No model key: set LLM_API_KEY (or ANTHROPIC_API_KEY) first.")
    vision = VisionTitleReader(client, client.settings.vision_model or None)
    doc = PyMuPdfBackend().open(Path(args.pdf).read_bytes())
    started_at = time.time()

    rows = []
    for index in range(doc.page_count()):
        seen: dict = {}

        def recording(d, page, title, texts, w, h, seen=seen):
            fields = ("sheet_number", "title", "revision", "scale")
            seen["ocr"] = {k: title.value(k) for k in fields}
            merged, warnings = vision(d, page, title, texts, w, h)
            seen["warnings"] = [x["code"] for x in warnings]
            seen["suggested"] = [
                x["message"] for x in warnings if x["code"] == "vision_unconfirmed"
            ]
            return merged, warnings

        t = time.time()
        reading = read_page(doc, index, "architectural", title_reader=recording)
        final = {k: reading.title.value(k) for k in ("sheet_number", "title", "revision", "scale")}
        want = key.get(index + 1, {})
        row = {"page": index + 1, "seconds": round(time.time() - t, 1), "key": want}
        for name, got in (("ocr", seen.get("ocr", {})), ("vision", final)):
            number_ok = core(got.get("sheet_number")) == core(want.get("number"))
            row[name] = {
                **got,
                "number_grade": grade(got.get("sheet_number"), number_ok),
                "title_grade": grade(got.get("title"), title_ok(got.get("title"), want["title"]))
                if want.get("title")
                else "unscored",
            }
        row["warnings"] = seen.get("warnings", [])
        row["suggested"] = seen.get("suggested", [])
        rows.append(row)
        print(
            f"{index + 1:2} ocr={str(row['ocr'].get('sheet_number')):11} "
            f"vision={str(final.get('sheet_number')):11} key={want.get('number')} "
            f"[{row['ocr']['number_grade']}->{row['vision']['number_grade']}] "
            f"{','.join(row['warnings'])}",
            flush=True,
        )

    def tally(name: str, grade_key: str) -> dict:
        out = {"right": 0, "wrong": 0, "blank": 0}
        for r in rows:
            g = r[name][grade_key]
            if g in out:
                out[g] += 1
        return out

    with Session(get_engine()) as s:
        calls = s.exec(
            select(LlmCall).where(
                LlmCall.purpose == PURPOSE,
                LlmCall.created_at >= _utc(started_at),
            )
        ).all()
    summary = {
        "pages": len(rows),
        "sheet_number": {
            "ocr": tally("ocr", "number_grade"),
            "vision": tally("vision", "number_grade"),
        },
        "title": {"ocr": tally("ocr", "title_grade"), "vision": tally("vision", "title_grade")},
        "revision_filled": {
            n: sum(1 for r in rows if r[n].get("revision")) for n in ("ocr", "vision")
        },
        "scale_filled": {n: sum(1 for r in rows if r[n].get("scale")) for n in ("ocr", "vision")},
        "suggestions": sum(1 for r in rows if "vision_unconfirmed" in r["warnings"]),
        "not_completed": sum(1 for r in rows if "vision_not_completed" in r["warnings"]),
        "model_calls": len(calls),
        "model_calls_ok": sum(1 for c in calls if c.status == "ok"),
        "models": sorted({c.model_served for c in calls if c.model_served}),
        "input_tokens": sum(c.input_tokens for c in calls),
        "output_tokens": sum(c.output_tokens for c in calls),
        "median_latency_ms": (
            sorted(c.latency_ms for c in calls)[len(calls) // 2] if calls else None
        ),
        "seconds": round(time.time() - started_at),
    }
    print(json.dumps(summary, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "pages": rows}, indent=2))


def _utc(ts: float):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC)


if __name__ == "__main__":
    main()
