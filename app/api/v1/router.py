from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import require_app_auth, require_app_or_admin
from app.api.v1.endpoints import (
                                  anonymise,
                                  apps,
                                  entities,
                                  entity_scan,
                                  guardian,
                                  mask,
                                  scan_mask,
                                  sensitivity_scan,
)

api_router = APIRouter(prefix="/api/v1")

# Unauthenticated — this is how a caller gets its first app_key/app_secret.
api_router.include_router(apps.router, tags=["apps"])

# Every pipeline endpoint requires a registered app_key/app_secret.
_protected = APIRouter(dependencies=[Depends(require_app_auth)])
_protected.include_router(sensitivity_scan.router, tags=["scan"])
_protected.include_router(scan_mask.router, tags=["scan"])
_protected.include_router(mask.router, tags=["mask"])
_protected.include_router(entity_scan.router, tags=["scan"])
_protected.include_router(anonymise.router, tags=["anonymise"])
_protected.include_router(guardian.router, tags=["guardian"])

api_router.include_router(_protected)

# Entity definitions sit outside _protected because they accept the admin
# token as well as an app pair: the portal is an operator tool and holds the
# admin token, not app credentials. The write routes inside carry their own
# require_admin dependency on top of this.
_definitions = APIRouter(dependencies=[Depends(require_app_or_admin)])
_definitions.include_router(entities.router, tags=["entities"])
api_router.include_router(_definitions)
