"""Workspace switch for reading flattened title blocks with the vision model.

`workspace.vision_reading` (true by default): when a page has no text layer,
the reader may send a crop of its title block to the vision model
(`reader.vision`). Turned off, such pages are read by OCR on the server only.

Existing workspaces get true, the same as new ones. On SQLite the column is
added by `db.init_db` from the model, which carries the same server default.

Revision: 0005
Follows: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add `workspace.vision_reading`, on for every workspace."""
    op.add_column(
        "workspace",
        sa.Column("vision_reading", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    """Drop `workspace.vision_reading`."""
    op.drop_column("workspace", "vision_reading")
