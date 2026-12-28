"""Aggregate v1 API router — everything under /api/v1."""
from __future__ import annotations

from fastapi import APIRouter

from control_plane.api.v1.endpoints import (
    audit,
    auth,
    entities,
    gateway,
    guardian,
    install,
    labels,
    pii,
    security_scan,
    urlguard,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(guardian.router)
api_router.include_router(pii.router)
api_router.include_router(urlguard.router)
api_router.include_router(install.router)
api_router.include_router(users.router)
api_router.include_router(audit.router)
api_router.include_router(gateway.router)
api_router.include_router(entities.router)
api_router.include_router(labels.router)
api_router.include_router(security_scan.router)
