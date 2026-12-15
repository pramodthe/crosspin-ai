"""Accounts, sessions and workspace membership.

Adds the four tables of login and access control, and the owner of a
workspace:

    - `app_user`: one account (email in lower case, scrypt password hash) or
      guest. Named `app_user` because `user` is a reserved word in Postgres.
    - `session`: one signed-in browser; only the SHA-256 hash of its token.
    - `workspace_member`: who belongs to which workspace, as "owner" or
      "member". Belonging to a workspace is what gives access to it.
    - `auth_attempt`: recent sign-up, log-in and guest requests per hashed IP
      address, for the rate limit.
    - `workspace.owner_id`: who created the workspace; empty for older rows.

Workspaces made before this migration have no members, so with accounts on
nobody can open them until a member is added by hand, e.g.
`INSERT INTO workspace_member (workspace_id, user_id, role, created_at)
VALUES ('<workspace id>', '<user id>', 'owner', now())`.

Revision: 0002
Follows: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the account tables and add `workspace.owner_id`."""
    op.create_table(
        "app_user",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("is_guest", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_app_user_email"), "app_user", ["email"], unique=True)
    op.create_table(
        "auth_attempt",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("client_key", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_auth_attempt_client_key"), "auth_attempt", ["client_key"], unique=False
    )
    op.create_index(
        op.f("ix_auth_attempt_created_at"), "auth_attempt", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_auth_attempt_kind"), "auth_attempt", ["kind"], unique=False)
    op.create_table(
        "session",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_session_token_hash"), "session", ["token_hash"], unique=True)
    op.create_index(op.f("ix_session_user_id"), "session", ["user_id"], unique=False)
    op.create_table(
        "workspace_member",
        sa.Column("workspace_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspace.id"],
        ),
        sa.PrimaryKeyConstraint("workspace_id", "user_id"),
    )
    op.create_index(
        op.f("ix_workspace_member_user_id"), "workspace_member", ["user_id"], unique=False
    )
    op.add_column("workspace", sa.Column("owner_id", sa.String(), nullable=True))
    op.create_index(op.f("ix_workspace_owner_id"), "workspace", ["owner_id"], unique=False)
    op.create_foreign_key("workspace_owner_id_fkey", "workspace", "app_user", ["owner_id"], ["id"])


def downgrade() -> None:
    """Drop the account tables and `workspace.owner_id`; accounts are lost."""
    op.drop_constraint("workspace_owner_id_fkey", "workspace", type_="foreignkey")
    op.drop_index(op.f("ix_workspace_owner_id"), table_name="workspace")
    op.drop_column("workspace", "owner_id")
    op.drop_index(op.f("ix_workspace_member_user_id"), table_name="workspace_member")
    op.drop_table("workspace_member")
    op.drop_index(op.f("ix_session_user_id"), table_name="session")
    op.drop_index(op.f("ix_session_token_hash"), table_name="session")
    op.drop_table("session")
    op.drop_index(op.f("ix_auth_attempt_kind"), table_name="auth_attempt")
    op.drop_index(op.f("ix_auth_attempt_created_at"), table_name="auth_attempt")
    op.drop_index(op.f("ix_auth_attempt_client_key"), table_name="auth_attempt")
    op.drop_table("auth_attempt")
    op.drop_index(op.f("ix_app_user_email"), table_name="app_user")
    op.drop_table("app_user")
