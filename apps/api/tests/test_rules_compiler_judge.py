from sqlmodel import Session

from rules.compiler import compile_offline, compile_rule
from rules.dsl import ProjectIndex
from rules.executor import RuleSpec
from rules.judge import JudgeVerdict, apply_guards, judge_rule_on_sheet, sheet_context
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture


def test_offline_templates():
    date = compile_offline("Every sheet shall show the date.")
    assert (date.kind, date.plan["op"], date.plan["fields"]) == (
        "lookup",
        "field_present",
        ["date"],
    )
    assert date.interpretation == "Checks that every sheet's title block has a date."
    notes = compile_offline("General notes shall include a waterproofing note for all wet areas.")
    assert notes.plan["op"] == "text_present" and "waterproofing" in notes.plan["terms"]
    state = compile_offline("The general notes must state the wind classification.")
    assert state.plan["op"] == "text_present" and "wind" in state.plan["terms"]
    judged = compile_offline("Revision clouds and the revision letter shall be updated together.")
    assert judged.kind == "judged" and judged.plan == {}


async def test_compile_rule_offline_falls_back(engine):
    compiled = await compile_rule("Every sheet shall show the date.")
    assert compiled.method == "offline" and compiled.kind == "lookup"


def _spec():
    return RuleSpec(
        rule_id=None,
        key="arch-core.wet",
        text="Wet areas carry a waterproofing note.",
        kind="judged",
    )


async def test_judged_rule_not_completed_offline(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        idx = ProjectIndex.load(s, ids["project_id"])
    outcome = await judge_rule_on_sheet(_spec(), idx, ids["a101"], None)
    assert outcome.status == "not_completed" and "offline" in outcome.detail


def test_judge_guards(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        idx = ProjectIndex.load(s, ids["project_id"])
    spec = _spec()
    # No valid element and a quote that is not on the sheet: pinned to the notes, low confidence.
    v = JudgeVerdict(
        verdict="flag",
        explanation="No waterproofing note.",
        evidence_element_ids=["nope"],
        evidence_quote="WATERPROOF ALL WET AREAS",
        confidence=0.9,
    )
    out = apply_guards(spec, idx, ids["a101"], v, "model-x")
    assert out.status == "flagged" and out.draft.confidence <= 0.3
    assert out.draft.evidence[0]["quote"] is None and out.draft.evidence[0]["element_id"] is None
    assert out.draft.evidence[0]["bbox_pt"] == [1700.0, 100.0, 2300.0, 300.0]
    # A quote that is on the sheet keeps its confidence.
    v2 = JudgeVerdict(
        verdict="flag",
        explanation="The notes say",
        evidence_quote="all dimensions  in mm",
        confidence=0.8,
    )
    out2 = apply_guards(spec, idx, ids["a101"], v2, "model-x")
    assert (
        out2.draft.confidence == 0.8 and out2.draft.evidence[0]["quote"] == "all dimensions  in mm"
    )
    # A compliance claim from the model is replaced.
    v3 = JudgeVerdict(
        verdict="flag",
        explanation="The sheet complies otherwise.",
        evidence_element_ids=[ids["d4"]],
        confidence=0.7,
    )
    out3 = apply_guards(spec, idx, ids["a101"], v3, None)
    assert "complies" not in out3.draft.body and out3.draft.evidence[0]["element_id"] == ids["d4"]
    assert (
        apply_guards(spec, idx, ids["a101"], JudgeVerdict(verdict="pass"), None).status == "passed"
    )


def test_sheet_context_quotes_drawing_text(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        idx = ProjectIndex.load(s, ids["project_id"])
    ctx = sheet_context(idx, ids["a101"])
    assert ctx["notes"][0]["quoted_text"].startswith("GENERAL NOTES")
    assert len(ctx["notes"]) == 1  # labels are left out
    assert {t["tag"] for t in ctx["tags"]} == {"W1", "W2", "D1", "D4"}
