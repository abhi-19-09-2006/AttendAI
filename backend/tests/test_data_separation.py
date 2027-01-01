"""Faculty and staff accounts must never see or change each other's data."""
import base64
import json
import uuid
from datetime import date

from app.core.security import create_access_token
from app.main import app
from app.models import AbsenceReport, Call, FollowUp, User
from app.models.enums import (
    AbsenceCategory, CallStatus, FollowUpPriority, FollowUpType, UserRole
)


def account_id(headers):
    payload = headers["Authorization"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=="))["sub"]


async def make_user(db_session, role):
    user = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x",
                full_name="Sep", role=role)
    db_session.add(user)
    await db_session.commit()
    return {"Authorization": f"Bearer {create_access_token({'sub': user.id})}"}


async def test_each_account_has_its_own_students(client, db_session):
    first = await make_user(db_session, UserRole.FACULTY)
    second = await make_user(db_session, UserRole.STAFF)
    admin = await make_user(db_session, UserRole.ADMIN)
    student = {"student_id": "ROLL-1", "first_name": "A", "last_name": "B",
               "date_of_birth": "2012-01-01", "grade_level": 8}

    mine = client.post("/api/students", json=student, headers=first).json()
    today = str(date.today())
    absent = {"student_id": mine["id"], "date": today, "status": "absent"}
    assert client.post("/api/attendance", json=absent, headers=first).status_code == 201

    # A new account starts empty, everywhere
    assert client.get("/api/students", headers=second).json() == []
    assert client.get("/api/attendance", headers=second).json() == []
    assert client.get("/api/attendance/absentees/today", headers=second).json() == []
    assert client.get(f"/api/students/{mine['id']}", headers=second).status_code == 404

    # ...and cannot write to another account's student
    assert client.post("/api/attendance", json=absent, headers=second).status_code == 404
    bulk = client.post("/api/attendance/bulk", headers=second,
                       json={"records": [{**absent, "date": "2001-03-03"}]})
    assert bulk.status_code == 404
    assert client.put("/api/attendance/day", json={"records": [absent]}, headers=second).status_code == 404

    # The same roll number is fine in another account
    assert client.post("/api/students", json=student, headers=second).status_code == 201

    # Work is still there on the next request; admin sees both
    assert [s["id"] for s in client.get("/api/students", headers=first).json()] == [mine["id"]]
    seen = client.get("/api/students?search=ROLL-1", headers=admin).json()
    assert len(seen) == 2


async def test_no_endpoint_shows_another_accounts_records(client, db_session):
    first = await make_user(db_session, UserRole.FACULTY)
    second = await make_user(db_session, UserRole.FACULTY)

    def post(url, body):
        response = client.post(url, json=body, headers=first)
        assert response.status_code == 201, response.text
        return response.json()

    student = post("/api/students", {"student_id": "ISO-1", "first_name": "Iso", "last_name": "Lated",
                                     "date_of_birth": "2012-01-01", "grade_level": 8})
    parent = post("/api/parents", {"student_id": student["id"], "first_name": "P", "last_name": "Q",
                                   "relationship": "mother", "primary_phone": "+910000000000"})
    attendance = post("/api/attendance", {"student_id": student["id"], "date": str(date.today()),
                                          "status": "absent"})
    call = Call(student_id=student["id"], parent_id=parent["id"], attendance_id=attendance["id"],
                phone_number_called="+910000000000", status=CallStatus.COMPLETED)
    db_session.add(call)
    await db_session.flush()
    report = AbsenceReport(student_id=student["id"], call_id=call.id, attendance_id=attendance["id"],
                           reason="secret-reason", category=list(AbsenceCategory)[0],
                           confidence_score=0.2, follow_up_required=True)
    db_session.add(report)
    await db_session.flush()
    db_session.add(FollowUp(student_id=student["id"], call_id=call.id, type=FollowUpType.OTHER,
                            priority=FollowUpPriority.HIGH, description="secret-task"))
    await db_session.commit()

    secrets = [student["id"], parent["id"], call.id, "secret-"]
    urls = [path for path, ops in app.openapi()["paths"].items()
            if "get" in ops and "{" not in path and path.startswith("/api/")]
    assert len(urls) > 10
    for url in urls:
        response = client.get(url, headers=second)
        assert response.status_code < 500, f"{url}: {response.text}"
        assert not any(s in response.text for s in secrets), url
        if url.startswith("/api/analytics"):
            # Same figures as a brand-new account: nothing counted from others
            fresh = await make_user(db_session, UserRole.FACULTY)
            strip = lambda data: {k: v for k, v in data.items() if "generated" not in k} \
                if isinstance(data, dict) else data
            assert strip(response.json()) == strip(client.get(url, headers=fresh).json()), url

    for url in [f"/api/calls/{call.id}", f"/api/parents/{parent['id']}",
                f"/api/students/{student['id']}", f"/api/absence-reports/{report.id}"]:
        assert client.get(url, headers=second).status_code in (404, 405), url


async def test_admin_can_view_one_account_and_filter_by_branch(client, db_session):
    first = await make_user(db_session, UserRole.FACULTY)
    second = await make_user(db_session, UserRole.FACULTY)
    admin = await make_user(db_session, UserRole.ADMIN)
    base = {"first_name": "A", "last_name": "B", "date_of_birth": "2012-01-01", "grade_level": 8}
    for headers, roll, branch in [(first, "V-1", "CSE"), (first, "V-2", "ece"), (second, "V-3", "CSE")]:
        body = {**base, "student_id": roll, "department": branch}
        assert client.post("/api/students", json=body, headers=headers).status_code == 201
    first_id = account_id(first)

    def rolls(headers, query=""):
        return sorted(s["student_id"] for s in client.get(f"/api/students{query}", headers=headers).json())

    viewing = {**admin, "X-View-User": first_id}
    assert rolls(viewing) == ["V-1", "V-2"]
    assert rolls(viewing, "?department=ECE") == ["V-2"]
    assert client.get("/api/students/departments", headers=viewing).json() == ["CSE", "ECE"]
    # A faculty member cannot use the header to read someone else's data
    assert rolls({**second, "X-View-User": first_id}) == ["V-3"]


async def test_edit_rename_and_delete_stay_within_one_account(client, db_session):
    first = await make_user(db_session, UserRole.FACULTY)
    second = await make_user(db_session, UserRole.FACULTY)
    admin = await make_user(db_session, UserRole.ADMIN)
    base = {"first_name": "A", "last_name": "B", "date_of_birth": "2012-01-01",
            "grade_level": 8, "department": "MECH"}
    mine = client.post("/api/students", json={**base, "student_id": "E-1"}, headers=first).json()
    client.post("/api/students", json={**base, "student_id": "E-2"}, headers=second)
    client.post("/api/attendance", headers=first,
                json={"student_id": mine["id"], "date": "2001-04-04", "status": "absent"})

    assert client.delete(f"/api/students/{mine['id']}/permanent", headers=second).status_code == 404
    assert client.delete("/api/students/branch/MECH", headers=admin).status_code == 400
    edited = client.put(f"/api/students/{mine['id']}", json={"student_id": "E-9"}, headers=first)
    assert edited.json()["student_id"] == "E-9"
    assert client.put("/api/students/branch/mech?new_name=civil", headers=first).json() == {"renamed": 1}
    assert client.delete("/api/students/branch/CIVIL", headers=first).json() == {"deleted": 1}
    assert client.get("/api/students", headers=first).json() == []
    assert len(client.get("/api/students", headers=second).json()) == 1

    user_id = account_id(second)
    assert client.put(f"/api/auth/users/{user_id}", json={"full_name": "X"}, headers=first).status_code == 403
    changed = client.put(f"/api/auth/users/{user_id}", json={"full_name": "New Name"}, headers=admin)
    assert changed.json()["full_name"] == "New Name"
