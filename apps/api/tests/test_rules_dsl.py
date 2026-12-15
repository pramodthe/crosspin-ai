import pytest
from pydantic import ValidationError
from sqlmodel import Session

from rules.dsl import ProjectIndex, describe_plan, parse_plan, run_plan, text_has_terms
from rules.executor import scope_revisions
from tests import g_support
from tests.g_support import Builder, mini_set

engine = g_support.engine  # the shared temp-database fixture


def _load(eng, ids):
    with Session(eng) as s:
        return ProjectIndex.load(s, ids["project_id"])


def _flag_marks(result):
    return sorted(
        (
            f.values.get("tag")
            or f.values.get("mark")
            or f.values.get("field")
            or f.values.get("reference")
        )
        for f in result.flags
    )


def test_every_has_link_flags_untagged_rows_only(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    plan = {
        "op": "every_has_link",
        "select": {"type": "tag", "tag_kind": ["window", "door"]},
        "link": "scheduled_by",
    }
    res = run_plan(plan, idx, [ids["a101"], ids["a201"], ids["a501"]])
    assert _flag_marks(res) == ["D4", "W6"]
    assert res.statuses[ids["a101"]] == "flagged"
    # A-501's only tag is printed inside the schedule table, so nothing applies there.
    assert res.statuses[ids["a501"]] == "not_applicable"
    d4 = next(f for f in res.flags if f.values["tag"] == "D4")
    assert d4.elements[0].id == ids["d4"]
    assert "A-501" in d4.values["schedule_sheets"]


def test_every_row_has_tag_ignores_marks_inside_tables(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    res = run_plan(
        {"op": "every_row_has_tag", "schedule_kind": ["window", "door"]},
        idx,
        [ids["a101"], ids["a501"]],
    )
    assert _flag_marks(res) == ["W5"]
    assert res.statuses == {ids["a101"]: "not_applicable", ids["a501"]: "flagged"}


def test_reference_resolves(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    res = run_plan({"op": "reference_resolves"}, idx, [ids["a101"], ids["a201"]])
    assert [f.values["reference"] for f in res.flags] == ["5/A-301"]
    assert res.statuses == {ids["a101"]: "passed", ids["a201"]: "flagged"}


def test_linked_values_equal_uses_tolerance(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    plan = {
        "op": "linked_values_equal",
        "select": {"type": "tag", "tag_kind": ["window", "door"]},
        "left": {
            "link": "dimension_of",
            "direction": "in",
            "attribute": "value_mm",
            "label": "dimension",
        },
        "right": {
            "link": "scheduled_by",
            "direction": "out",
            "attribute": "width_mm",
            "label": "scheduled width",
        },
        "tolerance": 10,
    }
    res = run_plan(plan, idx, [ids["a101"]])
    assert len(res.flags) == 1
    f = res.flags[0]
    assert (f.values["tag"], f.values["left_value"], f.values["right_value"]) == (
        "W2",
        "1500",
        "900",
    )
    assert {e.type for e in f.elements} == {"dimension", "schedule_row", "tag"}
    # A wider tolerance passes it.
    plan["tolerance"] = 700
    assert run_plan(plan, idx, [ids["a101"]]).flags == []


def test_field_present_one_flag_per_missing_field(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    scope = [ids[k] for k in ("a101", "a201", "a501", "s101", "s501")]
    res = run_plan({"op": "field_present", "fields": ["revision", "scale", "date"]}, idx, scope)
    got = sorted((idx.sheet_number(f.revision_id), f.values["field"]) for f in res.flags)
    assert got == [("A-201", "revision"), ("A-501", "date"), ("S-101", "scale")]
    assert all(f.region_pt and f.discriminator for f in res.flags)
    # The contract's single-field form is accepted too.
    assert parse_plan({"op": "field_present", "field": "date"}).fields == ["date"]


def test_sheet_list_matches(engine):
    with Session(engine) as s:
        b = Builder(s)
        a1 = b.sheet("A-001", "architectural")
        b.sheet("A-101", "architectural")
        b.el(a1, "sheet_list_entry", [100, 100, 300, 120], sheet_number="A-001")
        b.el(a1, "sheet_list_entry", [100, 130, 300, 150], sheet_number="A-999")
        s.commit()
        idx = ProjectIndex.load(s, b.pid)
        res = run_plan({"op": "sheet_list_matches"}, idx, list(idx.sheets))
    problems = sorted(f.values["problem"] for f in res.flags)
    assert problems == [
        "does not list A-101, which is in the set",
        "lists A-999, which is not in the set",
    ]


def test_sheet_list_matches_skipped_without_list(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    res = run_plan({"op": "sheet_list_matches"}, idx, [ids["a101"]])
    assert res.flags == [] and res.statuses == {ids["a101"]: "not_applicable"}


def test_text_present_uses_note_blocks_and_stems(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    plan = {"op": "text_present", "pattern": "a waterproofing note for all wet areas"}
    res = run_plan(plan, idx, [ids["a101"], ids["a201"]])
    assert [idx.sheet_number(f.revision_id) for f in res.flags] == ["A-101"]
    # A-201 only has a label ("NORTH ELEVATION"), not a notes block.
    assert res.statuses[ids["a201"]] == "not_applicable"
    assert text_has_terms("ALL WET AREAS TO BE WATERPROOFED", ["waterproofing", "wet", "areas"])
    assert not text_has_terms("ALL DIMENSIONS IN MM", ["waterproofing"])


def test_invalid_plan_is_rejected():
    with pytest.raises(ValidationError):
        parse_plan({"op": "delete_everything"})
    with pytest.raises(ValidationError):
        parse_plan({"op": "field_present"})


def test_describe_plan_is_plain_words():
    assert (
        describe_plan({"op": "field_present", "field": "date"})
        == "Checks that every sheet's title block has a date."
    )


def test_scope_revisions_rule_scope_overrides_agent(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    idx = _load(engine, ids)
    arch_only = scope_revisions(idx, {}, ["architectural"], {})
    both = scope_revisions(
        idx, {"disciplines": ["architectural", "structural"]}, ["architectural"], {}
    )
    with_notes = scope_revisions(
        idx, {"disciplines": ["architectural"], "sheets_with": ["note"]}, [], {}
    )
    narrowed = scope_revisions(idx, {}, [], {"sheet_numbers": ["a-101"]})
    assert [idx.sheet_number(r) for r in arch_only] == ["A-101", "A-201", "A-501"]
    assert len(both) == 5
    assert [idx.sheet_number(r) for r in with_notes] == ["A-101"]
    assert narrowed == [ids["a101"]]


def test_text_present_heading_limits_to_named_notes_block(engine):
    with Session(engine) as s:
        b = Builder(s)
        a1 = b.sheet("A-101", "architectural")
        a2 = b.sheet("A-501", "architectural")
        b.el(
            a1,
            "note",
            [10, 10, 200, 100],
            text="GENERAL NOTES\n1. MM.",
            kind="notes",
            heading="GENERAL NOTES",
        )
        b.el(
            a2,
            "note",
            [10, 10, 200, 100],
            text="SCHEDULE NOTES\n1. MM.",
            kind="notes",
            heading="SCHEDULE NOTES",
        )
        s.commit()
        idx = ProjectIndex.load(s, b.pid)
    plan = {"op": "text_present", "terms": ["waterproofing"], "heading": "general"}
    res = run_plan(plan, idx, [a1, a2])
    assert [idx.sheet_number(f.revision_id) for f in res.flags] == ["A-101"]
    assert res.statuses[a2] == "not_applicable"


def test_rule_file_with_bad_plan_is_refused(tmp_path):
    from rules.seed import RuleFileError, load_rule_files

    (tmp_path / "bad.yaml").write_text(
        "key: bad\nname: Bad\nagent: architecture\nrules:\n"
        "  - id: bad.one\n    text: Something to check\n    plan: {op: no_such_primitive}\n"
    )
    with pytest.raises(RuleFileError, match="rules/bad.yaml"):
        load_rule_files(tmp_path)


def test_tags_are_not_flagged_when_the_set_has_no_schedule_of_their_kind(engine):
    """A scanned or design-stage set with no door schedule: nothing to check against."""
    with Session(engine) as s:
        b = Builder(s)
        plan_rev = b.sheet("A-101", "architectural")
        b.el(plan_rev, "tag", [100, 100, 120, 120], tag="D1", tag_kind="door")
        b.el(plan_rev, "tag", [200, 100, 220, 120], tag="D2", tag_kind="door")
        s.commit()
        pid = b.pid
    with Session(engine) as s:
        idx = ProjectIndex.load(s, pid)
    plan = {
        "op": "every_has_link",
        "select": {"type": "tag", "tag_kind": ["window", "door"]},
        "link": "scheduled_by",
    }
    res = run_plan(plan, idx, [plan_rev])
    assert res.flags == []
    assert res.statuses[plan_rev] == "not_applicable"
    assert "no schedule anywhere in the set" in describe_plan(parse_plan(plan))


def test_sheets_not_drawn_to_scale_need_no_scale(engine):
    with Session(engine) as s:
        b = Builder(s)
        revs = {}
        for number, title in [
            ("A-6600", "AXONOMETRIC - BUILDING SEC. J"),
            ("A-6604", "RENDERS PRIMARY SCHOOL"),
            ("A-8301", "EXTERNAL FINISHES PALLETTE"),
            ("A-0000", "DRAWING SCHEDULE"),
            ("A-2000", "GROUND FLOOR PLAN"),
        ]:
            revs[number] = b.sheet(number, "architectural", scale=None)
            b.title(revs[number], sheet_number=number, title=title, scale=None)
        s.commit()
        pid = b.pid
    with Session(engine) as s:
        idx = ProjectIndex.load(s, pid)
    res = run_plan({"op": "field_present", "fields": ["scale"]}, idx, list(revs.values()))
    assert [idx.sheet_number(f.revision_id) for f in res.flags] == ["A-2000"]


def test_a_judged_issue_title_is_short():
    from rules.executor import RuleSpec
    from rules.judge import judged_title

    long_text = (
        "Wet areas carry a waterproofing note. Wet areas are bathrooms, ensuites, "
        "showers, toilets and laundries."
    )
    plain = RuleSpec(rule_id="r", key="k", text=long_text, kind="judged", finding_template={})
    assert judged_title(plain, "A-101") == "A-101: Wet areas carry a waterproofing note"
    titled = RuleSpec(
        rule_id="r",
        key="k",
        text=long_text,
        kind="judged",
        finding_template={"title": "{sheet}: wet area with no waterproofing note"},
    )
    assert judged_title(titled, "A-101") == "A-101: wet area with no waterproofing note"


def test_an_issue_on_an_unconfirmed_ai_reading_is_not_fully_sure(engine):
    from rules.executor import RuleSpec, execute_lookup

    with Session(engine) as s:
        b = Builder(s)
        rev = b.sheet("DD-A2010", "architectural")
        ai = b.el(rev, "reference", [856, 284, 876, 304], text="1/A3101",
                  detail_number="1", target_sheet="A3101", style="bubble",
                  source="vision", confirmed=False)
        ai.confidence = 0.6
        b.el(rev, "reference", [900, 284, 920, 304], text="2/A9999",
             detail_number="2", target_sheet="A9999", style="bubble")
        b.el(rev, "reference", [950, 284, 970, 304], text="3/A2010",
             detail_number="3", target_sheet="A2010", style="bubble")
        s.commit()
        pid = b.pid
    with Session(engine) as s:
        idx = ProjectIndex.load(s, pid)
    rule = RuleSpec(rule_id="r", key="arch-core.reference-resolves", text="t", kind="lookup",
                    plan={"op": "reference_resolves"},
                    finding_template={"title": "{reference}", "body": "{sheet}"})
    _, drafts = execute_lookup(rule, idx, [rev])
    by_title = {d.title: d.confidence for d in drafts}
    # "3/A2010" names DD-A2010 through the stage code, so it is not flagged.
    assert by_title == {"1/A3101": 0.6, "2/A9999": 1.0}


def test_callouts_to_one_missing_sheet_are_one_flag_on_every_sheet(engine):
    with Session(engine) as s:
        b = Builder(s)
        k_ground = b.sheet("DD-A2010", "architectural")
        k_level1 = b.sheet("DD-A2011", "architectural")
        elevation = b.sheet("DD-A3010", "architectural")
        for rev in (k_ground, k_level1):
            b.el(rev, "reference", [10, 10, 30, 30], text="1/A3101",
                 detail_number="1", target_sheet="A3101", style="bubble")
            b.el(rev, "reference", [50, 10, 70, 30], text="2/A3101",
                 detail_number="2", target_sheet="A3101", style="bubble")
        b.el(k_ground, "reference", [90, 10, 110, 30], text="1/A3010",
             detail_number="1", target_sheet="A3010", style="bubble")
        s.commit()
        pid = b.pid
    with Session(engine) as s:
        idx = ProjectIndex.load(s, pid)
    res = run_plan({"op": "reference_resolves"}, idx, [k_ground, k_level1, elevation])
    (flag,) = res.flags
    assert flag.values["target_sheet"] == "A3101"
    assert flag.values["reference"] == "1/A3101, 2/A3101"
    assert flag.values["sheet"] == "DD-A2010, DD-A2011" and flag.values["callout_count"] == 4
    assert len(flag.elements) == 4
    assert res.statuses == {k_ground: "flagged", k_level1: "flagged", elevation: "not_applicable"}


def test_a_drawing_list_read_against_one_package_is_one_issue_not_dozens(engine):
    with Session(engine) as s:
        b = Builder(s)
        cover = b.sheet("DD-A0000", "architectural")
        b.sheet("DD-A2010", "architectural")
        b.sheet("DD-A2060", "architectural")  # in the set, not on the list
        for i, number in enumerate(["A0000", "A2010"] + [f"A30{n:02d}" for n in range(15)]):
            b.el(cover, "sheet_list_entry", [100, 100 + i * 12, 300, 110 + i * 12],
                 sheet_number=number)
        s.commit()
        pid = b.pid
    with Session(engine) as s:
        idx = ProjectIndex.load(s, pid)
    res = run_plan({"op": "sheet_list_matches"}, idx, [cover])
    listed, unlisted = sorted(res.flags, key=lambda f: f.discriminator)
    assert listed.discriminator == "in-set-not-listed"
    assert listed.values["problem"] == "does not list DD-A2060, which is in the set"
    assert unlisted.values["problem"].startswith("lists 15 sheets that are not in the set: A3000")
    assert unlisted.values["problem"].endswith("and 3 more")
    assert len(unlisted.elements) == 15, "pinned on every row it is about"
