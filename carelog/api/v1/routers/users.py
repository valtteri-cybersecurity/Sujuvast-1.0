from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from carelog.services.users import (
    add_user,
    deactivate_user,
    get_user,
    get_users,
    update_user,
)
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.dependencies import get_current_access
from carelog.services.authorization import OrganizationAccess
from carelog.api.v1.schemas.users import (
    UserCreate,
    UserCreateResponse,
    UserNotFoundResponse,
    UserResponse,
    UserUpdate,
)

router = APIRouter()


@router.get(
    "/users",
    response_model=list[UserResponse],
    status_code=status.HTTP_200_OK,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def list_users(
    role: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Admin only. Without filters every account is listed, also the
    # deactivated ones.
    return get_users(
        access=access,
        role=role,
        is_active=is_active,
    )


@router.post(
    "/users",
    response_model=UserCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input, or the email is already in use",
        },
    },
)
def create_user(
    user: UserCreate,
    access: OrganizationAccess = Depends(get_current_access),
):
    # Admin only. The new account cannot sign in: it has no password or
    # other credentials.
    user_data = user.model_dump()

    user_id = add_user(
        access=access,
        **user_data,
    )

    return {"id": user_id}


@router.get(
    "/users/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": UserNotFoundResponse,
            "description": "User not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def get_user_by_id(
    user_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # A worker gets only their own account. Another account gives the same
    # 404 as a missing one.
    user = get_user(
        access=access,
        user_id=user_id,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return user


@router.patch(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": UserNotFoundResponse,
            "description": "User not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": (
                "Invalid input, the email is already in use, or the last "
                "active admin would lose the role"
            ),
        },
    },
)
def update_user_by_id(
    changes: UserUpdate,
    user_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Admin of the organization only. A role change takes effect at once and
    # signs the account out of its sessions (a new generation).
    update_data = changes.model_dump(exclude_unset=True)

    updated = update_user(
        access=access,
        user_id=user_id,
        changes=update_data,
    )

    if updated is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return None


@router.post(
    "/users/{user_id}/deactivate",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": UserNotFoundResponse,
            "description": "User not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input, or the admin's own account",
        },
    },
)
def deactivate_user_by_id(
    user_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Admin of the organization only. The user is not deleted: the
    # membership ends, and the account too when it has no other active
    # membership. Repeating the request also gives 204.
    deactivated = deactivate_user(
        access=access,
        user_id=user_id,
    )

    if deactivated is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return None
