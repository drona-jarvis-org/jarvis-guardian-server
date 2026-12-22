"""
Make sure this service actually holds credentials for the detection engine.

Why this exists
---------------
The engine authenticates callers with an app_key/app_secret pair minted by its
own `POST /api/v1/apps/register`, which requires the admin token. Nothing in
`docker compose up` ever performed that registration, so a stock install came
up with `JG_CP_ENGINE_APP_KEY` and `JG_CP_ENGINE_APP_SECRET` empty, every scan
got 401, and -- before the gateway learned to fail closed -- the gateway
forwarded raw PII while answering 200 OK.

Fixing only the fail-open half would have traded a silent breach for a stack
that refuses every gateway request out of the box. Both halves are needed: the
gateway refuses what it cannot scan, AND a stock install has working
credentials so there is nothing to refuse.

The admin token is used once, to mint a least-privilege app credential; it is
never used for data-plane calls. The minted pair is cached on disk so a
restart reuses it rather than minting a new app on every boot -- the engine
stores app names uniquely and would otherwise accumulate one per restart.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from control_plane.core.config import settings
from control_plane.core.logging import req_log

# Registered name for this service in the engine's app registry.
_APP_NAME = "jarvis-control-plane"


def _cache_path() -> Path:
    return Path(settings.engine_credentials_path)


def _load_cached() -> dict | None:
    path = _cache_path()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if data.get("app_key") and data.get("app_secret"):
        return data
    return None


def _save_cached(creds: dict) -> None:
    path = _cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(creds))
        # The secret is a credential for a service that reads other people's
        # documents. Nobody but this service needs to read it.
        os.chmod(path, 0o600)
    except OSError as exc:
        # Not fatal: we hold working credentials in memory for this process.
        # The next restart will simply mint another pair.
        req_log.warning("could not cache engine credentials at %s (%s)", path, exc)


def _register() -> dict | None:
    """Mint a fresh pair with the admin token. Returns None on failure."""
    url = f"{settings.engine_url.rstrip('/')}/api/v1/apps/register"
    body = json.dumps({"app_name": _APP_NAME}).encode()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Admin-Token": settings.engine_admin_token})
    try:
        with urllib.request.urlopen(req, timeout=settings.engine_timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = ""
        with contextlib.suppress(Exception):
            detail = exc.read().decode(errors="replace")[:300]
        if exc.code == 409:
            # The name is taken but we have no cached secret -- the engine
            # only ever shows a secret once, so that pair is unrecoverable.
            # Mint a distinctly-named one rather than leaving this service
            # with no credentials at all.
            return _register_unique()
        req_log.error("could not register with the detection engine: HTTP %s %s",
                      exc.code, detail)
    except Exception as exc:                                # noqa: BLE001
        req_log.error("could not reach the detection engine to register: %s", exc)
    return None


def _register_unique() -> dict | None:
    import time
    url = f"{settings.engine_url.rstrip('/')}/api/v1/apps/register"
    name = f"{_APP_NAME}-{int(time.time())}"
    body = json.dumps({"app_name": name}).encode()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Admin-Token": settings.engine_admin_token})
    try:
        with urllib.request.urlopen(req, timeout=settings.engine_timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as exc:                                # noqa: BLE001
        req_log.error("could not register with the detection engine: %s", exc)
        return None


async def supervise(first_delay: float = 2.0, retry: float = 5.0,
                    settled: float = 60.0) -> None:
    """Keep this service in possession of working engine credentials.

    Runs for the life of the process, because every way this can fail is a
    way it can also recover:

      * At startup the engine is usually NOT up yet -- compose waits only for
        `service_started`, and the engine spends its first seconds loading
        detection layers. A single attempt at boot reliably hit "connection
        refused" and then never tried again, leaving the gateway unable to
        scan anything until someone restarted this container.
      * The engine's app registry is a file, not a database. If that
        container is recreated without its volume, every issued credential
        stops working while our cached copy still looks valid.

    So: retry quickly until it works, then check periodically and
    re-register if the pair is ever rejected. Never raises -- this runs
    unattended and must not take the service down with it.
    """
    delay = first_delay
    while True:
        await asyncio.sleep(delay)
        try:
            ok = await asyncio.to_thread(ensure_credentials)
        except Exception as exc:                            # noqa: BLE001
            req_log.warning("engine credential check failed: %s", exc)
            ok = False
        delay = settled if ok else retry


def _credentials_work() -> bool:
    """Ask the engine whether it still accepts the pair we hold.

    A cheap authenticated read. Anything other than a flat rejection counts
    as working -- a slow or briefly unavailable engine is not a reason to
    discard a good credential and mint a duplicate app on every restart.
    """
    from control_plane.services import guard_client
    status, _, _ = guard_client.request("GET", "/api/v1/entities?limit=1")
    return status not in (401, 403)


# Set once, on the first call: did the OPERATOR configure the pair? If so it
# is theirs, and this module must never overwrite or re-mint it.
_operator_supplied: bool | None = None


def ensure_credentials() -> bool:
    """Make sure settings.engine_app_key/secret are set AND accepted.

    Order: what the operator set explicitly, then a previously cached pair,
    then a freshly minted one. Never raises -- a control plane that cannot
    reach the engine must still start, so the dashboard and the audit trail
    stay available and /health can say what is wrong.

    Safe to call repeatedly: that is how the supervisor both waits for an
    engine that has not finished starting and recovers from a credential the
    engine has stopped accepting.
    """
    global _operator_supplied
    if _operator_supplied is None:
        _operator_supplied = bool(settings.engine_app_key
                                  and settings.engine_app_secret)

    if not settings.engine_url:
        return False
    if _operator_supplied:
        # Their credential, their problem if it stops working: say so rather
        # than silently minting a second one behind their back.
        if _credentials_work():
            return True
        req_log.error("the engine is rejecting the configured "
                      "JG_CP_ENGINE_APP_KEY/SECRET")
        return False

    if settings.engine_app_key and settings.engine_app_secret:
        if _credentials_work():
            return True
        # Held a pair, and the engine no longer takes it. The engine keeps
        # its app registry in a file rather than the database; recreate that
        # container without its volume and every issued credential dies while
        # our copy still looks valid. Drop it and mint another.
        req_log.warning("engine credentials are no longer accepted (its app "
                        "registry was probably reset) - registering again")
        settings.engine_app_key = settings.engine_app_secret = ""

    cached = _load_cached()
    if cached:
        settings.engine_app_key = cached["app_key"]
        settings.engine_app_secret = cached["app_secret"]
        if _credentials_work():
            req_log.info("using cached detection-engine credentials")
            return True
        req_log.warning("cached engine credentials are stale - registering again")
        settings.engine_app_key = settings.engine_app_secret = ""

    if not settings.engine_admin_token:
        req_log.error(
            "no detection-engine credentials: set JG_CP_ENGINE_APP_KEY and "
            "JG_CP_ENGINE_APP_SECRET, or set JG_CP_ENGINE_ADMIN_TOKEN so this "
            "service can register itself. Until then the gateway cannot scan "
            "requests and will refuse them.")
        return False

    creds = _register()
    if not creds or not creds.get("app_key"):
        return False
    settings.engine_app_key = creds["app_key"]
    settings.engine_app_secret = creds["app_secret"]
    _save_cached({"app_key": creds["app_key"], "app_secret": creds["app_secret"]})
    req_log.info("registered with the detection engine as %r", _APP_NAME)
    return True
