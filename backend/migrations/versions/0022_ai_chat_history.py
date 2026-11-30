"""Persist AI assistant conversations for each user."""

from alembic import op
import sqlalchemy as sa

revision = "0022_ai_chat_history"
down_revision = "0021_course_library_details"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("ai_chat_sessions"):
        op.create_table(
            "ai_chat_sessions",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("programme_id", sa.Uuid(), nullable=True),
            sa.Column("title", sa.String(length=120), nullable=False),
            sa.Column("messages", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["programme_id"], ["programmes.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("ai_chat_sessions")}
    if "ix_ai_chat_sessions_user_id" not in indexes:
        op.create_index("ix_ai_chat_sessions_user_id", "ai_chat_sessions", ["user_id"], unique=False)
    if "ix_ai_chat_sessions_user_updated" not in indexes:
        op.create_index(
            "ix_ai_chat_sessions_user_updated",
            "ai_chat_sessions",
            ["user_id", "updated_at"],
            unique=False,
        )


def downgrade() -> None:
    op.drop_index("ix_ai_chat_sessions_user_updated", table_name="ai_chat_sessions")
    op.drop_index("ix_ai_chat_sessions_user_id", table_name="ai_chat_sessions")
    op.drop_table("ai_chat_sessions")
