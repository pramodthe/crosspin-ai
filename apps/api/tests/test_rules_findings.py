import asyncio
from datetime import UTC, datetime

import pytest
from sqlmodel import Session, select

from agents.events import EventSink, event_dict
from agents.review import RateLimited, check_rate_limit, run_review
from agents.wording import check_wording
from index.models import CheckResult, Finding, Rule, Run, SheetRevision
from rules.findings_store import compute_fingerprint, evidence_item, store_finding
from tests import g_support
from tests.g_support import mini_set

engine = g_support.engine  # the shared temp-database fixture

EXPECTED = {
    ("arch-core.tag-has-schedule-row", "D4"),
    ("arch-core.tag-has-schedule-row", "W6"),
    ("arch-core.schedule-row-has-tag", "W5"),
    ("arch-core.reference-resolves", "5/A-301"),
    ("arch-core.width-matches-schedule", "W2"),
    ("arch-core.title-revision", "A-201"),
    ("arch-core.title-scale", "S-101"),
}


def _labels(engine, project_id):
    with Session(engine) as s:
        rows = s.exec(select(Finding).where(Finding.project_id == project_id)).all()
        return rows


def _key_label(f: Finding) -> tuple[str, str]:
    label = f.evidence[0].get("label") or ""
    if f.rule_key.startswith("arch-core.title-"):
        return f.rule_key, f.title.split(" ")[0]
    return f.rule_key, label.split(" ")[0]


async def test_review_finds_planted_problems_and_streams(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    sink = EventSink(record=True)
    outcome = await run_review(ids["project_id"], ["architecture"], None, sink)
    got = {_key_label(f) for f in _labels(engine, ids["project_id"])}
    assert got == EXPECTED
    assert outcome.new_count == len(EXPECTED)
    names = [event_dict(e).get("name") for e in sink.history if event_dict(e)["type"] == "CUSTOM"]
    assert names.count("finding.created") == len(EXPECTED)
    assert names[-1] == "run.report"
    # The judged rule is not completed offline and is reported (R22.2).
    report = outcome.report
    assert report["status"] == "finished"
    assert [x["rule_key"] for x in report["not_completed"]] == ["arch-core.wet-areas-waterproofing"]
    assert "model service offline" in report["scope_statement"]


async def test_p1_every_finding_has_evidence_on_existing_revision(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    await run_review(ids["project_id"], ["architecture"])
    with Session(engine) as s:
        revs = {r.id for r in s.exec(select(SheetRevision))}
        for f in s.exec(select(Finding)):
            assert f.evidence, f.title
            assert all(
                e["sheet_revision_id"] in revs and len(e["bbox_pt"]) == 4 for e in f.evidence
            )


async def test_p3_second_run_creates_no_new_findings(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    first = await run_review(ids["project_id"], ["architecture"])
    count = len(_labels(engine, ids["project_id"]))
    sink = EventSink(record=True)
    second = await run_review(ids["project_id"], ["architecture"], None, sink)
    assert len(_labels(engine, ids["project_id"])) == count
    assert second.new_count == 0 and len(second.findings) == first.new_count
    names = [event_dict(e).get("name") for e in sink.history if event_dict(e)["type"] == "CUSTOM"]
    assert "finding.created" not in names and "finding.updated" in names


async def test_p2_dismissed_stays_dismissed(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    await run_review(ids["project_id"], ["architecture"])
    with Session(engine) as s:
        target = s.exec(select(Finding).where(Finding.title == "D4 has no schedule row")).one()
        target.status = "dismissed"
        s.add(target)
        s.commit()
        target_id = target.id
    sink = EventSink(record=True)
    outcome = await run_review(ids["project_id"], ["architecture"], None, sink)
    with Session(engine) as s:
        assert s.get(Finding, target_id).status == "dismissed"
        assert (
            len(s.exec(select(Finding).where(Finding.title == "D4 has no schedule row")).all()) == 1
        )
    assert target_id not in [f["id"] for f in outcome.findings]
    shown = [
        event_dict(e)["value"]["id"]
        for e in sink.history
        if event_dict(e).get("name", "").startswith("finding.")
    ]
    assert target_id not in shown


def test_store_finding_never_touches_a_persons_finding(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        fp = compute_fingerprint("x.rule", ["tag:D4:A-101"], [])
        person = Finding(
            project_id=ids["project_id"],
            author_kind="user",
            author_id="Sam",
            kind="manual",
            title="mine",
            body="b",
            evidence=[evidence_item(ids["a101"], [0, 0, 1, 1])],
            fingerprint=fp,
        )
        s.add(person)
        s.commit()
        res = store_finding(
            s,
            project_id=ids["project_id"],
            run_id=None,
            author_id="architecture",
            title="agent",
            body="b",
            evidence=[evidence_item(ids["a101"], [0, 0, 1, 1])],
            fingerprint=fp,
            rule_key="x.rule",
        )
        s.commit()
        assert res.created
        assert s.get(Finding, person.id).title == "mine"
        with pytest.raises(ValueError):
            store_finding(
                s,
                project_id=ids["project_id"],
                run_id=None,
                author_id="architecture",
                title="t",
                body="b",
                evidence=[],
                fingerprint="z",
            )


async def test_p9_report_lists_every_rule_in_scope(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        off = s.exec(select(Rule).where(Rule.key == "arch-core.sheet-list-matches")).one()
        off.enabled = False
        s.add(off)
        s.commit()
    outcome = await run_review(ids["project_id"], ["architecture"])
    report = outcome.report
    with Session(engine) as s:
        rules = s.exec(select(Rule).where(Rule.project_id == ids["project_id"])).all()
        results = s.exec(select(CheckResult).where(CheckResult.run_id == outcome.run_id)).all()
    in_scope = {r.key for r in rules if r.enabled and r.confirmed}
    listed = {r["rule_key"]: r["status"] for r in report["rules"]}
    assert set(listed) == in_scope
    assert set(listed.values()) <= {"passed", "flagged", "not_applicable", "not_completed"}
    assert {x["rule_key"] for x in report["not_run"]} == {"arch-core.sheet-list-matches"}
    # Every rule x sheet in scope wrote a check result.
    agent = report["agents"][0]
    assert agent["checks_done"] == agent["checks_total"] == len(results)
    assert agent["passed"] + agent["flagged"] + agent["not_applicable"] + agent[
        "not_completed"
    ] == len(results)


async def test_p10_generated_text_makes_no_compliance_claim(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    outcome = await run_review(ids["project_id"], ["architecture"])
    texts = [outcome.report["scope_statement"]]
    with Session(engine) as s:
        for f in s.exec(select(Finding)):
            texts += [f.title, f.body]
    for t in texts:
        assert check_wording(t) == [], t


async def test_no_findings_report_states_scope(engine):
    with Session(engine) as s:
        ids = mini_set(s)
    outcome = await run_review(ids["project_id"], ["architecture"], {"sheet_numbers": ["S-501"]})
    statement = outcome.report["scope_statement"]
    assert outcome.findings == []
    assert "Checked 1 sheet (S-501)" in statement and "no findings" in statement
    assert check_wording(statement) == []


def test_rate_limit_per_visitor(engine):
    with Session(engine) as s:
        ids = mini_set(s)
        for _ in range(3):
            s.add(
                Run(
                    project_id=ids["project_id"],
                    kind="review",
                    visitor_id="v1",
                    started_at=datetime.now(UTC),
                )
            )
        s.add(Run(project_id=ids["project_id"], kind="cross_discipline", visitor_id="v1"))
        s.commit()
        check_rate_limit(s, "v1", limit=4)
        check_rate_limit(s, "v2", limit=3)
        with pytest.raises(RateLimited) as exc:
            check_rate_limit(s, "v1", limit=3)
        assert exc.value.reset_at > datetime.now(UTC)


async def test_cancelled_review_is_marked_stopped(engine):
    with Session(engine) as s:
        ids = mini_set(s)

    class SlowSink(EventSink):
        def emit(self, event):
            super().emit(event)

    task = asyncio.create_task(run_review(ids["project_id"], ["architecture"], None, SlowSink()))
    await asyncio.sleep(0)  # the run row exists once the task has started
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with Session(engine) as s:
        run = s.exec(select(Run)).one()
        assert run.status == "stopped"


def test_a_lookup_issue_not_found_again_is_resolved(engine):
    from sqlmodel import Session

    from index.models import Finding, Project
    from rules.findings_store import NO_LONGER_FOUND, resolve_no_longer_found

    with Session(engine) as s:
        project = Project(name="p")
        s.add(project)
        s.commit()
        pid = project.id

    def issue(s, fp, sheets, **kw):
        f = Finding(project_id=pid, author_kind=kw.pop("author_kind", "agent"),
                    author_id=kw.pop("author_id", "architecture"),
                    rule_key=kw.pop("rule_key", "arch-core.reference-resolves"), title=fp, body="",
                    fingerprint=fp, evidence=[{"sheet_revision_id": r} for r in sheets], **kw)
        s.add(f)
        return f

    with Session(engine) as s:
        gone = issue(s, "old-per-callout", ["r1"])
        still = issue(s, "grouped", ["r1", "r2"])
        elsewhere = issue(s, "on-r9", ["r9"])
        dismissed = issue(s, "dismissed", ["r1"], status="dismissed")
        person = issue(s, "person", ["r1"], author_kind="user")
        judged = issue(s, "judged", ["r1"], rule_key="arch-core.wet-areas-waterproofing")
        s.commit()
        n = resolve_no_longer_found(s, project_id=pid, author_id="architecture",
                                    rule_key="arch-core.reference-resolves",
                                    checked={"r1", "r2"}, found={"grouped"})
        s.commit()
        assert n == 1
        assert (gone.status, gone.status_by) == ("resolved", NO_LONGER_FOUND)
        assert still.status == "open", "found again"
        assert elsewhere.status == "open", "on a sheet this run did not check"
        assert dismissed.status == "dismissed" and person.status == "open"
        assert judged.status == "open", "another rule's issues are not touched"


def test_a_judged_rule_flagging_a_sheet_again_replaces_its_older_issue(engine):
    from sqlmodel import Session

    from index.models import Finding, Project
    from rules.findings_store import REPLACED, resolve_no_longer_found

    with Session(engine) as s:
        project = Project(name="p")
        s.add(project)
        s.commit()
        key = "arch-core.wet-areas-waterproofing"
        older = Finding(project_id=project.id, author_kind="agent", author_id="architecture",
                        rule_key=key, title="No waterproofing note where WC rooms are shown",
                        body="", fingerprint="evidence-a",
                        evidence=[{"sheet_revision_id": "r1"}])
        other_sheet = Finding(project_id=project.id, author_kind="agent",
                              author_id="architecture", rule_key=key, title="t", body="",
                              fingerprint="on-r2", evidence=[{"sheet_revision_id": "r2"}])
        s.add_all([older, other_sheet])
        s.commit()
        resolve_no_longer_found(s, project_id=project.id, author_id="architecture",
                                rule_key=key, checked={"r1"}, found={"rule-and-sheet"},
                                reason=REPLACED)
        s.commit()
        assert (older.status, older.status_by) == ("resolved", REPLACED)
        assert other_sheet.status == "open"
