"""Auth request schemas."""
from __future__ import annotations

from pydantic import BaseModel


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class DeviceStartRequest(BaseModel):
    hostname: str = ""
    os: str = ""
