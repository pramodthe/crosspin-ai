from rules.compiler import _lookup
from rules.dsl import scope_for_plan, template_for_plan

DIMENSION_PLAN = {
    "op": "every_has_link",
    "select": {"type": "tag", "tag_kind": ["window", "door"]},
    "link": "dimension_of",
    "direction": "in",
}


def test_schedule_link_keeps_schedule_wording():
    plan = {"op": "every_has_link", "select": {"type": "tag"}, "link": "scheduled_by"}
    assert template_for_plan(plan)["title"] == "{tag} has no schedule row"
    assert scope_for_plan(plan) == {}


def test_dimension_rule_says_dimension_and_skips_undimensioned_sheets():
    # Seen live: a checklist line "Dimensions must be shown for every window and door
    # opening" compiled to this plan and flagged elevation tags as "no schedule row".
    assert template_for_plan(DIMENSION_PLAN)["title"] == "{tag} has no dimension"
    assert scope_for_plan(DIMENSION_PLAN) == {"sheets_with": ["dimension"]}
    compiled = _lookup(DIMENSION_PLAN, method="model")
    assert compiled.scope == {"sheets_with": ["dimension"]}
    assert "schedule" not in compiled.finding_template["title"]


def test_other_links_are_named():
    plan = {"op": "every_has_link", "select": {"type": "tag"}, "link": "supports"}
    assert template_for_plan(plan)["title"] == "{tag} has no supports link"
