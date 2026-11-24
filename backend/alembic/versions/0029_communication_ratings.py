"""how the executive spoke on each call, as an AI model rated it

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-24

Politeness, clarity and empathy, each good, moderate or bad, an overall
grade and one line why. Calls made before this get theirs from the
background rating job (or `python -m app.cli rate-calls`).
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "communication_ratings",
        sa.Column("call_id", sa.String(), primary_key=True),
        sa.Column("overall", sa.String(), nullable=False),
        sa.Column("politeness", sa.String(), nullable=False),
        sa.Column("clarity", sa.String(), nullable=False),
        sa.Column("empathy", sa.String(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("model", sa.String(), nullable=False, server_default=""),
        sa.Column("rated_at", sa.Float(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("communication_ratings")
