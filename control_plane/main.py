"""
Jarvis Guardian control plane — FastAPI application factory.

The tier the agents talk to: it authenticates them, decides policy, delegates
every detection to the engine in `app/`, keeps the audit trail, serves the
dashboard, and proxies model traffic through the masking gateway.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from control_plane.api.deps import current_user, public_base
from control_plane.api.v1.router import api_router
from control_plane.core.config import settings
from control_plane.core.logging import setup_logging
from control_plane.db.database import close_pool, init_db

log = logging.getLogger(__name__)

_PKG_DIR = Path(__file__).resolve().parent
_TPL_DIR = _PKG_DIR / "templates"
_STATIC_DIR = _PKG_DIR / "static"

# Served on every response.
#
# `unsafe-eval` is required and is not an oversight: the dashboard runs Alpine
# (expressions are compiled with `new Function`) and the Tailwind browser
# build (it generates CSS at runtime). Both are vendored under static/vendor,
# so nothing is fetched from a CDN at page load and there is no third-party
# origin in the policy — but the eval relaxation is the price of shipping them
# without a Node build step. `connect-src 'self'` is the line that matters
# most here: even if a script were injected, it has nowhere to send anything.
_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    await init_db()
    # Before serving: make sure we can actually talk to the detection engine.
    # Blocking HTTP, but this runs once at startup with no requests in flight,
    # and starting without it means the gateway refuses everything.
    import asyncio

    from control_plane.services import engine_bootstrap
    await asyncio.to_thread(engine_bootstrap.ensure_credentials)
    try:
        yield
    finally:
        # Close what was opened, so a reload or a shutdown does not leave
        # Postgres connections pinned until they time out server-side.
        from control_plane.services import cache
        await cache.close()
        await close_pool()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        description="Control plane for Jarvis Guardian: policy, audit, gateway and dashboard",
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.include_router(api_router)

    _STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", _CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        # The dashboard shows other people's incidents; a shared cache or a
        # browser's back button should not hand them to the next user.
        if not request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _page(name: str) -> str:
        return (_TPL_DIR / name).read_text(encoding="utf-8")

    # ── Pages ────────────────────────────────────────────────────────────────
    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request, next: str = ""):
        if await current_user(request):
            # Only ever redirect within this site: an open redirect on a login
            # page is how a credible phishing link gets built.
            dest = next if next.startswith("/") and not next.startswith("//") else "/"
            return RedirectResponse(dest, status_code=302)
        return HTMLResponse(_page("login.html"))

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        if not await current_user(request):
            return RedirectResponse("/login", status_code=302)
        return HTMLResponse(_page("index.html"))

    @app.get("/pii-playground", response_class=HTMLResponse)
    async def pii_playground_page(request: Request):
        """Round-trip test page for PII scan / anonymise / de-anonymise.
        Session-gated like the dashboard it is reached from."""
        if not await current_user(request):
            return RedirectResponse("/login?next=/pii-playground", status_code=302)
        return HTMLResponse(_page("pii_playground.html"))

    @app.get("/health")
    async def health():
        from control_plane.services import guard_client
        engine = guard_client.last_status()
        degraded: list[str] = []
        if not engine["configured"]:
            degraded.append("detection engine not configured (JG_CP_ENGINE_URL "
                            "is empty) - nothing is being scanned")
        elif engine["usable"] is False:
            # Say it plainly. The gateway refuses requests it cannot scan, so
            # an operator seeing 502s needs this line to know why, and one
            # seeing 200s with fail-open on needs to know what that cost.
            degraded.append(f"detection engine not usable: {engine['detail']} "
                            f"- the gateway cannot scan requests")
        return {"status": "degraded" if degraded else "ok",
                "service": settings.app_name,
                "version": settings.app_version,
                "engine_configured": engine["configured"],
                "engine_usable": engine["usable"],
                "engine_detail": engine["detail"],
                "gateway_fail_open": settings.gateway_fail_open,
                "degraded": degraded}

    # ── Download page + generated setup scripts + hosted binaries ────────────
    @app.get("/download", response_class=HTMLResponse)
    async def download_page():
        return HTMLResponse(_page("download.html"))

    @app.get("/download/setup/{os_name}")
    async def download_setup(os_name: str, request: Request):
        from control_plane.services import installer_templates
        gen = {"macos": installer_templates.macos_setup,
               "linux": installer_templates.linux_setup,
               "windows": installer_templates.windows_setup}.get(os_name.lower())
        if not gen:
            return PlainTextResponse("unknown os", status_code=404)
        fname = {"macos": "install-jarvis-guardian.command",
                 "linux": "install-jarvis-guardian.sh",
                 "windows": "install-jarvis-guardian.ps1"}[os_name.lower()]
        return PlainTextResponse(
            gen(public_base(request)),
            headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    @app.get("/download/uninstall/{os_name}")
    async def download_uninstall(os_name: str):
        from control_plane.services import installer_templates
        if os_name.lower() in ("macos", "linux"):
            return PlainTextResponse(
                installer_templates.macos_uninstall(),
                headers={"Content-Disposition": 'attachment; filename="uninstall.sh"'})
        return PlainTextResponse("unknown os", status_code=404)

    @app.get("/download/bin/{os_name}")
    async def download_bin(os_name: str):
        from control_plane.services import installer_service
        entry = installer_service.latest(os_name, "binary")
        if not entry:
            return PlainTextResponse(f"no {os_name} build uploaded yet", status_code=404)
        return FileResponse(entry["path"], filename=entry["filename"],
                            media_type="application/octet-stream")

    @app.get("/download/installer/{os_name}")
    async def download_installer(os_name: str):
        """The double-click GUI installer (.pkg / .msi) when one is published."""
        from control_plane.services import installer_service
        entry = installer_service.latest(os_name, "installer")
        if not entry:
            return PlainTextResponse(f"no {os_name} installer uploaded yet", status_code=404)
        return FileResponse(entry["path"], filename=entry["filename"],
                            media_type="application/octet-stream")

    @app.get("/download/manifest")
    async def download_manifest():
        from control_plane.services import installer_service
        return {"installers": installer_service.manifest()}

    # ── Browser device-login bind page ───────────────────────────────────────
    @app.get("/activate", response_class=HTMLResponse)
    async def activate(request: Request, code: str = ""):
        import json as _json

        user = await current_user(request)
        if not user:
            from urllib.parse import quote
            return RedirectResponse(
                f"/login?next={quote('/activate?code=' + code, safe='')}", status_code=302)
        from control_plane.services import device_service
        result = await device_service.bind_for_user(code, user)
        html = _page("activate.html")
        # json.dumps, so a crafted code cannot break out of the script literal.
        return HTMLResponse(html.replace("__RESULT__", _json.dumps(result)))

    return app


app = create_app()
