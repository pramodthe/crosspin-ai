"""Past reviews: the comments read from them and the problems reviewers keep flagging.

`docs/company-knowledge-v2.md` section 2. Company knowledge is the Company
agent's brain, fed by requirements and past reviews:

    - `reviewpattern`: a recurring problem learned from past review comments
      (title, description, category, counts, the roles that raised it, its
      suggested check as a company rule, and how it was grouped).
    - `reviewcomment`: one comment read from a past review (a PDF markup, a
      letter item or a register row) with where it is, who wrote it, the
      drawing text it points at, and its pattern.

Nothing older changes shape: company documents keep their `kind` column,
which now also takes "requirements" and "past_review" (older kinds are
mapped to the two groups in code, `company.groups`).

Downgrading drops both tables and what only they explain: the search chunks
of review comments, the "Past review checks" rule lists with their rules, and
the two new kinds, which become the older "standard" and "past_project".

The same tables are made on SQLite by `db.init_db` (straight from the
models), because `migrations/env.py` migrates Postgres only; the operations
here are plain `create_table` and `create_index`, which SQLite also accepts.

Revision: 0004
Follows: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the review pattern and review comment tables."""
    op.create_table(
        "reviewpattern",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("comment_count", sa.Integer(), nullable=False),
        sa.Column("project_count", sa.Integer(), nullable=False),
        sa.Column("reviewer_roles", sa.JSON(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=True),
        sa.Column("check_kind", sa.String(), nullable=True),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("key", "rule_id", "workspace_id"):
        op.create_index(op.f(f"ix_reviewpattern_{column}"), "reviewpattern", [column], unique=False)
    op.create_table(
        "reviewcomment",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("number", sa.String(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("sheet_number", sa.String(), nullable=True),
        sa.Column("sheet_title", sa.String(), nullable=True),
        sa.Column("project_name", sa.String(), nullable=True),
        sa.Column("rect", sa.JSON(), nullable=True),
        sa.Column("markup_kind", sa.String(), nullable=False),
        sa.Column("reviewer", sa.String(), nullable=False),
        sa.Column("reviewer_role", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("target_text", sa.String(), nullable=True),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("status_in_source", sa.String(), nullable=True),
        sa.Column("commented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pattern_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["companydocument.id"]),
        sa.ForeignKeyConstraint(["pattern_id"], ["reviewpattern.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("document_id", "pattern_id", "workspace_id"):
        op.create_index(op.f(f"ix_reviewcomment_{column}"), "reviewcomment", [column], unique=False)


def downgrade() -> None:
    """Drop both tables, their search chunks and checks; map the new kinds back."""
    op.execute("DELETE FROM knowledgechunk WHERE source_kind = 'review_comment'")
    op.execute(
        'DELETE FROM "rule" WHERE rule_list_id IN '
        "(SELECT id FROM rulelist WHERE source = 'review_patterns')"
    )
    op.execute("DELETE FROM rulelist WHERE source = 'review_patterns'")
    op.execute("UPDATE companydocument SET kind = 'standard' WHERE kind = 'requirements'")
    op.execute("UPDATE companydocument SET kind = 'past_project' WHERE kind = 'past_review'")
    for column in ("workspace_id", "pattern_id", "document_id"):
        op.drop_index(op.f(f"ix_reviewcomment_{column}"), table_name="reviewcomment")
    op.drop_table("reviewcomment")
    for column in ("workspace_id", "rule_id", "key"):
        op.drop_index(op.f(f"ix_reviewpattern_{column}"), table_name="reviewpattern")
    op.drop_table("reviewpattern")
