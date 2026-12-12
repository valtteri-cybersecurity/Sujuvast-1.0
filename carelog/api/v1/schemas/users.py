from typing import Literal

from pydantic import BaseModel, ConfigDict


class UserUpdate(BaseModel):
    # Only the role can be changed. The service rejects null and an empty
    # request. The email and the name belong to the identity and cannot be
    # changed by an admin. is_active, passwords, ids and times cannot be
    # changed either.
    model_config = ConfigDict(extra="forbid")

    role: str | None = None


class UserNotFoundResponse(BaseModel):
    detail: Literal["User not found"]


class UserResponse(BaseModel):
    # The only user fields the API returns. Password data and the times of
    # the row are never included.
    id: int
    email: str
    display_name: str
    role: str
    is_active: bool
