"""Automatic calls run in roll order, separately for each account."""
import uuid
from datetime import date, datetime

from sqlalchemy import select

from app.models import Attendance, Call, Parent, Student, User
from app.models.enums import AttendanceStatus, CallStatus, ParentRelationship, UserRole
from app.services.auto_caller import run_tick
from app.services.mock_provider import MockVoiceProvider

DAY = date(2001, 5, 5)


async def test_each_account_is_called_in_roll_order_once(db_session):
    owners = {}
    for name in ("a", "b"):
        owners[name] = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x",
                            full_name=name, role=UserRole.FACULTY)
    db_session.add_all(owners.values())
    await db_session.flush()

    ids = {}
    for name, roll in [("a", "R10"), ("a", "R2"), ("b", "R1")]:
        student = Student(owner_id=owners[name].id, student_id=roll, first_name=roll,
                          last_name="x", date_of_birth=date(2010, 1, 1), grade_level=8)
        db_session.add(student)
        await db_session.flush()
        db_session.add_all([
            Parent(student_id=student.id, first_name="p", last_name="q",
                   relationship=ParentRelationship.MOTHER, primary_phone="+910000000000"),
            Attendance(student_id=student.id, date=DAY, status=AttendanceStatus.ABSENT,
                       recorded_by=owners[name].id)])
        ids[student.id] = roll
    await db_session.commit()

    async def rolls_called():
        rows = (await db_session.execute(
            select(Call.student_id).where(Call.student_id.in_(ids)))).scalars().all()
        return sorted(ids[i] for i in rows)

    provider = MockVoiceProvider()
    assert await run_tick(db_session, provider, datetime(2001, 5, 5, 10, 39)) == 0
    assert await run_tick(db_session, provider, datetime(2001, 5, 5, 10, 40)) == 2
    assert await rolls_called() == ["R1", "R2"]
    # nothing new while a call is still going
    assert await run_tick(db_session, provider, datetime(2001, 5, 5, 10, 41)) == 0

    for call in (await db_session.execute(
            select(Call).where(Call.student_id.in_(ids)))).scalars():
        call.status = CallStatus.COMPLETED
    await db_session.commit()
    assert await run_tick(db_session, provider, datetime(2001, 5, 5, 10, 45)) == 1
    assert await rolls_called() == ["R1", "R10", "R2"]
    assert await run_tick(db_session, provider, datetime(2001, 5, 5, 11, 0)) == 0
