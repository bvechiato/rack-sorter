"""create sessions table for token-scoped search state

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

A session is the only thing a client token resolves to. It links the upload and
query rows created during a search and owns the page cursor, so those ids never
have to be sent by the client. No backfill: existing uploads and queries predate
tokens and are simply unreachable by token.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sessions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("upload_id", sa.Integer(), sa.ForeignKey("user_uploads.id"), nullable=True),
        sa.Column("query_id", sa.Integer(), sa.ForeignKey("queries.id"), nullable=True),
        sa.Column("page_cursor", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_fetch_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.String(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("last_seen_at", sa.String(), nullable=True),
        sa.Column("revoked_at", sa.String(), nullable=True),
    )
    op.create_index("ix_sessions_token_hash", "sessions", ["token_hash"], unique=True)


def downgrade():
    op.drop_index("ix_sessions_token_hash", table_name="sessions")
    op.drop_table("sessions")
