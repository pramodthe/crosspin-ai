"""Initial schema: every table, the vector extension and the search indexes.

Creates the 21 tables of `index/models.py`,
turns on pgvector, and adds the two indexes knowledge search relies on:

    - `ix_knowledgechunk_embedding_hnsw`: nearest-neighbour search by cosine
      distance (`embedding <=> :query`).
    - `ix_knowledgechunk_fts`: full-text search over
      `to_tsvector('english', title || ' ' || text)`. A query must use that
      exact expression for Postgres to use the index.

Both indexes exist only here, not in the models (SQLite cannot hold them);
`migrations/env.py` keeps them out of autogenerate.

Revision: 0001
Follows: nothing (first migration)
"""

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the extension, the tables and the indexes."""
    # The vector type must exist before the table that uses it.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "knowledgechunk",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=True),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("sheet_revision_id", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(384), nullable=True),
        sa.Column("embedding_model", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_knowledgechunk_content_hash"), "knowledgechunk", ["content_hash"], unique=False
    )
    op.create_index(
        op.f("ix_knowledgechunk_project_id"), "knowledgechunk", ["project_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledgechunk_sheet_revision_id"),
        "knowledgechunk",
        ["sheet_revision_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_knowledgechunk_source_id"), "knowledgechunk", ["source_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledgechunk_source_kind"), "knowledgechunk", ["source_kind"], unique=False
    )
    op.create_index(
        op.f("ix_knowledgechunk_workspace_id"), "knowledgechunk", ["workspace_id"], unique=False
    )
    op.create_table(
        "lesson",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=True),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("takeaways", sa.JSON(), nullable=False),
        sa.Column("finding_ids", sa.JSON(), nullable=False),
        sa.Column("rule_key", sa.String(), nullable=True),
        sa.Column("source_document_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_lesson_project_id"), "lesson", ["project_id"], unique=False)
    op.create_index(op.f("ix_lesson_status"), "lesson", ["status"], unique=False)
    op.create_index(op.f("ix_lesson_workspace_id"), "lesson", ["workspace_id"], unique=False)
    op.create_table(
        "llmcall",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("purpose", sa.String(), nullable=False),
        sa.Column("model_served", sa.String(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_llmcall_run_id"), "llmcall", ["run_id"], unique=False)
    op.create_table(
        "workspace",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "project",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_demo_template", sa.Boolean(), nullable=False),
        sa.Column("copied_from_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspace.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_project_is_demo_template"), "project", ["is_demo_template"], unique=False
    )
    op.create_index(op.f("ix_project_workspace_id"), "project", ["workspace_id"], unique=False)
    op.create_table(
        "companydocument",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("blob_url", sa.String(), nullable=False),
        sa.Column("file_name", sa.String(), nullable=False),
        sa.Column("text_pages", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_companydocument_project_id"), "companydocument", ["project_id"], unique=False
    )
    op.create_table(
        "document",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("blob_url", sa.String(), nullable=False),
        sa.Column("file_name", sa.String(), nullable=False),
        sa.Column("discipline", sa.String(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_document_project_id"), "document", ["project_id"], unique=False)
    op.create_table(
        "finding",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("author_kind", sa.String(), nullable=False),
        sa.Column("author_id", sa.String(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=True),
        sa.Column("rule_key", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("status_by", sa.String(), nullable=True),
        sa.Column("status_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model_served", sa.String(), nullable=True),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("source_document_id", sa.String(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column("notice_id", sa.String(), nullable=True),
        sa.Column("notice_status", sa.String(), nullable=True),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column("recommendation", sa.Text(), nullable=True),
        sa.Column("assignee", sa.String(), nullable=True),
        sa.Column("feedback", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_finding_fingerprint"), "finding", ["fingerprint"], unique=False)
    op.create_index(op.f("ix_finding_number"), "finding", ["number"], unique=False)
    op.create_index(op.f("ix_finding_project_id"), "finding", ["project_id"], unique=False)
    op.create_index(op.f("ix_finding_run_id"), "finding", ["run_id"], unique=False)
    op.create_index(op.f("ix_finding_status"), "finding", ["status"], unique=False)
    op.create_table(
        "link",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("from_element_id", sa.String(), nullable=False),
        sa.Column("to_element_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("basis", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("cross_discipline", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_link_from_element_id"), "link", ["from_element_id"], unique=False)
    op.create_index(op.f("ix_link_project_id"), "link", ["project_id"], unique=False)
    op.create_index(op.f("ix_link_to_element_id"), "link", ["to_element_id"], unique=False)
    op.create_table(
        "notice",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("to_discipline", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("finding_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_notice_project_id"), "notice", ["project_id"], unique=False)
    op.create_table(
        "rulelist",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rulelist_project_id"), "rulelist", ["project_id"], unique=False)
    op.create_table(
        "run",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("agent_ids", sa.JSON(), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("visitor_id", sa.String(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_run_project_id"), "run", ["project_id"], unique=False)
    op.create_index(op.f("ix_run_visitor_id"), "run", ["visitor_id"], unique=False)
    op.create_table(
        "sheet",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("discipline", sa.String(), nullable=False),
        sa.Column("sheet_number", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sheet_project_id"), "sheet", ["project_id"], unique=False)
    op.create_index(op.f("ix_sheet_sheet_number"), "sheet", ["sheet_number"], unique=False)
    op.create_table(
        "checkresult",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=True),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("sheet_revision_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("detail", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["run.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_checkresult_rule_id"), "checkresult", ["rule_id"], unique=False)
    op.create_index(op.f("ix_checkresult_run_id"), "checkresult", ["run_id"], unique=False)
    op.create_table(
        "comment",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=False),
        sa.Column("author_name", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            ["finding.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_comment_finding_id"), "comment", ["finding_id"], unique=False)
    op.create_table(
        "rule",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("rule_list_id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("finding_template", sa.JSON(), nullable=False),
        sa.Column("interpretation", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        sa.Column("dry_run_count", sa.Integer(), nullable=True),
        sa.Column("source_document_id", sa.String(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.ForeignKeyConstraint(
            ["rule_list_id"],
            ["rulelist.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rule_project_id"), "rule", ["project_id"], unique=False)
    op.create_index(op.f("ix_rule_rule_list_id"), "rule", ["rule_list_id"], unique=False)
    op.create_table(
        "sheetrevision",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("sheet_id", sa.String(), nullable=True),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("discipline", sa.String(), nullable=False),
        sa.Column("revision", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("status_reason", sa.String(), nullable=True),
        sa.Column("scale_status", sa.String(), nullable=False),
        sa.Column("needs_confirmation", sa.Boolean(), nullable=False),
        sa.Column("revision_conflict", sa.Boolean(), nullable=False),
        sa.Column("width_pt", sa.Float(), nullable=False),
        sa.Column("height_pt", sa.Float(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("element_counts", sa.JSON(), nullable=False),
        sa.Column("layers", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["document.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sheet_id"],
            ["sheet.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_sheetrevision_document_id"), "sheetrevision", ["document_id"], unique=False
    )
    op.create_index(
        op.f("ix_sheetrevision_project_id"), "sheetrevision", ["project_id"], unique=False
    )
    op.create_index(op.f("ix_sheetrevision_sheet_id"), "sheetrevision", ["sheet_id"], unique=False)
    op.create_table(
        "element",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("sheet_revision_id", sa.String(), nullable=False),
        sa.Column("view_id", sa.String(), nullable=True),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("tag", sa.String(), nullable=True),
        sa.Column("tag_kind", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("bbox_pt", sa.JSON(), nullable=False),
        sa.Column("bbox_mm", sa.JSON(), nullable=True),
        sa.Column("position_mm", sa.JSON(), nullable=True),
        sa.Column("attributes", sa.JSON(), nullable=False),
        sa.Column("layer", sa.String(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sheet_revision_id"],
            ["sheetrevision.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_element_fingerprint"), "element", ["fingerprint"], unique=False)
    op.create_index(op.f("ix_element_project_id"), "element", ["project_id"], unique=False)
    op.create_index(
        op.f("ix_element_sheet_revision_id"), "element", ["sheet_revision_id"], unique=False
    )
    op.create_index(op.f("ix_element_tag"), "element", ["tag"], unique=False)
    op.create_index(op.f("ix_element_type"), "element", ["type"], unique=False)
    op.create_table(
        "measurement",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("sheet_revision_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("points_pt", sa.JSON(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("dx_mm", sa.Float(), nullable=True),
        sa.Column("dy_mm", sa.Float(), nullable=True),
        sa.Column("author_name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sheet_revision_id"],
            ["sheetrevision.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_measurement_project_id"), "measurement", ["project_id"], unique=False)
    op.create_index(
        op.f("ix_measurement_sheet_revision_id"), "measurement", ["sheet_revision_id"], unique=False
    )
    op.create_table(
        "snapgeometry",
        sa.Column("sheet_revision_id", sa.String(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["sheet_revision_id"],
            ["sheetrevision.id"],
        ),
        sa.PrimaryKeyConstraint("sheet_revision_id"),
    )
    op.create_table(
        "view",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("sheet_revision_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("bbox_pt", sa.JSON(), nullable=False),
        sa.Column("scale_denominator", sa.Float(), nullable=True),
        sa.Column("origin_pt", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["sheet_revision_id"],
            ["sheetrevision.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_view_sheet_revision_id"), "view", ["sheet_revision_id"], unique=False)

    # Search indexes, written by hand (see the module docstring).
    op.create_index(
        "ix_knowledgechunk_embedding_hnsw",
        "knowledgechunk",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_knowledgechunk_fts",
        "knowledgechunk",
        [sa.text("to_tsvector('english', title || ' ' || text)")],
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Drop every table and index. The vector extension stays installed."""
    op.drop_index("ix_knowledgechunk_fts", table_name="knowledgechunk")
    op.drop_index("ix_knowledgechunk_embedding_hnsw", table_name="knowledgechunk")
    op.drop_index(op.f("ix_view_sheet_revision_id"), table_name="view")
    op.drop_table("view")
    op.drop_table("snapgeometry")
    op.drop_index(op.f("ix_measurement_sheet_revision_id"), table_name="measurement")
    op.drop_index(op.f("ix_measurement_project_id"), table_name="measurement")
    op.drop_table("measurement")
    op.drop_index(op.f("ix_element_type"), table_name="element")
    op.drop_index(op.f("ix_element_tag"), table_name="element")
    op.drop_index(op.f("ix_element_sheet_revision_id"), table_name="element")
    op.drop_index(op.f("ix_element_project_id"), table_name="element")
    op.drop_index(op.f("ix_element_fingerprint"), table_name="element")
    op.drop_table("element")
    op.drop_index(op.f("ix_sheetrevision_sheet_id"), table_name="sheetrevision")
    op.drop_index(op.f("ix_sheetrevision_project_id"), table_name="sheetrevision")
    op.drop_index(op.f("ix_sheetrevision_document_id"), table_name="sheetrevision")
    op.drop_table("sheetrevision")
    op.drop_index(op.f("ix_rule_rule_list_id"), table_name="rule")
    op.drop_index(op.f("ix_rule_project_id"), table_name="rule")
    op.drop_table("rule")
    op.drop_index(op.f("ix_comment_finding_id"), table_name="comment")
    op.drop_table("comment")
    op.drop_index(op.f("ix_checkresult_run_id"), table_name="checkresult")
    op.drop_index(op.f("ix_checkresult_rule_id"), table_name="checkresult")
    op.drop_table("checkresult")
    op.drop_index(op.f("ix_sheet_sheet_number"), table_name="sheet")
    op.drop_index(op.f("ix_sheet_project_id"), table_name="sheet")
    op.drop_table("sheet")
    op.drop_index(op.f("ix_run_visitor_id"), table_name="run")
    op.drop_index(op.f("ix_run_project_id"), table_name="run")
    op.drop_table("run")
    op.drop_index(op.f("ix_rulelist_project_id"), table_name="rulelist")
    op.drop_table("rulelist")
    op.drop_index(op.f("ix_notice_project_id"), table_name="notice")
    op.drop_table("notice")
    op.drop_index(op.f("ix_link_to_element_id"), table_name="link")
    op.drop_index(op.f("ix_link_project_id"), table_name="link")
    op.drop_index(op.f("ix_link_from_element_id"), table_name="link")
    op.drop_table("link")
    op.drop_index(op.f("ix_finding_status"), table_name="finding")
    op.drop_index(op.f("ix_finding_run_id"), table_name="finding")
    op.drop_index(op.f("ix_finding_project_id"), table_name="finding")
    op.drop_index(op.f("ix_finding_number"), table_name="finding")
    op.drop_index(op.f("ix_finding_fingerprint"), table_name="finding")
    op.drop_table("finding")
    op.drop_index(op.f("ix_document_project_id"), table_name="document")
    op.drop_table("document")
    op.drop_index(op.f("ix_companydocument_project_id"), table_name="companydocument")
    op.drop_table("companydocument")
    op.drop_index(op.f("ix_project_workspace_id"), table_name="project")
    op.drop_index(op.f("ix_project_is_demo_template"), table_name="project")
    op.drop_table("project")
    op.drop_table("workspace")
    op.drop_index(op.f("ix_llmcall_run_id"), table_name="llmcall")
    op.drop_table("llmcall")
    op.drop_index(op.f("ix_lesson_workspace_id"), table_name="lesson")
    op.drop_index(op.f("ix_lesson_status"), table_name="lesson")
    op.drop_index(op.f("ix_lesson_project_id"), table_name="lesson")
    op.drop_table("lesson")
    op.drop_index(op.f("ix_knowledgechunk_workspace_id"), table_name="knowledgechunk")
    op.drop_index(op.f("ix_knowledgechunk_source_kind"), table_name="knowledgechunk")
    op.drop_index(op.f("ix_knowledgechunk_source_id"), table_name="knowledgechunk")
    op.drop_index(op.f("ix_knowledgechunk_sheet_revision_id"), table_name="knowledgechunk")
    op.drop_index(op.f("ix_knowledgechunk_project_id"), table_name="knowledgechunk")
    op.drop_index(op.f("ix_knowledgechunk_content_hash"), table_name="knowledgechunk")
    op.drop_table("knowledgechunk")
