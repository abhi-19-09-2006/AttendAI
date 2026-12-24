"""
Student management router.
"""
from sqlalchemy import delete
from app.models import AbsenceReport, Attendance, Call, FollowUp, Parent, UserRole
from app.models.call import CallAttempt
from app.models.job import Job
from sqlalchemy import func, or_
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.auth import require_faculty
from app.schemas import StudentResponse, StudentCreate, StudentUpdate
from app.repositories.student_repository import StudentRepository
from app.models import User, Student

router = APIRouter()


@router.post("", response_model=StudentResponse, status_code=status.HTTP_201_CREATED)
async def create_student(
    student_data: StudentCreate,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """
    Create a new student.

    - **student_id**: Unique student identifier
    - **first_name**: Student's first name
    - **last_name**: Student's last name
    - **date_of_birth**: Student's date of birth
    - **grade_level**: Grade level (1-12)
    """
    student_repo = StudentRepository(db)

    # Check if student ID already exists
    # Checked per account: other accounts may use the same roll number
    existing = await db.execute(
        select(Student.id).where(
            Student.student_id == student_data.student_id,
            Student.owner_id == db.info.get("user_id", current_user.id)
        ).limit(1)
    )
    if existing.first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Student ID already exists"
        )

    student = Student(
        **student_data.model_dump(),
        is_active=True
    )

    created_student = await student_repo.create(student)
    await db.commit()
    await db.refresh(created_student)

    return created_student


@router.get("", response_model=List[StudentResponse])
async def list_students(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    search: str = Query(None, description="Search by name or student ID"),
    department: str = Query(None, description="Only this branch"),
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """
    List all students with pagination and optional search.

    - **skip**: Number of records to skip
    - **limit**: Maximum number of records to return
    - **search**: Optional search query
    """
    student_repo = StudentRepository(db)

    if department:
        query = select(Student).where(func.upper(Student.department) == department.upper())
        if search:
            query = query.where(or_(
                Student.first_name.ilike(f"%{search}%"),
                Student.last_name.ilike(f"%{search}%"),
                Student.student_id.ilike(f"%{search}%")
            ))
        result = await db.execute(query.order_by(Student.student_id).offset(skip).limit(limit))
        return result.scalars().all()

    if search:
        students = await student_repo.search(search, skip=skip, limit=limit)
    else:
        students = await student_repo.get_multi(skip=skip, limit=limit)

    return students


def _require_one_account(db: AsyncSession, user: User):
    """An admin viewing everyone must not change a branch across all accounts."""
    if user.role == UserRole.ADMIN and not db.info.get("owner_only"):
        raise HTTPException(status_code=400, detail="Choose an account in 'Showing data of' first")


async def _in_branch(db: AsyncSession, name: str):
    result = await db.execute(select(Student).where(func.upper(Student.department) == name.upper()))
    return result.scalars().all()


async def _erase(db: AsyncSession, ids: list):
    """Permanently remove students and everything recorded about them."""
    calls = select(Call.id).where(Call.student_id.in_(ids))
    for statement in (
        delete(Job).where(Job.call_id.in_(calls)),
        delete(CallAttempt).where(CallAttempt.call_id.in_(calls)),
        delete(FollowUp).where(FollowUp.student_id.in_(ids)),
        delete(AbsenceReport).where(AbsenceReport.student_id.in_(ids)),
        delete(Call).where(Call.student_id.in_(ids)),
        delete(Attendance).where(Attendance.student_id.in_(ids)),
        delete(Parent).where(Parent.student_id.in_(ids)),
        delete(Student).where(Student.id.in_(ids)),
    ):
        await db.execute(statement.execution_options(synchronize_session=False))


@router.delete("/{student_id}/permanent")
async def delete_student_permanently(
    student_id: str,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    # This select is limited to the account's own students
    found = (await db.execute(select(Student.id).where(Student.id == student_id))).first()
    if not found:
        raise HTTPException(status_code=404, detail="Student not found")
    await _erase(db, [student_id])
    await db.commit()
    return {"deleted": 1}


@router.delete("/branch/{name}")
async def delete_branch(
    name: str,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    _require_one_account(db, current_user)
    ids = [s.id for s in await _in_branch(db, name)]
    if ids:
        await _erase(db, ids)
        await db.commit()
    return {"deleted": len(ids)}


@router.put("/branch/{name}")
async def rename_branch(
    name: str,
    new_name: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    _require_one_account(db, current_user)
    students = await _in_branch(db, name)
    for student in students:
        student.department = new_name.strip().upper()
    await db.commit()
    return {"renamed": len(students)}


@router.get("/departments", response_model=list[str])
async def list_departments(
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """Branches among the students this account can see."""
    result = await db.execute(select(func.upper(Student.department)).distinct())
    return sorted(name for name in result.scalars().all() if name)


@router.get("/{student_id}", response_model=StudentResponse)
async def get_student(
    student_id: str,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """Get student by ID."""
    student_repo = StudentRepository(db)
    student = await student_repo.get(student_id)

    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    return student


@router.put("/{student_id}", response_model=StudentResponse)
async def update_student(
    student_id: str,
    student_update: StudentUpdate,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """Update student information."""
    student_repo = StudentRepository(db)
    student = await student_repo.get(student_id)

    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    new_roll = student_update.student_id
    if new_roll and new_roll != student.student_id:
        taken = await db.execute(select(Student.id).where(
            Student.student_id == new_roll, Student.owner_id == student.owner_id).limit(1))
        if taken.first():
            raise HTTPException(status_code=400, detail="Student ID already exists")

    updated_student = await student_repo.update(
        student,
        **student_update.model_dump(exclude_unset=True)
    )

    await db.commit()

    return updated_student


@router.delete("/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_student(
    student_id: str,
    current_user: User = Depends(require_faculty),
    db: AsyncSession = Depends(get_db)
):
    """Delete student (soft delete by setting is_active=False)."""
    student_repo = StudentRepository(db)
    student = await student_repo.get(student_id)

    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    # Soft delete
    await student_repo.update(student, is_active=False)
    await db.commit()

    return None
