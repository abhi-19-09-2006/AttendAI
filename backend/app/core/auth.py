"""
Authentication dependencies.
"""
from typing import Optional
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.security import decode_token
from app.models import User, UserRole
from app.core.data_scope import set_data_scope

# auto_error=False so a missing Authorization header is handled here (401)
# instead of HTTPBearer's default 403.
security = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
    x_view_user: Optional[str] = Header(None)
) -> User:
    """Get the current authenticated user from JWT token."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise credentials_exception

    token = credentials.credentials
    payload = decode_token(token)

    if not payload:
        raise credentials_exception

    user_id: Optional[str] = payload.get("sub")
    token_type: Optional[str] = payload.get("type")

    if user_id is None or token_type != "access":
        raise credentials_exception

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive"
        )

    # Limits every query and insert on this session to the user's own data
    set_data_scope(db, user, x_view_user)
    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """Get the current active user."""
    return current_user


def require_role(*allowed_roles: UserRole):
    """Dependency factory to check if user has one of the allowed roles."""
    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"User role '{current_user.role}' not authorized for this operation"
            )
        return current_user
    return role_checker


# Create the role checker functions (not Depends objects yet)
def get_require_admin():
    """Require admin role."""
    return require_role(UserRole.ADMIN)


def get_require_faculty():
    """Require a signed-in account that manages students (admin, faculty or staff)."""
    return require_role(UserRole.ADMIN, UserRole.FACULTY, UserRole.STAFF)


def get_require_staff():
    """Require staff, faculty or admin role."""
    return require_role(UserRole.ADMIN, UserRole.FACULTY, UserRole.STAFF)


# For use in route dependencies
require_admin = get_require_admin()
require_faculty = get_require_faculty()
require_staff = get_require_staff()
