"""Automatic absentee calls: one queue per faculty/staff account, in roll number order."""
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.config import settings
from app.core.db_worker import get_worker_session, run_async_task
from app.core.logging import get_logger
from app.models import Attendance, Call, Parent, Student
from app.models.enums import AttendanceStatus, CallStatus
from app.services.call_service import CallService
from app.services.vapi_provider import VapiProvider

logger = get_logger("auto_caller")

IN_PROGRESS = (CallStatus.PENDING, CallStatus.QUEUED, CallStatus.CALLING, CallStatus.ANSWERED)


def roll_order(roll: str):
    """R2 comes before R10."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.upper()) for p in re.split(r"(\d+)", roll) if p]


async def run_tick(session, provider, now: datetime) -> int:
    """Start at most one call per account. Returns how many were started."""
    if not time.fromisoformat(settings.AUTO_CALL_START) <= now.time() < time.fromisoformat(settings.AUTO_CALL_END):
        return 0

    today = now.date()
    rows = (await session.execute(
        select(Student.owner_id, Student.student_id, Student.id, Attendance.id)
        .join(Attendance, Attendance.student_id == Student.id)
        .where(Attendance.date == today, Attendance.status == AttendanceStatus.ABSENT,
               Student.is_active.is_(True))
    )).all()

    # A call that never reported back stops blocking the queue after this long
    recent = datetime.utcnow() - timedelta(seconds=settings.MAX_CALL_DURATION_SECONDS + 60)
    busy = set((await session.execute(
        select(Student.owner_id)
        .join(Call, Call.student_id == Student.id)
        .where(Call.status.in_(IN_PROGRESS), Call.created_at >= recent)
    )).scalars().all())

    # Each student is called once, whether that call was automatic or manual
    called = set((await session.execute(
        select(Attendance.student_id)
        .join(Call, Call.attendance_id == Attendance.id)
        .where(Attendance.date == today, Call.status != CallStatus.CANCELLED)
    )).scalars().all())

    started = 0
    for owner_id, roll, student_id, attendance_id in sorted(rows, key=lambda r: roll_order(r[1])):
        if owner_id in busy or student_id in called:
            continue
        parent = (await session.execute(
            select(Parent.id, Parent.primary_phone)
            .where(Parent.student_id == student_id)
            .order_by(Parent.is_primary_contact.desc())
            .limit(1)
        )).first()
        if not parent:
            logger.warning(f"Auto call skipped, no parent on record: student {student_id}")
            continue

        call = Call(student_id=student_id, parent_id=parent[0], attendance_id=attendance_id,
                    phone_number_called=parent[1], status=CallStatus.PENDING, max_retries=0)
        session.add(call)
        await session.commit()
        busy.add(owner_id)
        called.add(student_id)
        started += 1
        await CallService(session, provider).initiate_call(call.id)
    return started


async def _tick_now() -> int:
    async with get_worker_session() as session:
        return await run_tick(session, VapiProvider(), datetime.now(ZoneInfo(settings.AUTO_CALL_TIMEZONE)))


def auto_call_tick() -> int:
    """RQ job, queued every minute by the worker."""
    return run_async_task(_tick_now())
