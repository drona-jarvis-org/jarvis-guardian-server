"""User-management + enablement request schemas."""
from __future__ import annotations

from pydantic import BaseModel


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "viewer"


class UpdateUserRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    password: str | None = None


class EnablementRequest(BaseModel):
    scope: str            # 'global' or a username
    enabled: bool
