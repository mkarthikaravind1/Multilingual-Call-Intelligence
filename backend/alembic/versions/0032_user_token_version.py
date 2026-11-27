"""a token version on each user, so signing out ends the user's sessions

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-27

Signing out only cleared the browser: a copied token kept working until it
expired, and could be refreshed for up to AUTH_SESSION_MAX_HOURS. Each token
now carries the user's token_version; POST /auth/logout raises it by one,
and tokens with an older number are refused. Existing tokens carry none and
count as 0, so no one is signed out by this migration.
"""
from alembic import op
import sqlalchemy as sa

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
