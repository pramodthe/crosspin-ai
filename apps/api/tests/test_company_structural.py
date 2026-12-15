"""Structural extraction on the made-up demo pack: the entities and relations it must find."""

import pytest

from company.ingest import find_quote
from company.lexicon import ELEMENT_TYPES, entity_key, find_standards, find_terms
from company.readers import guess_kind, read_document
from company.structural import structural_proposals
from tests.company_support import demo_file


def _extract(name: str):
    result = read_document(demo_file(name), name, thumbnails=False)
    kind = guess_kind(name, result.pages)
    proposals = structural_proposals(name, kind, result.pages, result.tables)
    entities = {(e.type, e.name) for e in proposals.entities}
    relations = {(r.source_name, r.type, r.target_name) for r in proposals.relations}
    return kind, result.pages, proposals, entities, relations


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("AS 1288-2021", "as 1288"),
        ("AS1288", "as 1288"),
        ("as 1288:2021", "as 1288"),
        ("AS/NZS 4505:2012", "as/nzs 4505"),
        ("NCC 2022 Volume Two", "ncc 2022 volume two"),
    ],
)
def test_standards_merge_by_number_without_their_edition(name, key):
    assert entity_key("standard", name) == key


def test_other_keys_lower_case_collapse_spaces_and_drop_plurals():
    assert entity_key("element_type", "  Wet   Areas ") == "wet area"
    assert entity_key("material", "Glass") == "glass"
    assert entity_key("product", "WT-02") == "wt-02"
    # Qualifiers in brackets and a detail's or product's title do not split an entity.
    assert entity_key("organisation", "Northgate Windows (made-up)") == "northgate windows"
    assert entity_key("project", "14 Harbour Road, Sampleton (made-up, 2025)") == (
        "14 harbour road, sampleton"
    )
    assert entity_key("detail", "TD-14 Lintel over opening up to 2400") == "td-14"
    assert entity_key("detail", "TD-14") == "td-14"
    assert entity_key("product", "Series 600 sliding") == "series 600 sliding"
    assert entity_key("term", "(made-up)") == "made-up"
    assert entity_key("clause", "**3.**") == "3"
    assert entity_key("term", "--") == ""


def test_patterns_and_lexicon():
    text = "Glazing to AS1288-2021, AS/NZS 4505 and NCC 2022 Volume Two; see the BCA."
    assert [s for s, _ in find_standards(text)] == [
        "AS1288-2021",
        "AS/NZS 4505",
        "NCC 2022 Volume Two",
        "BCA",
    ]
    assert find_terms("Every window and door, and the stairs", ELEMENT_TYPES) == [
        "Window",
        "Door",
        "Stair",
    ]


def test_the_qa_checklist_gives_its_standard_clauses_references_and_element_types():
    kind, pages, proposals, entities, relations = _extract("office-qa-checklist.md")
    title = "Office QA checklist QA-04 (made-up)"
    assert kind == "standard"
    assert ("standard", title) in entities
    clauses = sorted(n for t, n in entities if t == "clause")
    assert len(clauses) == 10 and f"{title}, clause 4" in clauses
    assert {("standard", "AS 1288-2021"), ("standard", "AS 3740"),
            ("standard", "NCC 2022 Volume Two")} <= entities  # fmt: skip
    assert {("element_type", n) for n in ("Window", "Door", "Lintel", "Wet area", "Balustrade",
                                          "Stair")} <= entities  # fmt: skip
    assert (f"{title}, clause 1", "part_of", title) in relations
    assert (f"{title}, clause 4", "requires", "Lintel") in relations
    assert (title, "cites", "AS 1288-2021") in relations
    assert (title, "applies_to", "Window") in relations
    # Every proposal is backed by a quote found word for word.
    for item in [*proposals.entities, *proposals.relations]:
        found = find_quote(pages, item.quote)
        assert found is not None and (found.page, found.line) == (item.page, item.line)
    clause = next(e for e in proposals.entities if e.name == f"{title}, clause 1")
    assert clause.description == "Every window tag shall appear in the window schedule."
    assert clause.attributes == {"number": "1", "standard": title, "section": "Windows and doors"}
