"""key feedback by query instead of upload

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30

Keyword-only searches have no upload row, so feedback, undo and page paging are keyed
by the query that produced the pool. Existing rows keep their upload_id and are
backfilled with the newest query for that upload, preserving the old lookup rule.
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rerank_feedback", sa.Column("query_id", sa.Integer(), nullable=True))
    op.execute(
        """
        UPDATE rerank_feedback
        SET query_id = (
            SELECT queries.id FROM queries
            WHERE queries.upload_id = rerank_feedback.upload_id
            ORDER BY queries.id DESC LIMIT 1
        )
        """
    )
    op.create_index("ix_rerank_feedback_query_id", "rerank_feedback", ["query_id"])


def downgrade():
    op.drop_index("ix_rerank_feedback_query_id", table_name="rerank_feedback")
    op.drop_column("rerank_feedback", "query_id")
