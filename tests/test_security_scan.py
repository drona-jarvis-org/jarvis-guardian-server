"""Security scan: what it detects, what it hides, and who may read it."""
import pytest

# This module reaches across into the control plane, which talks to Postgres
# through asyncpg. The engine's own requirements.txt does not carry that
# driver -- the engine does not use a database -- so importing this module in
# an engine-only environment fails at collection and takes the whole suite
# with it. Skipped rather than failed: CI installs these explicitly so the
# modules still run there (see .github/workflows/ci.yml).
pytest.importorskip("asyncpg")       # the control plane's Postgres driver
pytest.importorskip("multipart")     # python-multipart, for its form routes

from app.services import project_scan
from control_plane.services import security_scan_service as scans
from scanning import secret_bank

# Built by concatenation so this file contains no string that is itself
# credential-shaped -- a test fixture should not trip a secret scanner.
AWS_ID = "AKIA" + "1234567890ABCDEF"
GH = "ghp_" + "a1b2c3d4e5" * 3 + "f6g7h8"
PEM = "-----BEGIN RSA PRIVATE KEY-----"


# ── Detection ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,slug", [
    (f"aws_key = '{AWS_ID}'", "aws_access_key_id"),
    (f"token: {GH}", "github_token"),
    (PEM + "\nMIIEpAIB", "private_key"),
    ("url = 'postgres://user:hunter2@db.example.com:5432/app'", "basic_auth_url"),
])
def test_each_family_is_detected(text, slug):
    assert slug in {f["type"] for f in secret_bank.scan(text)}


def test_the_secret_is_never_in_the_finding():
    """The whole reason a report can be shared: it carries no credential."""
    for f in secret_bank.scan(f"aws_key = '{AWS_ID}'\ngh = {GH}"):
        assert AWS_ID not in f["preview"]
        assert GH not in f["preview"]
        assert "*" in f["preview"]


def test_placeholders_do_not_fire():
    """A scanner that cries wolf on every template gets switched off."""
    noise = "\n".join([
        'api_key = "your-api-key-here"',
        'password = "changeme"',
        'secret = "${VAULT_SECRET}"',
        'token = "xxxxxxxxxxxxxxxxxxxxx"',
        'client_secret = "<your-secret>"',
    ])
    assert secret_bank.scan(noise) == []


def test_low_entropy_assignments_do_not_fire():
    assert secret_bank.scan('password = "correct horse battery staple"') == []


def test_a_high_entropy_credential_assignment_does_fire():
    val = "Zf3Qp9LmXk2Rt7Yw1Bn5Vc8Hj4Gd6Sa0"
    hits = secret_bank.scan(f'CLIENT_SECRET = "{val}"')
    assert hits and hits[0]["kind"] == "secret"
    assert val not in hits[0]["preview"]


def test_findings_carry_a_line_number():
    hits = secret_bank.scan(f"line one\nline two\ngh = {GH}\n")
    assert hits[0]["line"] == 3


# ── Walking ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rel", [
    "node_modules/pkg/index.js", ".git/config", "dist/app.min.js",
    "package-lock.json", "assets/logo.png", "a/b/__pycache__/x.pyc",
    ".venv/lib/site.py",
])
def test_noise_is_skipped_before_it_is_read(rel):
    assert project_scan.should_skip(rel) is True


@pytest.mark.parametrize("rel", [
    "src/app.py", "README.md", ".env", "config/settings.yaml",
    "terraform/main.tf", "deploy/values.yml",
])
def test_real_files_are_not_skipped(rel):
    assert project_scan.should_skip(rel) is False


def test_a_binary_file_is_not_decoded_as_text(tmp_path):
    p = tmp_path / "blob.dat"
    p.write_bytes(b"\x89PNG\x00\x01\x02binary\x00payload")
    assert project_scan.read_text(p) is None


def test_scan_project_finds_the_planted_secret(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "cfg.py").write_text(f'AWS = "{AWS_ID}"\n')
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "evil.js").write_text(f'k = "{GH}"\n')

    findings, prog = project_scan.scan_project(tmp_path)
    files = {f["file"] for f in findings}
    assert "src/cfg.py" in str(files)
    # The dependency tree is skipped, so its token is not reported.
    assert not any("node_modules" in f for f in files)
    assert prog.files_scanned >= 1


def test_severity_comes_from_the_taxonomy_not_a_new_scale():
    assert project_scan._severity_for("in_pan") in ("critical", "high", "medium", "low")
    assert project_scan._severity_for("not_a_real_entity") == "medium"


# ── Who may read a report ───────────────────────────────────────────────────

SCAN = {"user_id": 7, "username": "priya", "email": "priya@example.com",
        "device_id": "dev_abc123"}


def test_the_owner_sees_their_report():
    assert scans.visible_to(SCAN, {"user_id": 7, "username": "priya"})


def test_another_user_does_not():
    assert not scans.visible_to(SCAN, {"user_id": 9, "username": "arjun"})


def test_an_admin_sees_everything():
    assert scans.visible_to(SCAN, {"user_id": 9, "role": "admin"})


def test_the_matching_email_sees_it():
    assert scans.visible_to(SCAN, {"user_id": 9, "email": "PRIYA@example.com"})


def test_the_device_that_produced_it_sees_it_without_logging_in():
    """This is what makes the link the agent prints usable on a machine
    that has never signed in to the dashboard."""
    assert scans.visible_to(SCAN, None, device_id="dev_abc123")


def test_a_stranger_with_the_link_alone_does_not():
    assert not scans.visible_to(SCAN, None)
    assert not scans.visible_to(SCAN, None, device_id="dev_somethingelse")


def test_an_empty_device_id_matches_nothing():
    """A scan with no device id must not become readable by everyone who
    happens to send no device header."""
    assert not scans.visible_to({"device_id": "", "user_id": 1}, None, device_id="")


def test_identical_files_are_scanned_once_but_all_reported(tmp_path):
    """A licence or CI config committed into many repos should cost one
    pass through the ensemble, not one per copy -- while still being
    reported against every path that holds it."""
    body = f'AWS = "{AWS_ID}"\n' + ("# filler\n" * 20)
    for name in ("a/cfg.py", "b/cfg.py", "c/cfg.py"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)

    # Patch where the work happens: scan_project delegates to the shared
    # walker, so patching the engine-side re-export would miss it.
    from scanning import walk

    calls = {"n": 0}
    real = walk.scan_text

    def counting(rel, text, **kw):
        calls["n"] += 1
        return real(rel, text, **kw)

    import unittest.mock as mock
    with mock.patch.object(walk, "scan_text", counting):
        findings, _ = project_scan.scan_project(tmp_path)

    assert calls["n"] == 1, "identical content was scanned more than once"
    files = sorted(f["file"] for f in findings)
    assert len(files) == 3, "every copy should still be reported"
    assert all(f.endswith("cfg.py") for f in files)


def test_files_that_differ_are_never_merged(tmp_path):
    (tmp_path / "a.py").write_text(f'K = "{AWS_ID}"\n' + "x\n" * 20)
    (tmp_path / "b.py").write_text('K = "not-a-secret"\n' + "x\n" * 20)
    findings, _ = project_scan.scan_project(tmp_path)
    assert {f["file"] for f in findings} == {"a.py"}


# ── Tier separation ─────────────────────────────────────────────────────────

def test_the_control_plane_never_imports_the_engine_package():
    """The control plane is a separate image with no model stack and no
    `app` package. Importing app.* there passes every test in a dev venv,
    where both are on the path, and crash-loops the container.

    This is a regression test for a real outage: the project-scan feature
    shipped with `from app.services import project_scan` inside
    security_scan_service, and the control plane container restarted in a
    loop with ModuleNotFoundError: No module named 'app'.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "control_plane"
    offenders = []
    pattern = re.compile(r"^\s*(?:from\s+app[\s.]|import\s+app\b)", re.M)
    for py in root.rglob("*.py"):
        if "__pycache__" in str(py):
            continue
        for m in pattern.finditer(py.read_text(encoding="utf-8", errors="replace")):
            line = py.read_text(errors="replace")[:m.start()].count("\n") + 1
            offenders.append(f"{py.relative_to(root.parent)}:{line}")
    assert not offenders, (
        "control_plane must not import the engine package `app`: "
        + ", ".join(offenders))


def test_the_shared_package_does_not_import_either_tier():
    """scanning/ is copied into both images, so it can depend on neither."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "scanning"
    bad = re.compile(r"^\s*(?:from|import)\s+(app|control_plane)\b", re.M)
    offenders = [str(py.name) for py in root.rglob("*.py")
                 if "__pycache__" not in str(py)
                 and bad.search(py.read_text(encoding="utf-8", errors="replace"))]
    assert not offenders, f"scanning/ must stay tier-neutral: {offenders}"


def test_the_control_plane_image_carries_the_shared_package():
    """A COPY that is missing turns into a crash loop, not a build error."""
    import pathlib
    df = (pathlib.Path(__file__).resolve().parent.parent
          / "control_plane" / "Dockerfile").read_text()
    assert "COPY scanning" in df


# ── Repository scanning is off, and off means absent ────────────────────────

def _render(name: str, *, repo_scan: bool) -> str:
    """The page exactly as the control plane would serve it."""
    from control_plane.core.config import settings
    from control_plane.main import _page
    was = settings.repo_scan_enabled
    settings.repo_scan_enabled = repo_scan
    try:
        return _page(name)
    finally:
        settings.repo_scan_enabled = was


def test_repo_scanning_ships_off():
    from control_plane.core.config import settings
    assert settings.repo_scan_enabled is False


def test_the_repo_panel_is_cut_from_the_page_not_merely_hidden():
    """Hidden markup is one devtools edit from a live POST; this checks the
    block never reaches the browser at all."""
    html = _render("security_scans.html", repo_scan=False)
    assert "Scan a repository" not in html
    assert 'id="target"' not in html
    assert 'id="go"' not in html


def test_the_rest_of_the_page_survives_the_cut():
    html = _render("security_scans.html", repo_scan=False)
    assert "Your email" in html          # the other panel is untouched
    assert 'id="rows"' in html           # the scan list still renders
    assert html.rstrip().endswith("</html>")


def test_the_panel_comes_back_when_the_flag_is_on():
    html = _render("security_scans.html", repo_scan=True)
    assert "Scan a repository" in html
    assert 'id="go"' in html


def test_the_handler_tolerates_the_missing_button():
    """The click handler is registered optionally, so the page's own script
    does not die before it reaches `load()`.

    Read from the script file rather than the page: the code moved out of
    the template when the CSP turned out to forbid inline scripts."""
    import pathlib

    js = (pathlib.Path(__file__).resolve().parent.parent / "control_plane"
          / "static" / "js" / "security_scans.js").read_text()
    assert 'getElementById("go")?.addEventListener' in js


# ── Starting a scan ─────────────────────────────────────────────────────────

def test_an_identified_agent_can_start_a_scan(monkeypatch):
    """Regression: the username was popped from **meta inside an `or`, so
    the pop was short-circuited exactly when the caller WAS identified.
    Every signed-in agent scan died with "multiple values for keyword
    argument 'username'"; anonymous ones were fine, which is why it was not
    caught until an agent ran end to end."""
    import asyncio

    from control_plane.services import security_scan_service as svc

    seen = {}

    async def fake_create(scan_id, **kw):
        seen.update(kw)
        return scan_id

    monkeypatch.setattr(svc.secscan_repo, "create_scan", fake_create)
    scan_id = asyncio.run(svc.start(
        source="agent",
        user={"user_id": 7, "username": "admin", "email": "a@example.com"},
        username="whoever-the-agent-said", email="agent@example.com",
        hostname="laptop", os_name="Darwin"))

    assert scan_id
    # The session wins over whatever the agent claimed about itself.
    assert seen["username"] == "admin"
    assert seen["email"] == "a@example.com"
    assert seen["hostname"] == "laptop"


def test_an_anonymous_agent_keeps_the_name_it_claimed(monkeypatch):
    import asyncio

    from control_plane.services import security_scan_service as svc

    seen = {}

    async def fake_create(scan_id, **kw):
        seen.update(kw)
        return scan_id

    monkeypatch.setattr(svc.secscan_repo, "create_scan", fake_create)
    asyncio.run(svc.start(source="agent", user=None,
                          username="priya", email="p@example.com"))
    assert seen["username"] == "priya"
    assert seen["email"] == "p@example.com"
    assert seen["user_id"] is None


# ── The CSP forbids inline scripts ──────────────────────────────────────────

def test_no_template_carries_an_inline_script():
    """Regression, and a bad one: the scan pages shipped with inline
    <script> blocks, which the control plane's own
    `script-src 'self' 'unsafe-eval'` refuses. Every one of those pages
    rendered as an empty shell in deployment -- correct markup, correct
    API, no JavaScript -- and nothing failed loudly enough to notice.
    Tests passed because they render templates, not run them.
    """
    import pathlib
    import re

    tpl_dir = (pathlib.Path(__file__).resolve().parent.parent
               / "control_plane" / "templates")
    inline = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S")
    offenders = [p.name for p in tpl_dir.glob("*.html")
                 if inline.search(p.read_text(encoding="utf-8"))]
    assert not offenders, (
        f"inline <script> is blocked by the CSP: {offenders}. "
        "Move the code to control_plane/static/js/ and load it with src=.")


def test_every_page_script_the_templates_ask_for_exists():
    """A src= that 404s fails just as silently as an inline block."""
    import pathlib
    import re

    base = pathlib.Path(__file__).resolve().parent.parent / "control_plane"
    missing = []
    for tpl in (base / "templates").glob("*.html"):
        for src in re.findall(r'<script[^>]*\bsrc="(/static/[^"]+)"',
                              tpl.read_text(encoding="utf-8")):
            if not (base / src.removeprefix("/static/").join(("static/", ""))).exists():
                missing.append((tpl.name, src))
    assert not missing, f"templates reference scripts that are not there: {missing}"
