"""add brand column to rerank_feedback for brand-exclusion steering

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15

Brand exclusions are modelled as an append-only feedback lane alongside traits and
aesthetics (LESS excludes a brand, MORE restores it), so /rerank_batch, undo, and
top-24 display projection work without changing scraping or adding new endpoints.
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rerank_feedback", sa.Column("brand", sa.String(), nullable=True))


def downgrade():
    with op.batch_alter_table("rerank_feedback") as batch_op:
        batch_op.drop_column("brand")
