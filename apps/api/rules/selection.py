"""Which rule lists a project uses: its own, plus its workspace's company lists.

A project has its own rule lists (the built-in lists copied into it, its
user rules, and the rules of documents uploaded to that project only). The
workspace's company library adds company lists, whose rules were proposed
from a company document and belong to every project of the workspace
(`project_id` is null). A project can switch a company document off
(`ProjectSourceSetting.enabled == False`); the rules from that document are
then not used in its reviews. A missing setting means the document is on.

Use `project_rules()` wherever a project's rules are listed, counted or run,
so the review, the checklist, the agents panel and the chat agree:

    selected = project_rules(session, project_id)
    for rule in selected.rules: ...           # what a review may run
    selected.is_company(rule_list)            # True for a workspace-wide list

Confirming, disabling or editing a company rule changes the one stored row,
so it applies to every project of the workspace at once.

Checks suggested by past reviews: a recurring problem of the workspace's
past reviews (`ReviewPattern`) may have a company rule (`rule_id`), its
"Check for this in every review" switch. Its comments come from several
documents, so such a rule is in use for a project when at least one of
those documents is one the project may use (the workspace's library or the
project's own upload) and is not switched off there; the rule's own
`source_document_id` does not decide it. `ProjectRules.patterns` names the
problem behind each such rule.

Limits: every list and rule of the project and its workspace is read each
time (a few hundred rows at most in practice).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from index.models import (
    CompanyDocument,
    Project,
    ProjectSourceSetting,
    ReviewComment,
    ReviewPattern,
    Rule,
    RuleList,
)

COMPANY_LIST_PREFIX = "company-"


@dataclass
class ProjectRules:
    """A project's rule lists and rules, with what is company-wide and what is off.

    Attributes:
        project_id: The project.
        workspace_id: Its workspace; None for a project in no workspace.
        lists: The rule lists, built-in first, then company and user lists,
            each group by name.
        rules: The rules of those lists, oldest first.
        documents: The company documents the rules quote, by id.
        switched_off: Ids of company documents switched off for this project.
        company_list_ids: Ids of the lists that belong to the whole workspace.
        patterns: For a rule suggested by past reviews, rule id to its
            recurring problem: {"id", "title", "category", "documents"}, where
            `documents` are the problem's past reviews the project may use
            (empty when none is on for it).
    """

    project_id: str
    workspace_id: str | None
    lists: list[RuleList] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    documents: dict[str, CompanyDocument] = field(default_factory=dict)
    switched_off: set[str] = field(default_factory=set)
    company_list_ids: set[str] = field(default_factory=set)
    patterns: dict[str, dict] = field(default_factory=dict)

    def is_company(self, item: RuleList | Rule) -> bool:
        """Return whether a list (or a rule's list) belongs to the whole workspace."""
        list_id = item.id if isinstance(item, RuleList) else item.rule_list_id
        return list_id in self.company_list_ids

    def scope_of(self, item: RuleList | Rule) -> str:
        """Return "company" for a workspace-wide list or rule, "project" otherwise."""
        return "company" if self.is_company(item) else "project"

    def rule_in_use(self, rule: Rule) -> bool:
        """Return whether a rule's source is on for this project.

        A rule suggested by past reviews is on when one of its problem's past
        reviews is; any other rule when its source document is not switched off.
        """
        pattern = self.patterns.get(rule.id)
        if pattern is not None:
            return bool(pattern["documents"])
        return (rule.source_document_id or "") not in self.switched_off

    def list_in_use(self, rule_list: RuleList) -> bool:
        """Return whether a list's source document is on for this project.

        A list of checks suggested by past reviews is on while one of its
        rules is (`rule_in_use`). A list from a company document is off when
        that document is switched off; any other list is always on.
        """
        mine = [r for r in self.rules if r.rule_list_id == rule_list.id]
        if mine and all(r.id in self.patterns for r in mine):
            # A list of checks suggested by past reviews: on while one of them is.
            return any(self.rule_in_use(r) for r in mine)
        document_id = list_document_id(rule_list)
        if document_id:
            return document_id not in self.switched_off
        sources = {r.source_document_id for r in mine if r.source_document_id}
        return not sources or not sources <= self.switched_off

    def rules_of(self, rule_list: RuleList) -> list[Rule]:
        """Return the rules of one list, oldest first."""
        return [r for r in self.rules if r.rule_list_id == rule_list.id]


def list_document_id(rule_list: RuleList) -> str | None:
    """Return the company document a rule list was made from, or None.

    Company lists are keyed "company-<document id>" (`company.rules_from_docs`).
    """
    if rule_list.source == "company_document" and rule_list.key.startswith(COMPANY_LIST_PREFIX):
        return rule_list.key[len(COMPANY_LIST_PREFIX) :] or None
    return None


def switched_off_documents(session: Session, project_id: str) -> set[str]:
    """Return the ids of the company documents switched off for a project.

    Args:
        session: Open database session.
        project_id: The project.

    Returns:
        Document ids with `enabled == False` for the project. Empty when the
        project uses every source (no setting means on).
    """
    rows = session.exec(
        select(ProjectSourceSetting.document_id).where(
            ProjectSourceSetting.project_id == project_id,
            col(ProjectSourceSetting.enabled).is_(False),
        )
    )
    return set(rows)


_ORDER = {"built_in": 0, "company_document": 1, "user": 2}


def project_rules(
    session: Session, project_id: str, *, include_switched_off: bool = False
) -> ProjectRules:
    """Return the rule lists and rules a project uses: its own and its company's.

    Args:
        session: Open database session.
        project_id: The project.
        include_switched_off: Also return the company lists and rules whose
            document is switched off for this project (the checklist shows
            them greyed); a review leaves them out (the default).

    Returns:
        The selection. Lists and rules are empty for an unknown project.
        Company lists of other workspaces never appear.
    """
    project = session.get(Project, project_id)
    if project is None:
        return ProjectRules(project_id, None)
    workspace_id = project.workspace_id
    own = RuleList.project_id == project_id
    if workspace_id:
        company = and_(
            RuleList.workspace_id == workspace_id,
            col(RuleList.project_id).is_(None),
        )
        condition = or_(own, company)
    else:
        condition = own
    lists = list(session.exec(select(RuleList).where(condition)))
    company_ids = {rl.id for rl in lists if rl.project_id is None}
    rules = (
        list(
            session.exec(
                select(Rule)
                .where(col(Rule.rule_list_id).in_([rl.id for rl in lists]))
                .order_by(col(Rule.created_at), col(Rule.id))
            )
        )
        if lists
        else []
    )
    off = switched_off_documents(session, project_id)
    selected = ProjectRules(
        project_id,
        workspace_id,
        lists=lists,
        rules=rules,
        switched_off=off,
        company_list_ids=company_ids,
        patterns=pattern_rules(session, project_id, workspace_id, [r.id for r in rules], off),
    )
    if not include_switched_off:
        selected.lists = [rl for rl in lists if selected.list_in_use(rl)]
        kept = {rl.id for rl in selected.lists}
        selected.rules = [r for r in rules if r.rule_list_id in kept and selected.rule_in_use(r)]
    selected.lists.sort(key=lambda rl: (_ORDER.get(rl.source, 3), rl.name, rl.id))
    doc_ids = {r.source_document_id for r in selected.rules if r.source_document_id}
    doc_ids |= {d for d in (list_document_id(rl) for rl in selected.lists) if d}
    if doc_ids:
        selected.documents = {
            d.id: d
            for d in session.exec(
                select(CompanyDocument).where(col(CompanyDocument.id).in_(sorted(doc_ids)))
            )
        }
    return selected


def pattern_rules(
    session: Session,
    project_id: str,
    workspace_id: str | None,
    rule_ids: list[str],
    switched_off: set[str],
) -> dict[str, dict]:
    """Return the rules suggested by past reviews, with the past reviews a project may use.

    Args:
        session: Open database session.
        project_id: The project.
        workspace_id: Its workspace; None gives nothing (no company library).
        rule_ids: The rules to look at, e.g. every rule of the project's lists.
        switched_off: Documents switched off for the project.

    Returns:
        Rule id to {"id", "title", "category", "documents"} for each rule a
        recurring problem of the workspace names; `documents` are the ids of
        the problem's past reviews that are the workspace's library or the
        project's own uploads and are on for it, sorted. Empty when no rule
        is one.
    """
    if not workspace_id or not rule_ids:
        return {}
    found: dict[str, ReviewPattern] = {}
    for i in range(0, len(rule_ids), 400):
        for p in session.exec(
            select(ReviewPattern).where(
                ReviewPattern.workspace_id == workspace_id,
                col(ReviewPattern.rule_id).in_(rule_ids[i : i + 400]),
            )
        ):
            found[p.id] = p
    if not found:
        return {}
    docs: dict[str, set[str]] = {p: set() for p in found}
    rows = session.exec(
        select(ReviewComment.pattern_id, ReviewComment.document_id)
        .where(col(ReviewComment.pattern_id).in_(sorted(found)))
        .distinct()
    ).all()
    for pattern_id, document_id in rows:
        docs[pattern_id].add(document_id)
    every = sorted({d for ds in docs.values() for d in ds})
    usable: set[str] = set()
    if every:
        mine = or_(
            CompanyDocument.project_id == project_id,
            and_(
                CompanyDocument.workspace_id == workspace_id,
                col(CompanyDocument.project_id).is_(None),
            ),
        )
        usable = set(
            session.exec(select(CompanyDocument.id).where(col(CompanyDocument.id).in_(every), mine))
        )
    out: dict[str, dict] = {}
    for p in sorted(found.values(), key=lambda p: p.id):
        mine = (docs[p.id] & usable) - switched_off
        if p.rule_id in out:  # two problems with one check: either one's reviews will do
            mine |= set(out[p.rule_id]["documents"])
        out[p.rule_id] = {
            "id": p.id,
            "title": p.title,
            "category": p.category,
            "documents": sorted(mine),
        }
    return out


def agent_rules(selected: ProjectRules, agent_matches) -> list[Rule]:  # noqa: ANN001
    """Return the rules of the lists an agent runs, oldest first.

    Args:
        selected: From `project_rules`.
        agent_matches: A function (RuleList) -> bool, e.g. one that checks the
            list's agent id or `AgentConfig.matches_rule_list(key)`.

    Returns:
        The rules, enabled or not. Empty if the agent has no list here.
    """
    ids = {rl.id for rl in selected.lists if agent_matches(rl)}
    return [r for r in selected.rules if r.rule_list_id in ids]
