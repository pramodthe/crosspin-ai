"""Database tables for accounts, projects, the element index, rules, runs and findings.

This is the data model of `spec/design.md` section 5.2, with three additions
found during the spec review: every id is random (not only the project's),
`measurement` stores kept measurements (R7.3), and `sheet_revision` holds the
ingestion status details the canvas shows. Accounts (`app_user`, `session`,
`workspace_member`, `auth_attempt`), the company knowledge base
(`docs/company-knowledge.md` section 2: company-wide documents,
`projectsourcesetting`, `companyentity`, `companyrelation`, `entitymention`,
company rule lists) and part 2 of company knowledge
(`docs/company-knowledge-v2.md` section 2: `reviewcomment`, one comment read
from a past review, and `reviewpattern`, a problem reviewers keep flagging)
are included.

Conventions:
    - Ids are 32-character random hex strings from `new_id()`.
    - Real-world lengths end in `_mm`; positions on the PDF page end in `_pt`
      (PDF points, 1/72 inch, origin top-left, y down).
    - Boxes are `[x0, y0, x1, y1]`; points are `[x, y]`.
    - JSON columns hold lists and dicts; always assign a new object to change
      them (SQLAlchemy does not see in-place edits).
    - Columns added to an existing table with NOT NULL carry a server default,
      so existing rows get a value (Postgres migration) and the SQLite start-up
      can add them (`db.init_db`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, Index, Text, UniqueConstraint, text
from sqlalchemy import true as sa_true
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel

EMBEDDING_DIM = 384  # every embedding provider returns vectors of this size


class EmbeddingType(TypeDecorator):
    """A vector column: pgvector's `vector(384)` on Postgres, JSON elsewhere.

    Postgres can then search by distance in SQL (`embedding <=> :query`);
    on SQLite (tests, quick local runs) the vectors are compared in Python.
    Values are plain lists of floats on both.
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):  # noqa: ANN001, ANN201
        """Return the column type for the database in use."""
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector(EMBEDDING_DIM))
        return dialect.type_descriptor(JSON())

    def process_result_value(self, value, dialect):  # noqa: ANN001, ANN201
        """Return the stored vector as a list of floats (pgvector gives an array)."""
        return None if value is None else [float(x) for x in value]


def new_id() -> str:
    """Return a new random id that cannot be guessed, e.g. "3f2a...c9" (32 hex)."""
    return uuid.uuid4().hex


def utcnow() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(UTC)


def _json(default: Any = None) -> Any:
    factory = (lambda: []) if default == "list" else (lambda: {})
    return Field(default_factory=factory, sa_column=Column(JSON, nullable=False))


def _json_nullable() -> Any:
    return Field(default=None, sa_column=Column(JSON, nullable=True))


def _json_added(default: str = "dict") -> Any:
    # A JSON column added to an existing table: NOT NULL with a server default.
    factory = (lambda: []) if default == "list" else (lambda: {})
    literal = "'[]'" if default == "list" else "'{}'"
    return Field(
        default_factory=factory,
        sa_column=Column(JSON, nullable=False, server_default=text(literal)),
    )


# Values used in string columns. Kept as plain strings so SQLite and Postgres agree.
DISCIPLINES = ("architectural", "structural")
SHEET_STATUSES = ("waiting", "reading", "ready", "failed", "unsupported")
ELEMENT_TYPES = (
    "title_field",
    "tag",
    "schedule",
    "schedule_row",
    "gridline",
    "grid_intersection",
    "dimension",
    "reference",
    "note",
    "sheet_list_entry",
    "change_region",
)
FINDING_STATUSES = ("open", "resolved", "dismissed")

# The company knowledge base (docs/company-knowledge.md section 2, and
# docs/company-knowledge-v2.md: uploads are "requirements" or "past reviews").
COMPANY_DOCUMENT_KINDS = (
    "requirements",  # what to follow: a certifier's requirements, a checklist; rules proposed
    "past_review",  # marked-up PDFs, review letters, RFI and comment registers
    # Older kinds, still accepted and mapped to a group (`company.groups`):
    "standard",  # a standard or checklist; its rules are proposed too
    "specification",
    "details",  # typical details
    "spreadsheet",
    "past_project",  # RFIs, review comments, defect notes, lessons
    "other",
)
DOCUMENT_GROUPS = ("requirements", "past_reviews")
COMPANY_DOCUMENT_STATUSES = ("queued", "reading", "extracting", "ready", "failed")
ENTITY_TYPES = (
    "standard",
    "clause",
    "requirement",
    "element_type",
    "material",
    "product",
    "detail",
    "discipline",
    "organisation",
    "project",
    "issue_pattern",
    "term",
)
RELATION_TYPES = (
    "part_of",
    "requires",
    "applies_to",
    "cites",
    "uses",
    "supplied_by",
    "detail_for",
    "seen_in",
    "caused_by",
    "responsible",
    "supersedes",
    "related_to",
)
GRAPH_STATUSES = ("proposed", "confirmed", "rejected")
GRAPH_ORIGINS = ("ai", "structural", "person")

# Past reviews (docs/company-knowledge-v2.md section 2).
MARKUP_KINDS = (
    "cloud",
    "rectangle",
    "ellipse",
    "callout",
    "note",
    "text",
    "arrow",
    "highlight",
    "ink",
    "letter_item",  # a numbered or bulleted item of a review letter
    "register_row",  # a row of an RFI or comment register
)
REVIEWER_ROLES = ("certifier", "council", "engineer", "builder", "client", "consultant", "other")
PATTERN_CATEGORIES = (
    "schedule",
    "dimension",
    "reference",
    "title_block",
    "levels",
    "waterproofing",
    "structure",
    "fire",
    "access",
    "energy",
    "notes",
    "other",
)
PATTERN_ORIGINS = ("ai", "grouped")


class User(SQLModel, table=True):
    """A person's account: an email and password, or a guest trying the demo.

    The table is `app_user` because `user` is a reserved word in Postgres.
    Emails are stored in lower case. `password_hash` is "scrypt$n$r$p$salt$key"
    (base64 salt and key), so the parameters can change for new passwords
    without breaking old ones. A guest has no email and no password and stops
    working at `expires_at`.
    """

    __tablename__ = "app_user"

    id: str = Field(default_factory=new_id, primary_key=True)
    email: str | None = Field(default=None, unique=True, index=True)
    name: str
    password_hash: str | None = Field(default=None, repr=False)
    is_guest: bool = False
    expires_at: datetime | None = None  # guests only; None means never
    created_at: datetime = Field(default_factory=utcnow)
    last_login_at: datetime | None = None


class AuthSession(SQLModel, table=True):
    """One signed-in browser: a session token, stored only as its SHA-256 hash.

    The token itself is given to the browser once and never stored, so a copy
    of the database cannot be used to sign in. Expiry slides: using the
    session moves `expires_at` forward (at most once a day).
    """

    __tablename__ = "session"

    id: str = Field(default_factory=new_id, primary_key=True)
    user_id: str = Field(index=True, foreign_key="app_user.id")
    token_hash: str = Field(unique=True, index=True, repr=False)
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime


class WorkspaceMember(SQLModel, table=True):
    """Who belongs to a workspace, and as what: "owner" or "member".

    Belonging to a workspace gives access to every project in it. A person
    who is not a member gets 404 for the workspace and everything in it.
    """

    __tablename__ = "workspace_member"

    workspace_id: str = Field(primary_key=True, foreign_key="workspace.id")
    user_id: str = Field(primary_key=True, index=True, foreign_key="app_user.id")
    role: str = "member"  # "owner" | "member"
    created_at: datetime = Field(default_factory=utcnow)


class AuthAttempt(SQLModel, table=True):
    """One sign-up, log-in or guest request, kept a short while for rate limiting.

    `client_key` is a SHA-256 hash of the caller's IP address, not the address.
    Rows older than the limit's window are deleted as new attempts arrive.
    """

    __tablename__ = "auth_attempt"

    id: str = Field(default_factory=new_id, primary_key=True)
    kind: str = Field(index=True)  # "login" | "signup" | "guest"
    client_key: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)


class Workspace(SQLModel, table=True):
    """A practice's home: its projects and its knowledge base.

    Only its members can open it (`workspace_member`); `owner_id` is the
    person who created it, and is empty for workspaces made before accounts
    existed. Knowledge (company documents, lessons) belongs to the workspace so
    every project in it can use it.

    `vision_reading` lets the reader send a page with no text layer to the
    vision model, in tiles (`reader.vision`, `reader.vision_sheet`); off, such
    pages are read by OCR on the server only and no drawing image leaves it.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    name: str
    created_at: datetime = Field(default_factory=utcnow)
    owner_id: str | None = Field(default=None, index=True, foreign_key="app_user.id")
    vision_reading: bool = Field(
        default=True, sa_column_kwargs={"server_default": sa_true()}
    )


class Project(SQLModel, table=True):
    """One review project; the members of its workspace can open it."""

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True, foreign_key="workspace.id")
    name: str
    created_at: datetime = Field(default_factory=utcnow)
    is_demo_template: bool = Field(default=False, index=True)
    copied_from_id: str | None = None


class Document(SQLModel, table=True):
    """One uploaded PDF drawing file."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    blob_url: str
    file_name: str
    discipline: str
    page_count: int = 0
    created_at: datetime = Field(default_factory=utcnow)


class Sheet(SQLModel, table=True):
    """The identity of a sheet (e.g. A-101) across all its revisions."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    discipline: str
    sheet_number: str = Field(index=True)
    title: str = ""


class SheetRevision(SQLModel, table=True):
    """One page of one uploaded document: an issued version of a sheet.

    `sheet_id` stays empty until ingestion reads the sheet number, because the
    sheet number is only known after the title block is read.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    sheet_id: str | None = Field(default=None, index=True, foreign_key="sheet.id")
    document_id: str = Field(index=True, foreign_key="document.id")
    page_index: int
    discipline: str
    revision: str | None = None
    status: str = "waiting"
    status_reason: str | None = None
    scale_status: str = "not_set"  # "set" | "not_set" | "user"
    needs_confirmation: bool = False
    revision_conflict: bool = False  # R10.6: same or earlier revision than the stored one
    width_pt: float = 0.0
    height_pt: float = 0.0
    ingested_at: datetime | None = None
    is_current: bool = False
    element_counts: dict = _json()
    layers: list = _json("list")  # [{"name": "A-WALL", "on": true}]
    # [{"code": "scale_mismatch", "message": "...", "bbox_pt": [...]}]
    warnings: list = _json("list")


class View(SQLModel, table=True):
    """A rectangle on a sheet drawn at one scale; owns the sheet-to-world transform.

    world_mm = (sheet_pt - origin_pt) * (25.4 / 72) * scale_denominator
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    sheet_revision_id: str = Field(index=True, foreign_key="sheetrevision.id")
    name: str = "Main view"
    bbox_pt: list = _json("list")
    scale_denominator: float | None = None
    origin_pt: list = _json("list")
    source: str = "title_block"  # "title_block" | "view_title" | "user" | "calibration"


class Element(SQLModel, table=True):
    """One identified thing on a sheet: a tag, schedule row, gridline, and so on."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    sheet_revision_id: str = Field(index=True, foreign_key="sheetrevision.id")
    view_id: str | None = None
    type: str = Field(index=True)
    tag: str | None = Field(default=None, index=True)
    tag_kind: str | None = None
    text: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    bbox_pt: list = _json("list")
    bbox_mm: list | None = _json_nullable()
    position_mm: list | None = _json_nullable()
    attributes: dict = _json()
    layer: str | None = None
    confidence: float = 1.0
    source: str = "reader"  # "reader" | "model" | "user"
    fingerprint: str = Field(default="", index=True)


class Link(SQLModel, table=True):
    """A recorded dependency between two elements.

    kind: "scheduled_by" (tag -> schedule row), "references" (reference ->
    title field of the target sheet), "dimension_of" (dimension -> tag),
    "supports" (structural element -> architectural element, across
    disciplines), "same_position" (same grid position, across disciplines).
    basis: "same_mark", "named_in_row", "grid_position", "overlap", "dimension_span".
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    from_element_id: str = Field(index=True)
    to_element_id: str = Field(index=True)
    kind: str
    basis: str
    confidence: float = 1.0
    cross_discipline: bool = False


class SnapGeometry(SQLModel, table=True):
    """Line segments of one sheet revision, for snapping in the browser.

    `data` is {"segments": [[x0, y0, x1, y1], ...]} in sheet points.
    """

    sheet_revision_id: str = Field(primary_key=True, foreign_key="sheetrevision.id")
    data: dict = _json()


class RuleList(SQLModel, table=True):
    """A named list of rules belonging to one agent, in one project or company-wide.

    `project_id` set: the list is that project's (built-in copies, a
    project-only document's rules, rules added by hand). `project_id` None:
    a company list, used by every project of `workspace_id` whose settings
    do not switch its source document off (`ProjectSourceSetting`).
    `workspace_id` is the project's workspace for project lists; None only for
    a project in no workspace.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True, foreign_key="workspace.id")
    project_id: str | None = Field(default=None, index=True, foreign_key="project.id")
    key: str  # e.g. "arch-core"; company lists use "company-<document id>"
    name: str
    agent_id: str
    source: str = "built_in"  # "built_in" | "company_document" | "user"


class Rule(SQLModel, table=True):
    """One plain-English rule and how it is checked.

    `project_id` and `workspace_id` follow the rule's list: a rule of a
    company list has no project and is confirmed once for every project.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True, foreign_key="workspace.id")
    project_id: str | None = Field(default=None, index=True, foreign_key="project.id")
    rule_list_id: str = Field(index=True, foreign_key="rulelist.id")
    key: str  # e.g. "arch-core.tag-has-schedule-row"
    text: str
    kind: str = "lookup"  # "lookup" | "judged"
    plan: dict = _json()
    scope: dict = _json()
    finding_template: dict = _json()  # {"title": "{tag} has no schedule row", "severity": "check"}
    interpretation: str = ""
    enabled: bool = True
    confirmed: bool = True  # company and user rules start unconfirmed (R14.2, R16.4)
    dry_run_count: int | None = None
    source_document_id: str | None = None
    source_page: int | None = None
    source_quote: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utcnow)


class CompanyDocument(SQLModel, table=True):
    """A practice's own document: a standard, specification, spreadsheet or past project.

    Uploaded to the company library (`project_id` None: every project of the
    workspace uses it unless it switches it off) or to one project
    (`project_id` set: that project only). It is processed in the background
    (`company.worker`): read, indexed for search, its entities and relations
    extracted into the company context graph, and for standards and
    checklists its rules proposed.

    Attributes:
        workspace_id: The company (workspace) it belongs to; None only for a
            project-only upload in a project with no workspace.
        project_id: The project of a project-only upload; None for the company.
        kind: One of `COMPANY_DOCUMENT_KINDS`, e.g. "standard".
        status: One of `COMPANY_DOCUMENT_STATUSES`: queued, reading,
            extracting, ready or failed.
        error: Why it failed, in plain words; None otherwise.
        progress: Where processing is, e.g. {"step": "extracting", "done": 12,
            "total": 40}.
        page_count: Pages read (worksheets for a spreadsheet).
        row_count: Spreadsheet rows read; 0 for other files.
        uploaded_by: The id of the person who uploaded it, if known.
        processed_at: When it last became ready.
        extraction: How the graph was built, e.g. {"mode": "ai", "model":
            "...", "truncated": false, "entities": 41, "relations": 63}.
        text_pages: [{"page": 1, "lines": ["...", ...]}, ...]; a spreadsheet
            has one page per worksheet and one line per row, rendered
            "Header: value; Header: value".
        tables: Spreadsheets only: [{"sheet": "Windows", "page": 1,
            "headers": [...], "rows": [[...], ...]}]; row n is line n of
            that page.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True, foreign_key="workspace.id")
    project_id: str | None = Field(default=None, index=True, foreign_key="project.id")
    blob_url: str
    file_name: str
    kind: str = Field(default="other", sa_column_kwargs={"server_default": "other"})
    # "ready" unless made by `company.pipeline.create_document`, which queues it:
    # rows written directly (and rows made before the knowledge base) hold text already.
    status: str = Field(default="ready", index=True, sa_column_kwargs={"server_default": "ready"})
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    progress: dict = _json_added()
    page_count: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    row_count: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    uploaded_by: str | None = None
    processed_at: datetime | None = None
    extraction: dict = _json_added()
    text_pages: list = _json("list")
    tables: list = _json_added("list")
    created_at: datetime = Field(default_factory=utcnow)


class ProjectSourceSetting(SQLModel, table=True):
    """Whether one project uses one company document; a missing row means it does.

    Switching a source off hides the document's passages, entities and rule
    list from that project's agents (the opt-out of the company library).
    """

    project_id: str = Field(primary_key=True, foreign_key="project.id")
    document_id: str = Field(primary_key=True, index=True, foreign_key="companydocument.id")
    enabled: bool = True
    updated_at: datetime = Field(default_factory=utcnow)


class CompanyEntity(SQLModel, table=True):
    """One thing the company knows about: a standard, clause, element type, product...

    A node of the company context graph. Extraction proposes entities and
    people confirm, reject, rename or merge them. Entities are merged by
    (`type`, `key`): `key` is the normalised name (lower case, spaces
    collapsed, a standard's edition year dropped: "AS 1288-2021" ->
    "as 1288"). An entity merged into another keeps its row, with
    `merged_into` set, and is hidden everywhere.

    Attributes:
        type: One of `ENTITY_TYPES`.
        aliases: Other names seen for it, e.g. ["AS1288", "AS 1288-2021"].
        attributes: Details, e.g. a spreadsheet row's columns.
        status: "proposed", "confirmed" or "rejected".
        origin: Who made it: "ai", "structural" or "person".
        confidence: How sure extraction was, 0 to 1 (1 for a person's).
        mention_count: How many quotes back it (its own mentions).
    """

    __table_args__ = (
        # One live entity per type and key in a workspace; merged rows step aside.
        Index(
            "uq_companyentity_workspace_type_key",
            "workspace_id",
            "type",
            "key",
            unique=True,
            postgresql_where=text("merged_into IS NULL"),
            sqlite_where=text("merged_into IS NULL"),
        ),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str = Field(index=True, foreign_key="workspace.id")
    type: str = Field(index=True)
    name: str
    key: str = Field(index=True)
    aliases: list = _json("list")
    description: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    attributes: dict = _json()
    status: str = Field(default="proposed", index=True)
    origin: str = "ai"
    confidence: float = 0.5
    mention_count: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    merged_into: str | None = Field(default=None, index=True)


class CompanyRelation(SQLModel, table=True):
    """A typed link between two company entities, e.g. clause -part_of-> standard."""

    __table_args__ = (
        UniqueConstraint("source_id", "type", "target_id", name="uq_companyrelation_triple"),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str = Field(index=True, foreign_key="workspace.id")
    source_id: str = Field(index=True, foreign_key="companyentity.id")
    target_id: str = Field(index=True, foreign_key="companyentity.id")
    type: str  # one of RELATION_TYPES
    status: str = Field(default="proposed", index=True)
    origin: str = "ai"
    confidence: float = 0.5
    created_at: datetime = Field(default_factory=utcnow)


class EntityMention(SQLModel, table=True):
    """The evidence: a quote in a company document that backs an entity or a relation.

    The quote (at most 300 characters) is found word for word in the
    document's text; a proposal whose quote is not found is dropped. A
    mention that backs a relation has `relation_id` set and `entity_id` set
    to the relation's source entity.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    entity_id: str = Field(index=True, foreign_key="companyentity.id")
    relation_id: str | None = Field(default=None, index=True, foreign_key="companyrelation.id")
    document_id: str = Field(index=True, foreign_key="companydocument.id")
    page: int = 1
    line: int = 1
    quote: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class ReviewPattern(SQLModel, table=True):
    """A problem reviewers keep flagging, learned from the comments of past reviews.

    Comments read from past reviews (`ReviewComment`) are grouped into
    patterns, by a model or offline by keywords and word overlap
    (`company.patterns`). Each pattern has a suggested check: a company rule
    in the workspace's "Past review checks" list, either a lookup with an
    existing check plan (switched on) or a judged rule (switched off until a
    person turns it on).

    Attributes:
        workspace_id: The company it belongs to.
        key: The recurring problem's stable name from the offline title table,
            e.g. "schedule.tag-not-scheduled"; None for a pattern with no
            table entry. New comments with the same key join the pattern.
        title: A general title in plain words, e.g. "Window and door tags
            missing from the schedule".
        description: One or two sentences: what reviewers ask for.
        category: One of `PATTERN_CATEGORIES`, e.g. "schedule".
        comment_count: Comments in the pattern.
        project_count: Different past projects they came from.
        reviewer_roles: Roles that raised it, most frequent first, e.g.
            ["certifier", "builder"].
        rule_id: Its suggested check (a company rule); None if it has none.
            Patterns with the same lookup check share one rule.
        check_kind: "lookup" or "judged"; None without a rule.
        origin: "ai" (grouped by a model) or "grouped" (offline grouping).
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str = Field(index=True, foreign_key="workspace.id")
    key: str | None = Field(default=None, index=True)
    title: str
    description: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    category: str = "other"
    comment_count: int = 0
    project_count: int = 0
    reviewer_roles: list = _json("list")
    rule_id: str | None = Field(default=None, index=True)  # no foreign key: a rule may be deleted
    check_kind: str | None = None
    origin: str = "grouped"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ReviewComment(SQLModel, table=True):
    """One comment read from a past review: a PDF markup, a letter item or a register row.

    Attributes:
        workspace_id: The company it belongs to (its document's workspace).
        document_id: The past review it was read from.
        position: Its order within the document, from 0 (page, then reading
            order), so a viewer can step through a file's comments.
        number: The reviewer's numbering, e.g. "4" or "RFI 12"; None if none.
        page: The page it is on (a letter's page; a register: the worksheet).
        sheet_number: The sheet it is about, e.g. "A-501", from the page's
            title block, the text of the item, or a register's Sheet column.
        sheet_title: The sheet's title from its title block, if read.
        project_name: The past project, from the title block, the letter or
            a register's Project column.
        rect: The markup's box `[x0, y0, x1, y1]` in PDF points (origin
            top-left, y down); None for letters and registers.
        markup_kind: One of `MARKUP_KINDS`.
        reviewer: The markup's author or the letter's sender, as written.
        reviewer_role: One of `REVIEWER_ROLES`.
        text: The comment as written (replies joined after it).
        target_text: The drawing text under or pointed at by the markup, e.g.
            "W5"; None if none was found.
        response: A register's Response column, if any.
        status_in_source: e.g. "Closed" in a register.
        commented_at: When the reviewer wrote it, if known.
        pattern_id: The recurring problem it belongs to.
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str = Field(index=True, foreign_key="workspace.id")
    document_id: str = Field(index=True, foreign_key="companydocument.id")
    position: int = 0
    number: str | None = None
    page: int = 1
    sheet_number: str | None = None
    sheet_title: str | None = None
    project_name: str | None = None
    rect: list | None = _json_nullable()
    markup_kind: str = "note"
    reviewer: str = ""
    reviewer_role: str = "other"
    text: str = Field(sa_column=Column(Text, nullable=False))
    target_text: str | None = None
    response: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    status_in_source: str | None = None
    commented_at: datetime | None = None
    pattern_id: str | None = Field(default=None, index=True, foreign_key="reviewpattern.id")
    created_at: datetime = Field(default_factory=utcnow)


class Run(SQLModel, table=True):
    """One review run or cross-discipline check."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    kind: str = "review"  # "review" | "cross_discipline"
    agent_ids: list = _json("list")
    scope: dict = _json()
    status: str = "running"  # "running" | "finished" | "stopped" | "failed"
    visitor_id: str | None = Field(default=None, index=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    report: dict = _json()


class CheckResult(SQLModel, table=True):
    """The outcome of one rule on one sheet (or the whole project) in one run."""

    id: str = Field(default_factory=new_id, primary_key=True)
    run_id: str = Field(index=True, foreign_key="run.id")
    rule_id: str | None = Field(default=None, index=True)
    agent_id: str
    sheet_revision_id: str | None = None
    status: str  # "passed" | "flagged" | "not_applicable" | "not_completed"
    detail: str = ""


class Finding(SQLModel, table=True):
    """One issue pinned to one or more places, raised by an agent or a person.

    `evidence` is a list of evidence items:
        {"sheet_revision_id": str, "bbox_pt": [x0, y0, x1, y1],
         "bbox_mm": [x0, y0, x1, y1] | None, "element_id": str | None,
         "quote": str | None, "label": str | None}
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    run_id: str | None = Field(default=None, index=True)
    author_kind: str = "agent"  # "agent" | "user"
    author_id: str  # agent id, or the person's display name
    rule_id: str | None = None
    rule_key: str | None = None
    kind: str = "rule"  # "rule" | "mismatch" | "review_needed" | "possible_effect" | "manual"
    title: str
    body: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    evidence: list = _json("list")
    severity: str = "check"  # "info" | "check" | "warning"
    confidence: float = 1.0
    status: str = Field(default="open", index=True)
    status_by: str | None = None
    status_at: datetime | None = None
    model_served: str | None = None
    fingerprint: str = Field(default="", index=True)
    source_document_id: str | None = None
    source_page: int | None = None
    source_quote: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    notice_id: str | None = None
    notice_status: str | None = None  # "draft" | "approved" | "discarded" (R18.6)
    number: int | None = Field(default=None, index=True)  # issue number within the project
    recommendation: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    assignee: str | None = None  # who is asked to look at it, e.g. "Structural engineer"
    feedback: str | None = None  # "up" | "down": was the finding useful
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Comment(SQLModel, table=True):
    """One comment in a finding's thread."""

    id: str = Field(default_factory=new_id, primary_key=True)
    finding_id: str = Field(index=True, foreign_key="finding.id")
    author_name: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class Notice(SQLModel, table=True):
    """A drafted message to a consultant. The system never sends it (R18.5)."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    run_id: str | None = None
    to_discipline: str
    subject: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    status: str = "draft"  # "draft" | "approved" | "discarded"
    finding_ids: list = _json("list")
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class LlmCall(SQLModel, table=True):
    """One model request: purpose, served model, timing and tokens. No content."""

    id: str = Field(default_factory=new_id, primary_key=True)
    run_id: str | None = Field(default=None, index=True)
    purpose: str
    model_served: str | None = None
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    status: str = "ok"  # "ok" | "failed" | "offline"
    created_at: datetime = Field(default_factory=utcnow)


class Measurement(SQLModel, table=True):
    """A measurement a user kept on a sheet (R7.3)."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, foreign_key="project.id")
    sheet_revision_id: str = Field(index=True, foreign_key="sheetrevision.id")
    kind: str = "length"  # "length" | "area"
    points_pt: list = _json("list")
    value: float = 0.0  # mm for length, m2 for area
    dx_mm: float | None = None
    dy_mm: float | None = None
    author_name: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class KnowledgeChunk(SQLModel, table=True):
    """One searchable passage of the knowledge base, with its embedding.

    A chunk is a piece of text plus where it came from: a note or schedule row
    on a sheet, a line of a company document, an issue, or a lesson. Search
    finds chunks by meaning and by words, then follows the links of the
    element or issue a chunk came from (graph expansion).

    source_kind: "element" (a tag, schedule row, note, title field, reference
    or dimension on a sheet), "company_document", "review_comment" (a
    comment read from a past review), "issue", "lesson".
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True)
    project_id: str | None = Field(default=None, index=True)
    source_kind: str = Field(index=True)
    source_id: str = Field(index=True)  # element id, company document id, finding id, lesson id
    sheet_revision_id: str | None = Field(default=None, index=True)
    title: str = ""  # a short label for results, e.g. "A-501 window schedule, row W3"
    text: str = Field(sa_column=Column(Text, nullable=False))
    meta: dict = _json()  # e.g. {"sheet_number": "A-501", "page": 1, "line": 3, "tag": "W3"}
    embedding: list | None = Field(default=None, sa_column=Column(EmbeddingType, nullable=True))
    embedding_model: str = ""
    content_hash: str = Field(default="", index=True)  # skip re-embedding unchanged text
    created_at: datetime = Field(default_factory=utcnow)


class Lesson(SQLModel, table=True):
    """A lesson learned from past issues, kept in the workspace's knowledge base.

    status: "new" (proposed, not yet reviewed by a person), "accepted", "archived".
    """

    id: str = Field(default_factory=new_id, primary_key=True)
    workspace_id: str | None = Field(default=None, index=True)
    project_id: str | None = Field(default=None, index=True)  # where it was first seen
    title: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    takeaways: list = _json(
        "list"
    )  # ["Check every door tag against the schedule before issue", ...]
    finding_ids: list = _json("list")  # the issues it was drawn from
    rule_key: str | None = None  # the rule those issues came from, if one
    source_document_ids: list = _json("list")  # guidelines it relates to
    status: str = Field(default="new", index=True)
    created_by: str = "agent"  # "agent" or the person's display name
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
