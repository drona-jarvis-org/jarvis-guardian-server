"""
Jarvis Guardian control plane — FastAPI application factory.

The tier the agents talk to: it authenticates them, decides policy, delegates
every detection to the engine in `app/`, keeps the audit trail, serves the
dashboard, and proxies model traffic through the masking gateway.
"""
from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from functools import lru_cache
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

# Fences a template block that only renders when a feature flag is on:
#   <!-- jg:if repo_scan -->  ...markup...  <!-- jg:endif repo_scan -->
# The backreference keeps a stray end marker from swallowing the rest of
# the page.
_FEATURE_BLOCK = re.compile(
    r"[ \t]*<!--\s*jg:if\s+(\w+)\s*-->.*?<!--\s*jg:endif\s+\1\s*-->[ \t]*\n?",
    re.DOTALL)


class _RevalidatingStatic(StaticFiles):
    """Serve /static with `no-cache`.

    Without a Cache-Control header a browser caches these heuristically,
    and a deploy that changes only CSS or JS is invisible until someone
    hard-reloads -- the page keeps running the previous release's code
    against the new release's markup. `no-cache` does not mean "do not
    store": the browser still caches, it just revalidates, and
    StaticFiles already answers with an ETag, so an unchanged file costs
    one 304 and no bytes.

    The alternative, hashed filenames, needs a build step this portal
    deliberately does not have.
    """

    def file_response(self, *args, **kwargs):  # type: ignore[override]
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


# Every /static URL a template asks for is stamped with this. It is derived
# from the newest file under static/, so it changes exactly when the assets
# do and is recomputed on each start -- which is each deploy.
#
# no-cache on the responses already fixes this going forward, but it cannot
# reach a copy a browser cached BEFORE that header existed: such a copy has
# a heuristic lifetime and is served without ever asking. A changed URL is
# a different resource, so there is nothing stale to serve.
_STATIC_URL = re.compile(r"""(?<=["'])(/static/[^"'?#]+)(?=["'])""")


@lru_cache(maxsize=1)
def _asset_stamp() -> str:
    try:
        newest = max((f.stat().st_mtime_ns for f in _STATIC_DIR.rglob("*") if f.is_file()),
                     default=0)
    except OSError:
        return settings.app_version
    return f"{newest:x}"[-10:]


def _page(name: str) -> str:
    """A template, with any block belonging to a switched-off feature
    removed before the browser ever sees it.

    A block is fenced by `<!-- jg:if <flag> -->` / `<!-- jg:endif <flag> -->`.
    Hiding such a block with CSS or a `hidden` attribute would leave the
    markup in view-source and the handler one devtools edit away; cutting
    it here means an off feature is genuinely not on the page.
    """
    html = (_TPL_DIR / name).read_text(encoding="utf-8")
    flags = {"repo_scan": settings.repo_scan_enabled}
    html = _FEATURE_BLOCK.sub(
        lambda m: m.group(0) if flags.get(m.group(1), False) else "", html)
    return _STATIC_URL.sub(rf"\1?v={_asset_stamp()}", html)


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
    # Keep working engine credentials, in the background. NOT inline: compose
    # waits only for the engine to have started, not to be listening, so a
    # single attempt here reliably hit "connection refused" and never tried
    # again -- leaving the gateway unable to scan until someone restarted
    # this container. The supervisor retries until it works and re-registers
    # if the engine ever stops accepting the pair.
    import asyncio
    import contextlib

    from control_plane.services import engine_bootstrap
    creds = asyncio.create_task(engine_bootstrap.supervise())

    # Seed PII / PCI / PHI / Secrets and point them at the taxonomy. In the
    # background and not awaited, for the same reason as the credentials:
    # it needs the engine, which may still be loading a model, and a
    # dashboard that will not start until the taxonomy is ready is a
    # dashboard that looks broken for five minutes.
    async def _seed_labels() -> None:
        from control_plane.services import labels_service
        for attempt in range(10):
            try:
                got = await labels_service.seed()
                if got["taxonomy_seen"]:
                    log.info("labels ready: %s", got)
                    return
            except Exception as exc:
                log.info("label seeding attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(min(60, 5 * (attempt + 1)))
        log.info("labels seeded without a taxonomy; press Re-sync once the "
                 "engine is up")

    seeding = asyncio.create_task(_seed_labels())
    try:
        yield
    finally:
        for task in (creds, seeding):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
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

    app.mount("/static", _RevalidatingStatic(directory=str(_STATIC_DIR)), name="static")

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

    @app.get("/entities", response_class=HTMLResponse)
    async def entities_page(request: Request):
        """Entity definitions — what the scanner looks for, and the regexes
        behind it. Session-gated like the dashboard; the page itself is
        read-only unless the signed-in account is an admin.

        This used to be a separate container on its own port, calling the
        detection engine straight from the browser with the engine's admin
        token pasted in by hand. It is a page here now."""
        if not await current_user(request):
            return RedirectResponse("/login?next=/entities", status_code=302)
        return HTMLResponse(_page("entities.html"))

    @app.get("/security-scans", response_class=HTMLResponse)
    async def security_scans_page(request: Request):
        """Every scan addressed to the signed-in person, and the form that
        starts a repository scan."""
        if not await current_user(request):
            return RedirectResponse("/login?next=/security-scans", status_code=302)
        return HTMLResponse(_page("security_scans.html"))

    @app.get("/labels", response_class=HTMLResponse)
    async def labels_page(request: Request):
        """Sensitivity labels -- what this organisation calls sensitive.

        Readable by any signed-in user: labels are the vocabulary every
        report is written in, so hiding them from the people reading the
        reports would be perverse. The API refuses the writes to anyone
        who is not an admin.
        """
        if not await current_user(request):
            return RedirectResponse("/login?next=/labels", status_code=302)
        return HTMLResponse(_page("labels.html"))

    @app.get("/security-scan/job/{job_id}", response_class=HTMLResponse)
    async def security_job_page(request: Request, job_id: str):
        if not await current_user(request):
            return RedirectResponse(f"/login?next=/security-scan/job/{job_id}",
                                    status_code=302)
        return HTMLResponse(_page("security_job.html"))

    @app.get("/security-scan/{scan_id}", response_class=HTMLResponse)
    async def security_scan_page(request: Request, scan_id: str):
        """One scan's report.

        Deliberately NOT session-gated at the page level. The link the agent
        prints has to open on a machine that has never signed in, and the
        report's own API call is what enforces access -- by session, by
        email, or by the device id the agent stored. Gating the HTML as well
        would redirect that person to a login they do not have, for a report
        that is theirs.
        """
        return HTMLResponse(_page("security_scan.html"))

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
