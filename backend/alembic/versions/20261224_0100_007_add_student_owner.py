"""give every student an owning account

Revision ID: 007
Revises: 006
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("students", sa.Column("owner_id", sa.String(36), nullable=True))
    op.create_foreign_key("fk_students_owner", "students", "users", ["owner_id"], ["id"])
    op.create_index("ix_students_owner_id", "students", ["owner_id"])
    # Roll numbers are unique per account, not across the whole system
    op.drop_index("ix_students_student_id", table_name="students")
    op.create_index("ix_students_student_id", "students", ["student_id"])
    op.create_unique_constraint("uq_students_owner_student", "students", ["owner_id", "student_id"])
    # Keep earlier work: a student belongs to the first non-admin who marked them
    op.execute("""
        UPDATE students SET owner_id = (
            SELECT a.recorded_by FROM attendance a JOIN users u ON u.id = a.recorded_by
            WHERE a.student_id = students.id AND lower(u.role::text) <> 'admin'
            ORDER BY a.created_at LIMIT 1
        )
    """)


def downgrade() -> None:
    op.drop_constraint("uq_students_owner_student", "students")
    op.drop_index("ix_students_student_id", table_name="students")
    op.create_index("ix_students_student_id", "students", ["student_id"], unique=True)
    op.drop_index("ix_students_owner_id", table_name="students")
    op.drop_constraint("fk_students_owner", "students", type_="foreignkey")
    op.drop_column("students", "owner_id")
