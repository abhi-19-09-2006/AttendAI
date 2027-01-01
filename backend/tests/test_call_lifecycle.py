"""Regression tests for Vapi outcomes, stale events, data retention and retries."""
import hashlib
import hmac
import json
import uuid
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import AbsenceReport, Attendance, Call, FollowUp, Parent, Student, User
from app.models.enums import AttendanceStatus, CallStatus, ParentRelationship
from app.services.call_service import CallService
from app.services.mock_provider import MockVoiceProvider
from app.services.vapi_provider import VapiProvider


def report(reason, messages=None, call_id="vapi-1", correlation_id="local-1"):
    call = {"id": call_id, "status": "ended"}
    if correlation_id:
        call["metadata"] = {"correlation_id": correlation_id}
    return {"message": {"type": "end-of-call-report", "endedReason": reason,
                        "call": call, "artifact": {"messages": messages or []}}}


@pytest.mark.parametrize("reason,expected", [
    ("customer-busy", "busy"),
    ("customer-did-not-answer", "no-answer"),
    ("voicemail", "no-answer"),
    ("twilio-failed-to-connect-call", "failed"),
    ("customer-ended-call", "completed"),
])
def test_ended_reason_sets_outcome(reason, expected):
    assert VapiProvider().parse_webhook_payload(report(reason))["status"] == expected


def test_artifact_turns_become_transcript_without_system_prompt():
    parsed = VapiProvider().parse_webhook_payload(report("pipeline-error-x", [
        {"role": "system", "message": "secret prompt"},
        {"role": "user", "message": "She has a fever"},
    ]))
    assert parsed["transcript"] == "USER: She has a fever"
    assert parsed["status"] == "completed"  # parent spoke: do not call again


def test_status_update_reads_message_status():
    payload = {"message": {"type": "status-update", "status": "in-progress",
                           "call": {"id": "vapi-1", "status": "ringing"}}}
    assert VapiProvider().parse_webhook_payload(payload)["status"] == "in-progress"


@pytest.fixture
async def call(db_session):
    suffix = uuid.uuid4().hex[:8]
    student = Student(student_id=f"LC{suffix}", first_name="Test", last_name="Student",
                      date_of_birth=date(2010, 1, 1), grade_level=8)
    db_session.add(student)
    await db_session.flush()
    parent = Parent(student_id=student.id, first_name="Test", last_name="Parent",
                    relationship=ParentRelationship.MOTHER,
                    primary_phone="+10000000000", is_primary_contact=True)
    recorder = (await db_session.execute(select(User).limit(1))).scalar_one()
    attendance = Attendance(student_id=student.id, date=date(2001, 1, 1), recorded_by=recorder.id,
                            status=AttendanceStatus.ABSENT)
    db_session.add_all([parent, attendance])
    await db_session.flush()
    record = Call(student_id=student.id, parent_id=parent.id, attendance_id=attendance.id,
                  status=CallStatus.CALLING, phone_number_called=parent.primary_phone,
                  vapi_call_id=f"vapi-{suffix}", retry_count=0, max_retries=3)
    db_session.add(record)
    await db_session.commit()
    return record


async def followups(db_session, call):
    result = await db_session.execute(select(FollowUp).where(FollowUp.call_id == call.id))
    return result.scalars().all()


async def test_transcript_kept_when_extraction_crashes(db_session, call):
    service = CallService(db_session, MockVoiceProvider())
    service.ai_service.extract_absence_info = AsyncMock(side_effect=RuntimeError("down"))
    await service.process_call_completion(call.id, call.vapi_call_id, "completed", "User: fever")

    saved = (await db_session.execute(
        select(AbsenceReport).where(AbsenceReport.call_id == call.id))).scalar_one()
    assert saved.transcript == "User: fever"
    assert saved.confidence_score == 0.0
    assert await followups(db_session, call)


async def test_unreachable_parent_is_flagged(db_session, call):
    call.retry_count = call.max_retries
    await db_session.commit()
    service = CallService(db_session, MockVoiceProvider())
    await service.process_call_completion(call.id, call.vapi_call_id, "no-answer")

    assert call.status == CallStatus.UNREACHABLE
    assert len(await followups(db_session, call)) == 1


async def test_scheduled_retry_wakes_dispatcher(db_session, call):
    queue = MagicMock()
    with patch("app.core.rq_config.get_retry_queue", return_value=queue):
        service = CallService(db_session, MockVoiceProvider())
        await service.process_call_completion(call.id, call.vapi_call_id, "busy")
    queue.enqueue_at.assert_called_once()


async def test_corrected_attendance_cancels_call(db_session, call):
    attendance = await db_session.get(Attendance, call.attendance_id)
    attendance.status = AttendanceStatus.PRESENT
    provider = MagicMock()
    provider.create_call = AsyncMock()
    assert await CallService(db_session, provider).initiate_call(call.id) is False
    provider.create_call.assert_not_called()
    assert call.status == CallStatus.CANCELLED


def post_signed(client, payload):
    body = json.dumps(payload).encode()
    signature = hmac.new(b"lifecycle-secret", body, hashlib.sha256).hexdigest()
    with patch.object(settings, "VAPI_WEBHOOK_SECRET", "lifecycle-secret"):
        return client.post("/webhooks/vapi", content=body,
                           headers={"X-Vapi-Signature": signature,
                                    "Content-Type": "application/json"}).json()


async def test_stale_attempt_is_ignored(client, db_session, call):
    result = post_signed(client, report("customer-busy", call_id="old", correlation_id=call.id))
    assert result["reason"] == "stale_attempt"


async def test_matches_by_provider_id_without_metadata(client, db_session, call):
    result = post_signed(client, report("customer-ended-call", call_id=call.vapi_call_id,
                                        correlation_id=None))
    assert result == {"status": "processed", "correlation_id": call.id}


async def test_absentee_list_survives_duplicate_calls(db_session, call):
    from app.api.attendance import get_todays_absentees

    attendance = await db_session.get(Attendance, call.attendance_id)
    attendance.date = date.today()
    db_session.add(Call(student_id=call.student_id, parent_id=call.parent_id,
                        attendance_id=attendance.id, status=CallStatus.FAILED,
                        phone_number_called=call.phone_number_called))
    await db_session.commit()

    rows = await get_todays_absentees(current_user=None, db=db_session)
    assert any(r.attendance_id == attendance.id and r.has_call for r in rows)

    attendance.date = date(2001, 1, 1)  # do not leak into other tests
    await db_session.commit()


async def test_day_attendance_can_be_corrected(db_session, call):
    from app.api.attendance import save_day_attendance
    from app.schemas import AttendanceBulkCreate

    user = (await db_session.execute(select(User).limit(1))).scalar_one()

    async def save(status):
        data = AttendanceBulkCreate(records=[
            {"student_id": call.student_id, "date": date(2001, 2, 2), "status": status}])
        return (await save_day_attendance(data, current_user=user, db=db_session))[0]

    first = await save("absent")
    second = await save("present")
    assert first.id == second.id
    assert second.status == AttendanceStatus.PRESENT


def test_registration_needs_admin_once_users_exist(client):
    response = client.post("/api/auth/register", json={
        "email": "intruder@example.com", "password": "Intruder-pass-1!",
        "full_name": "Intruder", "role": "admin"})
    assert response.status_code == 401


async def test_csv_import_saves_good_rows_and_reports_bad_ones(db_session):
    from app.api.student_import import ImportRequest, import_students

    sid = f"CSV{uuid.uuid4().hex[:8]}"
    text = ("student_id,first_name,last_name,date_of_birth,grade_level,parent_phone\n"
            f"{sid},Asha,Rao,05-06-2012,8,9000000000\n"
            f"{sid}X,Bad,Phone,2012-01-01,8,123\n")
    result = await import_students(ImportRequest(csv=text), current_user=None, db=db_session)

    assert (result["students_added"], result["parents_added"]) == (1, 1)
    assert result["errors"][0].startswith("Row 3")
    rows = (await db_session.execute(
        select(Student).where(Student.student_id.like(f"{sid}%")))).scalars().all()
    assert [s.student_id for s in rows] == [sid]  # failed row left nothing behind


async def test_admin_deletes_unused_user_and_deactivates_one_with_history(db_session, call):
    from app.api.auth import delete_user
    from app.models.enums import UserRole

    admin = User(id=str(uuid.uuid4()), role=UserRole.ADMIN)  # acting admin, not saved
    unused = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x",
                  full_name="Unused", role=UserRole.FACULTY)
    used = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x",
                full_name="Used", role=UserRole.FACULTY)
    db_session.add_all([unused, used])
    await db_session.flush()
    attendance = await db_session.get(Attendance, call.attendance_id)
    attendance.recorded_by = used.id
    await db_session.commit()

    assert await delete_user(unused.id, current_user=admin, db=db_session) == {"result": "deleted"}
    assert await delete_user(used.id, current_user=admin, db=db_session) == {"result": "deactivated"}
