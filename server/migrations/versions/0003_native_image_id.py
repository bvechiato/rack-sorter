"""store the Vinted query-image id with each upload

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27

Native image seeding uploads the reference photo during /analyze. The returned id is
kept on the upload row so /fetch_initial and page fetches can reuse it; no image file
is persisted by this change.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_uploads", sa.Column("search_by_image_id", sa.String(), nullable=True))


def downgrade():
    with op.batch_alter_table("user_uploads") as batch_op:
        batch_op.drop_column("search_by_image_id")
