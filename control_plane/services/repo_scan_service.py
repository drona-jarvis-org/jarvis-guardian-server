"""Scan a repository, or every repository in an org/group/project.

The caller gives a URL and, for anything private, a token. The server
clones shallowly into a temp directory, scans it with the same engine the
agent's scans go through, and deletes the checkout. One scan row per
repository; a job row ties them together when the target is a whole org.

THE TOKEN IS NEVER STORED. It arrives in the request body, lives in a
local variable for the length of the clone, and is written to the git
command's credential input rather than the URL -- a token inside a remote
URL ends up in `git remote -v`, in the reflog, and in any error message
the clone prints. It is not persisted, not logged, and not echoed back.

CLONES ARE SHALLOW AND BLOBLESS (`--depth 1 --filter=blob:none`). History
is not scanned: a secret in an old commit is a real finding, but fetching
every revision of every repo in an org turns minutes into hours, and the
fix for a committed secret is rotation regardless of which commit holds
it. `include_history` asks for a full clone when that trade is wrong.

Repositories are scanned several at a time, and the files inside each one
in parallel too. The outer limit is deliberately small: clones are network
and disk bound, and twenty at once on one box just makes them all slow.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from control_plane.db.repositories import secscan_repo
from control_plane.services import security_scan_service as scans

log = logging.getLogger("jarvis.control_plane")

CLONE_TIMEOUT_S = 600
API_TIMEOUT_S = 30
MAX_PARALLEL_REPOS = 4
MAX_REPOS_PER_JOB = 200


@dataclass(frozen=True)
class RepoRef:
    name: str
    url: str
    default_branch: str = ""


class RepoScanError(RuntimeError):
    pass


# ── Host detection ──────────────────────────────────────────────────────────

def _host_of(target: str) -> str:
    t = target.strip()
    if not re.match(r"^[a-z]+://", t):
        t = "https://" + t
    return (urllib.parse.urlparse(t).hostname or "").lower()


def provider_of(target: str) -> str:
    h = _host_of(target)
    if "github" in h:
        return "github"
    if "gitlab" in h:
        return "gitlab"
    if "bitbucket" in h:
        return "bitbucket"
    return "git"


def _api_get(url: str, token: str, provider: str) -> list | dict:
    headers = {"Accept": "application/json",
               "User-Agent": "jarvis-guardian-scanner"}
    if token:
        if provider == "github":
            headers["Authorization"] = f"Bearer {token}"
        elif provider == "gitlab":
            headers["PRIVATE-TOKEN"] = token
        else:
            headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # The body can echo the token back; report the status only.
        raise RepoScanError(
            f"{provider} API returned {e.code} for {url.split('?')[0]}") from None
    except Exception as e:
        raise RepoScanError(f"{provider} API unreachable: {type(e).__name__}") from None


# ── Enumerating an org / group / workspace ─────────────────────────────────

def list_repos(target: str, token: str = "") -> list[RepoRef]:
    """Every repository under `target`.

    A plain repository URL returns itself. An org, group or workspace
    returns its members, paging until the API stops giving more.
    """
    target = target.strip().rstrip("/")
    provider = provider_of(target)
    path = urllib.parse.urlparse(
        target if re.match(r"^[a-z]+://", target) else "https://" + target
    ).path.strip("/")
    path = re.sub(r"\.git$", "", path)
    parts = [p for p in path.split("/") if p]

    # owner/repo -> a single repository, whatever the host.
    if provider in ("github", "bitbucket") and len(parts) >= 2:
        return [RepoRef(name="/".join(parts[:2]),
                        url=f"https://{_host_of(target)}/{'/'.join(parts[:2])}.git")]
    if provider == "gitlab" and len(parts) >= 2 and _looks_like_repo(target, token):
        return [RepoRef(name=path, url=f"https://{_host_of(target)}/{path}.git")]
    if provider == "git":
        return [RepoRef(name=parts[-1] if parts else target, url=target)]

    if not parts:
        raise RepoScanError("no organisation or repository in that URL")
    owner = parts[0]
    host = _host_of(target)

    out: list[RepoRef] = []
    if provider == "github":
        base = "https://api.github.com" if host == "github.com" else f"https://{host}/api/v3"
        for kind in ("orgs", "users"):
            try:
                page = 1
                while len(out) < MAX_REPOS_PER_JOB:
                    data = _api_get(
                        f"{base}/{kind}/{owner}/repos?per_page=100&page={page}",
                        token, provider)
                    if not isinstance(data, list) or not data:
                        break
                    out += [RepoRef(name=r["full_name"], url=r["clone_url"],
                                    default_branch=r.get("default_branch", ""))
                            for r in data]
                    page += 1
                if out:
                    break
            except RepoScanError:
                continue
    elif provider == "gitlab":
        base = f"https://{host}/api/v4"
        enc = urllib.parse.quote(owner, safe="")
        page = 1
        while len(out) < MAX_REPOS_PER_JOB:
            data = _api_get(
                f"{base}/groups/{enc}/projects?per_page=100&include_subgroups=true&page={page}",
                token, provider)
            if not isinstance(data, list) or not data:
                break
            out += [RepoRef(name=r["path_with_namespace"],
                            url=r["http_url_to_repo"],
                            default_branch=r.get("default_branch", ""))
                    for r in data]
            page += 1
    elif provider == "bitbucket":
        url = f"https://api.bitbucket.org/2.0/repositories/{owner}?pagelen=100"
        while url and len(out) < MAX_REPOS_PER_JOB:
            data = _api_get(url, token, provider)
            if not isinstance(data, dict):
                break
            for r in data.get("values", []):
                clones = [c["href"] for c in r.get("links", {}).get("clone", [])
                          if c.get("name") == "https"]
                if clones:
                    out.append(RepoRef(name=r["full_name"], url=clones[0]))
            url = data.get("next", "")

    if not out:
        raise RepoScanError(
            f"no repositories found under {owner}. A private org needs a token "
            f"with read access.")
    return out[:MAX_REPOS_PER_JOB]


def _looks_like_repo(target: str, token: str) -> bool:
    try:
        path = urllib.parse.urlparse(target).path.strip("/")
        enc = urllib.parse.quote(re.sub(r"\.git$", "", path), safe="")
        _api_get(f"https://{_host_of(target)}/api/v4/projects/{enc}", token, "gitlab")
        return True
    except RepoScanError:
        return False


# ── Cloning ─────────────────────────────────────────────────────────────────

def clone(repo: RepoRef, dest: str, token: str = "", *,
          include_history: bool = False) -> None:
    """Shallow-clone `repo` into `dest`.

    The token goes in an askpass helper, never in the URL: a URL with
    credentials is recorded in .git/config, shows up in `git remote -v`,
    and is printed verbatim in clone errors.
    """
    cmd = ["git", "clone", "--quiet", "--no-tags",
           "--config", "core.askpass=", "--config", "credential.helper="]
    if not include_history:
        cmd += ["--depth", "1", "--filter=blob:none", "--single-branch"]
    if repo.default_branch:
        cmd += ["--branch", repo.default_branch]
    cmd += [repo.url, dest]

    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"      # never block waiting for a password
    env["GIT_ASKPASS"] = ""
    askpass = ""
    if token:
        # A tiny helper that prints the token. It lives in the temp dir and
        # is removed with it, and the token never reaches argv (visible in
        # `ps`) or the URL (recorded in .git/config).
        fd, askpass = tempfile.mkstemp(prefix="jg-askpass-", suffix=".sh")
        with os.fdopen(fd, "w") as fh:
            fh.write("#!/bin/sh\ncase \"$1\" in\n"
                     "*[Uu]sername*) echo \"${JG_GIT_USER:-x-access-token}\" ;;\n"
                     "*) printf '%s' \"$JG_GIT_TOKEN\" ;;\nesac\n")
        os.chmod(askpass, 0o700)
        env["GIT_ASKPASS"] = askpass
        env["JG_GIT_TOKEN"] = token

    try:
        import subprocess
        proc = subprocess.run(cmd, env=env, capture_output=True,
                              timeout=CLONE_TIMEOUT_S, text=True)
        if proc.returncode != 0:
            err = (proc.stderr or "").strip().splitlines()
            msg = err[-1] if err else f"git exited {proc.returncode}"
            if token:
                msg = msg.replace(token, "***")
            raise RepoScanError(f"clone failed: {msg[:300]}")
    except FileNotFoundError:
        raise RepoScanError("git is not installed on the server") from None
    except Exception as e:
        if isinstance(e, RepoScanError):
            raise
        raise RepoScanError(f"clone failed: {type(e).__name__}") from None
    finally:
        if askpass:
            with contextlib.suppress(OSError):
                os.unlink(askpass)


# ── The job ─────────────────────────────────────────────────────────────────

async def run_job(job_id: str, target: str, token: str, *, user: dict | None,
                  detect_entities=None, include_history: bool = False) -> None:
    """Enumerate, clone, scan, clean up. Errors land on the job row."""
    try:
        repos = await asyncio.to_thread(list_repos, target, token)
    except RepoScanError as exc:
        await secscan_repo.update_job(job_id, status="failed", error=str(exc))
        return
    except Exception as exc:
        await secscan_repo.update_job(job_id, status="failed",
                                      error=f"{type(exc).__name__}")
        return

    await secscan_repo.update_job(job_id, total=len(repos))
    sem = asyncio.Semaphore(MAX_PARALLEL_REPOS)

    async def one(repo: RepoRef) -> None:
        async with sem:
            scan_id = await scans.start(
                source="repo", user=user, job_id=job_id,
                repo_name=repo.name, repo_url=repo.url,
                repo_branch=repo.default_branch,
                project_name=repo.name.split("/")[-1])
            tmp = tempfile.mkdtemp(prefix="jg-repo-")
            try:
                await asyncio.to_thread(clone, repo, os.path.join(tmp, "src"),
                                        token, include_history=include_history)
                await scans.scan_local_folder(
                    os.path.join(tmp, "src"), scan_id=scan_id,
                    detect_entities=detect_entities)
            except RepoScanError as exc:
                await secscan_repo.finish_scan(scan_id, status="failed",
                                               error=str(exc))
            except Exception as exc:
                log.exception("repo scan failed for %s", repo.name)
                await secscan_repo.finish_scan(
                    scan_id, status="failed", error=f"{type(exc).__name__}")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
                await secscan_repo.update_job(job_id, completed_delta=1)

    await asyncio.gather(*(one(r) for r in repos))
    await secscan_repo.update_job(job_id, status="done")
