"""Company knowledge base: company-wide documents, the context graph, company rule lists.

`docs/company-knowledge.md` section 2. A workspace is the company: its
documents, entities and rule lists apply to every project in it.

    - `companydocument`: gains `workspace_id` (backfilled from its project),
      a nullable `project_id` (null = the company library; set = one project
      only), and its processing state: `kind`, `status`, `error`,
      `progress`, `page_count`, `row_count`, `uploaded_by`, `processed_at`,
      `extraction` and, for spreadsheets, `tables`. Rows made before this
      migration were checklists read in one go, so they become
      `kind="standard"`, `status="ready"`.
    - `rulelist` and `rule`: gain `workspace_id` (backfilled) and a nullable
      `project_id` (null = a company list, used by every project).
    - `projectsourcesetting`: a project switching one company document off.
    - `companyentity`, `companyrelation`, `entitymention`: the company
      context graph and the quotes that back it. One live entity per
      (`workspace_id`, `type`, `key`): a partial unique index leaves merged
      entities out.

The column changes go through `batch_alter_table`, so they would also run on
SQLite; this project's SQLite databases are upgraded at start-up instead
(`db.init_db`), because `migrations/env.py` migrates Postgres only.

Downgrading deletes what only the new schema can hold: company-wide
documents and company rule lists (with their rules), switches, and the whole
graph. Project documents and project rules are kept.

Revision: 0003
Follows: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _backfill_workspace(table: str) -> None:
    op.execute(
        f'UPDATE "{table}" SET workspace_id = (SELECT p.workspace_id FROM project p '
        f'WHERE p.id = "{table}".project_id) '
        "WHERE workspace_id IS NULL AND project_id IS NOT NULL"
    )


def upgrade() -> None:
    """Add the company columns, backfill them, and create the graph tables."""
    with op.batch_alter_table("companydocument") as batch:
        batch.add_column(sa.Column("workspace_id", sa.String(), nullable=True))
        batch.add_column(sa.Column("kind", sa.String(), server_default="other", nullable=False))
        batch.add_column(sa.Column("status", sa.String(), server_default="ready", nullable=False))
        batch.add_column(sa.Column("error", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("progress", sa.JSON(), server_default=sa.text("'{}'"), nullable=False)
        )
        batch.add_column(sa.Column("page_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("row_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("uploaded_by", sa.String(), nullable=True))
        batch.add_column(sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column("extraction", sa.JSON(), server_default=sa.text("'{}'"), nullable=False)
        )
        batch.add_column(
            sa.Column("tables", sa.JSON(), server_default=sa.text("'[]'"), nullable=False)
        )
        batch.alter_column("project_id", existing_type=sa.String(), nullable=True)
        batch.create_index(
            batch.f("ix_companydocument_workspace_id"), ["workspace_id"], unique=False
        )
        batch.create_index(batch.f("ix_companydocument_status"), ["status"], unique=False)
        batch.create_foreign_key(
            "companydocument_workspace_id_fkey", "workspace", ["workspace_id"], ["id"]
        )
    for table in ("rulelist", "rule"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("workspace_id", sa.String(), nullable=True))
            batch.alter_column("project_id", existing_type=sa.String(), nullable=True)
            batch.create_index(batch.f(f"ix_{table}_workspace_id"), ["workspace_id"], unique=False)
            batch.create_foreign_key(
                f"{table}_workspace_id_fkey", "workspace", ["workspace_id"], ["id"]
            )

    for table in ("companydocument", "rulelist", "rule"):
        _backfill_workspace(table)
    op.execute(
        "UPDATE companydocument SET kind = 'standard', processed_at = created_at, "
        "page_count = json_array_length(text_pages) WHERE processed_at IS NULL"
    )

    op.create_table(
        "projectsourcesetting",
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["companydocument.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.PrimaryKeyConstraint("project_id", "document_id"),
    )
    op.create_index(
        op.f("ix_projectsourcesetting_document_id"),
        "projectsourcesetting",
        ["document_id"],
        unique=False,
    )
    op.create_table(
        "companyentity",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("attributes", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("mention_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merged_into", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("key", "merged_into", "status", "type", "workspace_id"):
        op.create_index(op.f(f"ix_companyentity_{column}"), "companyentity", [column], unique=False)
    op.create_index(
        "uq_companyentity_workspace_type_key",
        "companyentity",
        ["workspace_id", "type", "key"],
        unique=True,
        postgresql_where=sa.text("merged_into IS NULL"),
        sqlite_where=sa.text("merged_into IS NULL"),
    )
    op.create_table(
        "companyrelation",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["companyentity.id"]),
        sa.ForeignKeyConstraint(["target_id"], ["companyentity.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "type", "target_id", name="uq_companyrelation_triple"),
    )
    for column in ("source_id", "status", "target_id", "workspace_id"):
        op.create_index(
            op.f(f"ix_companyrelation_{column}"), "companyrelation", [column], unique=False
        )
    op.create_table(
        "entitymention",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("entity_id", sa.String(), nullable=False),
        sa.Column("relation_id", sa.String(), nullable=True),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["companydocument.id"]),
        sa.ForeignKeyConstraint(["entity_id"], ["companyentity.id"]),
        sa.ForeignKeyConstraint(["relation_id"], ["companyrelation.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("document_id", "entity_id", "relation_id"):
        op.create_index(op.f(f"ix_entitymention_{column}"), "entitymention", [column], unique=False)


def downgrade() -> None:
    """Drop the graph tables and company columns; company-wide rows are deleted."""
    for column in ("relation_id", "entity_id", "document_id"):
        op.drop_index(op.f(f"ix_entitymention_{column}"), table_name="entitymention")
    op.drop_table("entitymention")
    for column in ("workspace_id", "target_id", "status", "source_id"):
        op.drop_index(op.f(f"ix_companyrelation_{column}"), table_name="companyrelation")
    op.drop_table("companyrelation")
    op.drop_index("uq_companyentity_workspace_type_key", table_name="companyentity")
    for column in ("workspace_id", "type", "status", "merged_into", "key"):
        op.drop_index(op.f(f"ix_companyentity_{column}"), table_name="companyentity")
    op.drop_table("companyentity")
    op.drop_index(op.f("ix_projectsourcesetting_document_id"), table_name="projectsourcesetting")
    op.drop_table("projectsourcesetting")

    # What the older schema cannot hold: company lists and company-wide documents.
    op.execute(
        'DELETE FROM "rule" WHERE project_id IS NULL OR rule_list_id IN '
        "(SELECT id FROM rulelist WHERE project_id IS NULL)"
    )
    op.execute("DELETE FROM rulelist WHERE project_id IS NULL")
    op.execute("DELETE FROM companydocument WHERE project_id IS NULL")

    for table in ("rule", "rulelist"):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"{table}_workspace_id_fkey", type_="foreignkey")
            batch.drop_index(batch.f(f"ix_{table}_workspace_id"))
            batch.alter_column("project_id", existing_type=sa.String(), nullable=False)
            batch.drop_column("workspace_id")
    with op.batch_alter_table("companydocument") as batch:
        batch.drop_constraint("companydocument_workspace_id_fkey", type_="foreignkey")
        batch.drop_index(batch.f("ix_companydocument_status"))
        batch.drop_index(batch.f("ix_companydocument_workspace_id"))
        batch.alter_column("project_id", existing_type=sa.String(), nullable=False)
        for column in (
            "tables",
            "extraction",
            "processed_at",
            "uploaded_by",
            "row_count",
            "page_count",
            "progress",
            "error",
            "status",
            "kind",
            "workspace_id",
        ):
            batch.drop_column(column)
