"""Import students and their parents from a CSV file."""
import csv
import io
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_faculty
from app.core.database import get_db
from app.models import Parent, Student, User
from app.schemas import ParentCreate, StudentCreate

router = APIRouter()


class ImportRequest(BaseModel):
    csv: str = Field(..., max_length=1_000_000)
    branch: str | None = Field(None, max_length=100)  # overrides the file


def _date(value: str) -> str:
    """Accept YYYY-MM-DD, or the DD-MM-YYYY / DD/MM/YYYY that Excel often writes."""
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError("date_of_birth must be YYYY-MM-DD or DD-MM-YYYY")


def _phone(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value)
    if re.fullmatch(r"\d{10}", digits):
        return "+91" + digits
    if re.fullmatch(r"91\d{10}", digits):
        return "+" + digits
    if re.fullmatch(r"\+\d{10,15}", digits):
        return digits
    raise ValueError("parent_phone is not a valid number")


@router.post("/import")
async def import_students(
    body: ImportRequest,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """Each row is saved fully or not at all. Existing students are not changed."""
    reader = csv.DictReader(io.StringIO(body.csv.lstrip("\ufeff")))
    required = {"student_id", "first_name", "last_name", "date_of_birth", "grade_level"}
    if not required <= set(reader.fieldnames or []):
        raise HTTPException(400, f"Columns required: {', '.join(sorted(required))}")

    result = {"students_added": 0, "parents_added": 0, "errors": []}
    for number, raw in enumerate(reader, start=2):
        row = {k: (v or "").strip() for k, v in raw.items() if k}
        if not any(row.values()):
            continue
        try:
            async with db.begin_nested():
                if not all(row[column] for column in required):
                    raise ValueError("a required value is empty")
                student = (await db.execute(
                    select(Student).where(
                        Student.student_id == row["student_id"],
                        Student.owner_id == db.info.get("user_id", getattr(current_user, "id", None))
                    )
                )).scalar_one_or_none()
                new_student = student is None
                if new_student:
                    data = StudentCreate(
                        student_id=row["student_id"], first_name=row["first_name"],
                        last_name=row["last_name"], date_of_birth=_date(row["date_of_birth"]),
                        grade_level=row["grade_level"], # blank branch: the uploader's own
                        department=body.branch or row.get("department")
                        or getattr(current_user, "department", None))
                    student = Student(**data.model_dump())
                    db.add(student)
                    await db.flush()

                new_parent = False
                if row.get("parent_phone"):
                    has_parent = (await db.execute(
                        select(Parent.id).where(Parent.student_id == student.id).limit(1)
                    )).first()
                    if not has_parent:
                        data = ParentCreate(
                            student_id=student.id,
                            first_name=row.get("parent_first_name") or "Parent",
                            last_name=row.get("parent_last_name") or row["last_name"],
                            relationship=(row.get("parent_relationship") or "guardian").lower(),
                            primary_phone=_phone(row["parent_phone"]),
                            is_primary_contact=True)
                        db.add(Parent(**data.model_dump()))
                        await db.flush()
                        new_parent = True
            result["students_added"] += new_student
            result["parents_added"] += new_parent
        except ValueError as e:
            message = e.errors()[0]["msg"] if hasattr(e, "errors") else str(e)
            result["errors"].append(f"Row {number}: {message}")
        except Exception:
            result["errors"].append(f"Row {number}: could not be saved")
    await db.commit()
    return result
