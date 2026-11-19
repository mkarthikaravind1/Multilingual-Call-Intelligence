"""short SMS phrases on each call summary

Revision ID: 0028
Revises: 0027
Create Date: 2026-10-28

A DLT-approved SMS template only lets short slots change, so the summary
keeps the customer's concern and the next step as short English phrases
(about 30 characters each). Summaries made before this have none: the SMS
falls back to the complaint category and the first promised action.
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "post_call_summaries",
        sa.Column("sms_concern", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "post_call_summaries",
        sa.Column("sms_next_step", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("post_call_summaries", "sms_next_step")
    op.drop_column("post_call_summaries", "sms_concern")
