"""add CANCELLED to callstatus enum

Revision ID: 005
Revises: 004
Create Date: 2026-12-23
"""
from alembic import op

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The model gained CANCELLED without a migration
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE callstatus ADD VALUE IF NOT EXISTS 'CANCELLED'")


def downgrade() -> None:
    # PostgreSQL cannot drop a single enum value; leaving it is harmless
    pass
