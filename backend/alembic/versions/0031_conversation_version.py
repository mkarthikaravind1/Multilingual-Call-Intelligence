"""a version number on each call, so a save from an out-of-date copy is refused

Revision ID: 0031
Revises: 0029
Create Date: 2026-11-27

With more than one API instance, two of them could each read a call, add a
line and save it, and the second save deleted the first one's line. Each
save now raises the version by one, and only from the version it read.

Revises 0029: 0030 (the voice-tone column) is on another branch. When both
branches are merged, change down_revision below to "0030" so the two
migrations run one after the other (alembic otherwise reports two heads).
"""
from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("conversations", "version")
