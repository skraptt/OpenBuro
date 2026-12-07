"""email channel and inbound pipeline

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 11:23:15.946042
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUS_CK = "ck_inbound_items_inbound_status"
OLD_STATUSES = ("new", "classified", "linked", "actioned", "archived")
NEW_STATUSES = (*OLD_STATUSES, "failed")
PENDING_WHERE = sa.text("processed_at IS NULL AND status NOT IN ('failed', 'archived')")


def _status_check(values: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.create_table(
        "mailbox_cursors",
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=False),
        sa.Column("last_uid", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("source", name=op.f("pk_mailbox_cursors")),
    )
    jsonb = postgresql.JSONB(astext_type=sa.Text())
    columns = [
        sa.Column("attachment_text", sa.Text(), nullable=True),
        sa.Column("message_id", sa.String(length=500), nullable=True),
        sa.Column("in_reply_to", sa.String(length=500), nullable=True),
        sa.Column("references", jsonb, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("extracted", jsonb, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("suggested_matter_id", sa.Uuid(), nullable=True),
        sa.Column(
            "link_method",
            sa.Enum(
                "user",
                "thread",
                "file_number",
                "client_email",
                "suggestion",
                name="link_method",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
    ]
    for column in columns:
        op.add_column("inbound_items", column)
    # Server defaults were only needed to fill existing rows; the app sets the values.
    op.alter_column("inbound_items", "references", server_default=None)
    op.alter_column("inbound_items", "extracted", server_default=None)

    op.drop_constraint(op.f(STATUS_CK), "inbound_items", type_="check")
    op.create_check_constraint(
        op.f(STATUS_CK), "inbound_items", sa.text(_status_check(NEW_STATUSES))
    )

    # Items from before the pipeline existed were triaged by hand: do not queue them.
    op.execute("UPDATE inbound_items SET processed_at = now()")
    op.execute("UPDATE inbound_items SET link_method = 'user' WHERE matter_id IS NOT NULL")

    op.create_index(
        op.f("ix_inbound_items_message_id"), "inbound_items", ["message_id"], unique=False
    )
    op.create_index(
        "ix_inbound_items_pending",
        "inbound_items",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=PENDING_WHERE,
    )
    op.create_index(
        op.f("ix_inbound_items_suggested_matter_id"),
        "inbound_items",
        ["suggested_matter_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_inbound_items_suggested_matter_id_matters"),
        "inbound_items",
        "matters",
        ["suggested_matter_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_inbound_items_suggested_matter_id_matters"), "inbound_items", type_="foreignkey"
    )
    op.drop_index(op.f("ix_inbound_items_suggested_matter_id"), table_name="inbound_items")
    op.drop_index(
        "ix_inbound_items_pending", table_name="inbound_items", postgresql_where=PENDING_WHERE
    )
    op.drop_index(op.f("ix_inbound_items_message_id"), table_name="inbound_items")

    # 'failed' does not exist before this revision: such items go back to triage.
    op.execute("UPDATE inbound_items SET status = 'new' WHERE status = 'failed'")
    op.drop_constraint(op.f(STATUS_CK), "inbound_items", type_="check")
    op.create_check_constraint(
        op.f(STATUS_CK), "inbound_items", sa.text(_status_check(OLD_STATUSES))
    )

    for name in (
        "last_error",
        "next_attempt_at",
        "attempts",
        "processed_at",
        "link_method",
        "suggested_matter_id",
        "extracted",
        "summary",
        "references",
        "in_reply_to",
        "message_id",
        "attachment_text",
    ):
        op.drop_column("inbound_items", name)
    op.drop_table("mailbox_cursors")
