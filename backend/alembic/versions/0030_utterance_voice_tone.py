"""how each line sounded: a voice cue and the numbers behind it

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-26

voice_cue is calm, raised or agitated (NULL before the speaker has a usual
voice to compare with); voice_features holds pitch, loudness and speaking
rate and how far each is from the speaker's usual (NULL when the line was
not measured). sentiment_voice_adjusted marks a line whose tone an
agitated voice moved from neutral to negative. Lines from before this have
none of it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("utterances", sa.Column("voice_cue", sa.String(length=16), nullable=True))
    op.add_column("utterances", sa.Column("voice_features", sa.JSON(), nullable=True))
    op.add_column(
        "utterances",
        sa.Column(
            "sentiment_voice_adjusted", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    op.drop_column("utterances", "sentiment_voice_adjusted")
    op.drop_column("utterances", "voice_features")
    op.drop_column("utterances", "voice_cue")
