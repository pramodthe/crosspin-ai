"""Writing proposals into the graph: merging by type and key, aliases, people's decisions."""

from sqlmodel import Session, select

from company.merge import (
    EntityProposal,
    GraphWriter,
    Proposals,
    RelationProposal,
    clear_document_graph,
    cut_quote,
    merge_entities,
)
from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    EntityMention,
    Workspace,
)
from tests import g_support

engine = g_support.engine  # the shared temp-database fixture


def _setup(s: Session) -> tuple[str, str, str]:
    workspace = Workspace(name="W")
    s.add(workspace)
    s.flush()
    one = CompanyDocument(workspace_id=workspace.id, blob_url="local://x/a.md", file_name="a.md")
    two = CompanyDocument(workspace_id=workspace.id, blob_url="local://x/b.md", file_name="b.md")
    s.add_all([one, two])
    s.flush()
    return workspace.id, one.id, two.id


def _write(s, workspace_id, document_id, entities=(), relations=(), origin="structural"):
    writer = GraphWriter(s, workspace_id, document_id, origin=origin)
    writer.write(Proposals(list(entities), list(relations)))
    writer.finish()
    return writer


def _entities(s, workspace_id):
    return {
        (e.type, e.name): e
        for e in s.exec(select(CompanyEntity).where(CompanyEntity.workspace_id == workspace_id))
    }


def test_the_same_standard_written_two_ways_is_one_entity_with_an_alias(engine):
    with Session(engine) as s:
        ws, a, b = _setup(s)
        _write(s, ws, a, [EntityProposal("standard", "AS 1288-2021", 1, 3, "to AS 1288-2021.")])
        _write(s, ws, b, [EntityProposal("standard", "AS1288", 2, 7, "see AS1288 for glass")],
               origin="ai")  # fmt: skip
        entities = list(s.exec(select(CompanyEntity)))
        assert len(entities) == 1
        standard = entities[0]
        assert (standard.name, standard.key, standard.aliases) == (
            "AS 1288-2021",
            "as 1288",
            ["AS1288"],
        )
        assert standard.origin == "structural" and standard.status == "proposed"
        assert standard.mention_count == 2
        mentions = s.exec(select(EntityMention).order_by(EntityMention.page)).all()
        assert [(m.document_id, m.page, m.line) for m in mentions] == [(a, 1, 3), (b, 2, 7)]


def test_relations_are_merged_and_their_quotes_kept(engine):
    with Session(engine) as s:
        ws, a, _b = _setup(s)
        clause = EntityProposal("clause", "QA cl. 4", 1, 4, "4. Lintels must be checked.")
        relation = RelationProposal("clause", "QA cl. 4", "requires", "element_type", "Lintels",
                                    1, 4, "4. Lintels must be checked.")  # fmt: skip
        again = RelationProposal("clause", "qa  CL. 4", "requires", "element_type", "lintel",
                                 1, 9, "9. Check the lintel again.")  # fmt: skip
        odd = RelationProposal("clause", "QA cl. 4", "governs", "element_type", "Lintel", 1, 4,
                               "4. Lintels must be checked.")  # fmt: skip
        writer = _write(s, ws, a, [clause], [relation, again, odd])
        relations = s.exec(select(CompanyRelation)).all()
        assert sorted(r.type for r in relations) == ["related_to", "requires"]  # unknown type
        requires = next(r for r in relations if r.type == "requires")
        quotes = s.exec(select(EntityMention).where(EntityMention.relation_id == requires.id))
        assert sorted(m.line for m in quotes) == [4, 9]
        lintel = _entities(s, ws)[("element_type", "Lintels")]
        assert lintel.key == "lintel" and lintel.mention_count == 1  # made from the first quote
        assert writer.dropped == 0


def test_people_decide_and_extraction_does_not_overrule_them(engine):
    with Session(engine) as s:
        ws, a, b = _setup(s)
        _write(s, ws, a, [EntityProposal("term", "Set-down", 1, 1, "Set-down means ..."),
                          EntityProposal("material", "Glass", 1, 2, "glass")])  # fmt: skip
        found = _entities(s, ws)
        found[("term", "Set-down")].status = "rejected"
        found[("material", "Glass")].status = "confirmed"
        s.add_all(found.values())
        s.flush()
        writer = _write(
            s, ws, b,
            [EntityProposal("term", "set-down", 3, 3, "a set-down", confidence=0.99),
             EntityProposal("material", "glass", 3, 4, "glass")],
            [RelationProposal("material", "Glass", "related_to", "term", "Set-down", 3, 5, "x")],
            origin="ai",
        )  # fmt: skip
        found = _entities(s, ws)
        assert found[("term", "Set-down")].status == "rejected"
        assert found[("material", "Glass")].status == "confirmed"
        assert s.exec(select(CompanyRelation)).all() == []  # never to a rejected entity
        assert writer.dropped == 1


def test_bad_proposals_are_dropped(engine):
    with Session(engine) as s:
        ws, a, _b = _setup(s)
        writer = _write(
            s, ws, a,
            [EntityProposal("gizmo", "X", 1, 1, "x"), EntityProposal("term", "--", 1, 1, "x"),
             EntityProposal("term", "Ok", 1, 1, "")],
            [RelationProposal("term", "A", "related_to", "term", "a", 1, 1, "A and a")],
        )  # fmt: skip
        assert writer.dropped == 4  # bad type, no name, no quote, a relation to itself
        assert s.exec(select(CompanyRelation)).all() == []


def test_a_person_merges_two_entities_and_later_extraction_follows(engine):
    with Session(engine) as s:
        ws, a, b = _setup(s)
        _write(
            s, ws, a,
            [EntityProposal("element_type", "Wet area", 1, 1, "wet areas"),
             EntityProposal("element_type", "Bathroom", 1, 2, "bathroom"),
             EntityProposal("standard", "AS 3740", 1, 3, "AS 3740")],
            [RelationProposal("standard", "AS 3740", "applies_to", "element_type", "Wet area",
                              1, 3, "AS 3740"),
             RelationProposal("standard", "AS 3740", "applies_to", "element_type", "Bathroom",
                              1, 4, "AS 3740 bathroom"),
             RelationProposal("element_type", "Bathroom", "related_to", "element_type",
                              "Wet area", 1, 5, "bathroom wet area")],
        )  # fmt: skip
        found = _entities(s, ws)
        wet, bathroom = found[("element_type", "Wet area")], found[("element_type", "Bathroom")]
        merge_entities(s, bathroom, wet)
        assert bathroom.merged_into == wet.id and "Bathroom" in wet.aliases
        relations = s.exec(select(CompanyRelation)).all()
        assert [(r.type, r.target_id) for r in relations] == [("applies_to", wet.id)]
        quotes = s.exec(select(EntityMention).where(EntityMention.relation_id == relations[0].id))
        assert sorted(m.line for m in quotes) == [3, 4]  # both quotes kept on the one relation
        assert wet.mention_count == 2
        # A later document naming "Bathroom" lands on the merged entity.
        _write(s, ws, b, [EntityProposal("element_type", "Bathrooms", 2, 1, "bathrooms")])
        assert wet.mention_count == 3
        assert len(_entities(s, ws)) == 3  # wet area, the merged bathroom row, AS 3740: no new row


def test_clearing_a_document_keeps_what_people_decided_or_made(engine):
    with Session(engine) as s:
        ws, a, b = _setup(s)
        _write(
            s, ws, a,
            [EntityProposal("material", "Glass", 1, 1, "glass"),
             EntityProposal("material", "Steel", 1, 2, "steel"),
             EntityProposal("material", "Timber", 1, 3, "timber"),
             EntityProposal("material", "Brick", 1, 4, "brick")],
            [RelationProposal("material", "Glass", "related_to", "material", "Steel", 1, 5, "g s")],
        )  # fmt: skip
        _write(s, ws, b, [EntityProposal("material", "Brick", 2, 1, "brick")])
        found = _entities(s, ws)
        found[("material", "Steel")].status = "confirmed"
        found[("material", "Timber")].status = "rejected"
        s.add_all(found.values())
        s.flush()
        removed = clear_document_graph(s, a, keep_rejected=True)
        left = _entities(s, ws)
        assert set(left) == {("material", "Steel"), ("material", "Timber"), ("material", "Brick")}
        assert left[("material", "Brick")].mention_count == 1  # still backed by document b
        assert removed["entities"] == 1 and removed["relations"] == 1
        clear_document_graph(s, b, keep_rejected=False)
        assert set(_entities(s, ws)) == {("material", "Steel"), ("material", "Timber")}


def test_quotes_are_cut_at_a_word_and_stay_verbatim():
    text = "word " * 100
    cut = cut_quote(text)
    assert len(cut) <= 300 and text.startswith(cut) and not cut.endswith(" ")
