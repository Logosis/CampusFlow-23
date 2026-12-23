"""Preserve the message sent with a notification request across retries."""
from alembic import op
import sqlalchemy as sa

revision = "m2_0004"
down_revision = "m2_0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("m2_notification", sa.Column("content_snapshot", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("m2_notification", "content_snapshot")
