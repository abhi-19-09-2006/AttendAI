"""Per-account data separation: faculty and staff see only students they added."""
from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.orm import Session, with_loader_criteria

from app.models import (
    AbsenceReport, Attendance, Call, CallCampaign, FollowUp, Parent, Student, User, UserRole
)

STUDENT_LINKED = (Parent, Attendance, Call, AbsenceReport, FollowUp)


def set_data_scope(db, user: User, view_user_id=None) -> None:
    # Only an admin may pick another account to view; others are ignored
    view = view_user_id if user.role == UserRole.ADMIN and isinstance(view_user_id, str) else None
    db.info["user_id"] = view or user.id
    db.info["owner_only"] = user.role != UserRole.ADMIN or bool(view)


def _own_student_ids(user_id: str):
    students = Student.__table__
    return select(students.c.id).where(students.c.owner_id == user_id)


@event.listens_for(Session, "do_orm_execute")
def _filter_reads(state):
    if not state.session.info.get("owner_only") or not state.is_select:
        return
    if state.is_column_load or state.is_relationship_load:
        return
    user_id = state.session.info["user_id"]
    state.statement = state.statement.options(
        with_loader_criteria(Student, Student.owner_id == user_id, include_aliases=True),
        with_loader_criteria(CallCampaign, CallCampaign.created_by == user_id, include_aliases=True),
        *[
            with_loader_criteria(model, model.student_id.in_(_own_student_ids(user_id)), include_aliases=True)
            for model in STUDENT_LINKED
        ],
    )


@event.listens_for(Session, "before_flush")
def _guard_inserts(session, flush_context, instances):
    user_id = session.info.get("user_id")
    if not user_id:
        return  # workers and webhooks act on any record
    for row in list(session.new):
        if isinstance(row, Student):
            row.owner_id = row.owner_id or user_id
        elif session.info.get("owner_only") and isinstance(row, STUDENT_LINKED):
            with session.no_autoflush:
                found = session.execute(
                    select(Student.id).where(Student.id == row.student_id)
                ).first()
            if not found:
                raise HTTPException(status_code=404, detail="Student not found")
