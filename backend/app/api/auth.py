"""
Authentication router.
"""
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import verify_password, get_password_hash, create_access_token, create_refresh_token, decode_token
from app.core.config import settings
from app.schemas import Token, LoginRequest, TokenRefresh, UserCreate, UserResponse
from app.repositories.user_repository import UserRepository
from app.models import UserRole
from app.services.refresh_token_service import RefreshTokenService
from app.services.audit_service import AuditService

from typing import Optional
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from app.models.refresh_token import RefreshToken
from app.core.auth import get_current_user, security
from app.models import User, UserRole

from pydantic import BaseModel, EmailStr, Field
from app.core.security import get_password_hash

router = APIRouter()


@router.post("/login", response_model=Token)
async def login(
    credentials: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Authenticate user and return JWT tokens.

    - **email**: User email address
    - **password**: User password
    """
    user_repo = UserRepository(db)
    user = await user_repo.get_by_email(credentials.email)

    if not user or not verify_password(credentials.password, user.hashed_password):
        # Log failed login attempt
        audit_service = AuditService(db)
        if user:
            await audit_service.log_authentication(
                user_id=user.id,
                action="login",
                success=False,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
            await db.commit()
        
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive"
        )

    # Create access token
    access_token = create_access_token(data={"sub": user.id})
    
    # Create database-backed refresh token
    refresh_token_service = RefreshTokenService(db)
    refresh_token, _ = await refresh_token_service.create_token(user.id)
    
    # Log successful login
    audit_service = AuditService(db)
    await audit_service.log_authentication(
        user_id=user.id,
        action="login",
        success=True,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    
    await db.commit()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer"
    }


@router.post("/refresh", response_model=Token)
async def refresh_token(
    token_refresh: TokenRefresh,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Refresh access token using refresh token with rotation.

    - **refresh_token**: Valid refresh token
    
    Returns new access token and new refresh token (rotation).
    Old refresh token is revoked.
    """
    # Verify and rotate the refresh token
    refresh_token_service = RefreshTokenService(db)
    result = await refresh_token_service.rotate_token(token_refresh.refresh_token)
    
    if not result:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token"
        )
    
    new_refresh_token, refresh_token_obj = result
    
    # Create new access token
    access_token = create_access_token(data={"sub": refresh_token_obj.user_id})
    
    await db.commit()

    return {
        "access_token": access_token,
        "refresh_token": new_refresh_token,
        "token_type": "bearer"
    }


@router.post("/logout")
async def logout(
    request: Request,
    token_refresh: TokenRefresh,
    db: AsyncSession = Depends(get_db)
):
    """
    Logout by revoking the refresh token.

    - **refresh_token**: Refresh token to revoke
    """
    from app.core.security import decode_token
    
    # Decode the refresh token to get user_id
    payload = decode_token(token_refresh.refresh_token)
    user_id = payload.get("sub") if payload else None
    
    # Revoke the token
    refresh_token_service = RefreshTokenService(db)
    token_hash = refresh_token_service._hash_token(token_refresh.refresh_token)
    await refresh_token_service.revoke_token(token_hash)
    
    # Log logout
    if user_id:
        audit_service = AuditService(db)
        await audit_service.log_authentication(
            user_id=user_id,
            action="logout",
            success=True,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    
    await db.commit()
    
    return {"message": "Successfully logged out"}


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    user_data: UserCreate,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db)
):
    """
    Register a new user. Open only while no user exists; afterwards admin only.

    - **email**: User email address
    - **password**: User password (min 8 characters)
    - **full_name**: User's full name
    - **role**: User role (admin, faculty, staff)
    """
    if (await db.execute(select(User.id).limit(1))).first():
        current_user = await get_current_user(credentials, db)
        if current_user.role != UserRole.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an admin can create users"
            )

    user_repo = UserRepository(db)

    # Check if user already exists
    existing_user = await user_repo.get_by_email(user_data.email)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User with this email already exists"
        )

    # Create user
    hashed_password = get_password_hash(user_data.password)
    user = await user_repo.create_user(
        email=user_data.email,
        hashed_password=hashed_password,
        full_name=user_data.full_name,
        role=user_data.role,
        department=user_data.department
    )
    user.phone_number = user_data.phone_number

    await db.commit()

    return user


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List user accounts (admin only)."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Admin only")
    result = await db.execute(select(User).order_by(User.full_name))
    return result.scalars().all()


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Delete an account (admin only). One with saved records is deactivated instead."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Admin only")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    try:
        async with db.begin_nested():
            await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))
            await db.execute(delete(User).where(User.id == user_id))
        result = "deleted"
    except IntegrityError:
        # Attendance and other history must keep pointing at who recorded it
        user.is_active = False
        result = "deactivated"
    await db.commit()
    return {"result": result}


class UserUpdate(BaseModel):
    full_name: str | None = Field(None, min_length=1, max_length=255)
    email: EmailStr | None = None
    password: str | None = Field(None, min_length=8, max_length=100)
    department: str | None = None
    phone_number: str | None = Field(None, max_length=20)
    role: UserRole | None = None
    is_active: bool | None = None


@router.put("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    changes: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Edit an account (admin only)."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Admin only")
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    data = changes.model_dump(exclude_unset=True, exclude_none=True)
    if user_id == current_user.id and (
        data.get("role", user.role) != user.role or data.get("is_active") is False
    ):
        raise HTTPException(status_code=400, detail="You cannot remove your own admin access")
    if "email" in data:
        taken = await db.execute(select(User.id).where(User.email == data["email"], User.id != user_id))
        if taken.first():
            raise HTTPException(status_code=409, detail="Email already in use")
    if "password" in data:
        user.hashed_password = get_password_hash(data.pop("password"))
    for key, value in data.items():
        setattr(user, key, value)
    await db.commit()
    await db.refresh(user)
    return user
