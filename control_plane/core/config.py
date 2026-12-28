"""
Jarvis Guardian control plane — settings (env-driven, typed).

Every value here is read from the environment, prefixed `JG_CP_`, so a
deployment is configured by `.env` and `docker-compose.yml` alone and nothing
in this file needs editing. The detection engine in `app/` uses the `JG_`
prefix; the two services share one `.env` and never share a variable name.

This service makes NO model calls of its own. Every detection, masking and
anonymisation decision is delegated over HTTP to the detection engine — see
`control_plane/services/guard_client.py` and the `engine_*` settings below.
Model tiers, prompts and provider credentials are configured there.
"""
from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JG_CP_", env_file=".env", extra="ignore")

    # ── App ──────────────────────────────────────────────────────────────────
    app_name: str = "Jarvis Guardian"
    app_version: str = "2.5.0"

    # Public origin of this server, as a browser reaches it. Used to build the
    # install one-liner and the device-login URL shown to users. Empty means
    # "derive it from the incoming request", which is right for a single host
    # and wrong behind a proxy that rewrites Host -- set it explicitly there.
    public_base_url: str = ""

    # ── Storage ──────────────────────────────────────────────────────────────
    # Uploaded agent binaries/installers live here. A named volume in compose.
    data_dir: Path = Path("/data")

    # ── Database (PostgreSQL) ────────────────────────────────────────────────
    # asyncpg DSN -- plain `postgresql://`, NOT SQLAlchemy's
    # `postgresql+psycopg2://`. The detection engine uses the latter; they are
    # different drivers and the URLs are not interchangeable.
    database_url: str = "postgresql://guardian:guardian@localhost:5432/guardian"
    db_pool_min: int = 1
    db_pool_max: int = 10
    db_command_timeout: float = 30.0

    # ── Cache (Redis) ────────────────────────────────────────────────────────
    # Holds the anonymisation pools and the gateway's mask literals. Both are
    # sensitive, and both are deliberately NOT persisted: compose runs Redis
    # with `--save "" --appendonly no`, so they live in memory with a TTL and
    # a restart simply starts fresh. Empty disables Redis and falls back to a
    # per-process dictionary -- correct only for a single worker, which is why
    # a multi-worker deployment must set this. See SECURITY.md.
    redis_url: str = ""

    # ── Logging ──────────────────────────────────────────────────────────────
    # "debug" logs full request bodies, prompts and content. That is a
    # deliberate foot-gun for a service that handles other people's secrets,
    # so the default here is "info" -- operational metadata only.
    log_level: str = "info"

    # ── Auth ─────────────────────────────────────────────────────────────────
    admin_username: str = "admin"
    # The first-boot admin password. Leave it empty and the server generates a
    # strong one, prints it once, and marks the account must-change. There is
    # deliberately no default password: a security console whose credentials
    # are published in its own source is not one.
    admin_password: str = ""

    api_key_ttl: int = 60 * 60 * 24 * 90   # issued api_key validity (90 days)
    session_ttl: int = 60 * 60 * 24 * 7    # dashboard session cookie (7 days)
    device_code_ttl: int = 60 * 10         # browser-login code lifetime (10 min)

    # Set false ONLY for a local http:// trial. Over plain http a Secure
    # cookie is never sent back, so the dashboard cannot log in at all.
    session_cookie_secure: bool = True
    session_cookie_samesite: str = "lax"

    # Take the client IP from X-Forwarded-For / X-Real-IP. Off by default:
    # with no proxy in front, anyone can set that header, and the login
    # throttle counts per IP -- trusting it unconditionally would let a single
    # attacker present a fresh address on every guess and never be limited.
    # Turn it on only when a proxy you control sets the header.
    trust_proxy_headers: bool = False

    default_globally_enabled: bool = True  # Guardian ON for everyone on a fresh DB

    # ── PII pipeline ─────────────────────────────────────────────────────────
    # pii_chunk_chars: client-side chunk size in characters -- every prompt,
    #   attached file and tool/MCP result is split this way before being sent.
    # pii_batch_size:  how many chunks a client sends per request.
    # Both are served to clients via GET /api/v1/pii/config, so the whole
    # fleet picks up a change without redeploying the agent.
    pii_default_enabled: bool = True
    pii_chunk_chars: int = 4000
    pii_batch_size: int = 10
    pii_pool_ttl: int = 60 * 60 * 24        # pool lifetime (seconds)

    # ── URL / download guard ─────────────────────────────────────────────────
    # Intercepts shell commands that fetch from the network (curl/wget/git and
    # package managers). A URL whose host is not whitelisted prompts the user;
    # whitelisted hosts pass silently. Deterministic -- no model involved.
    url_default_enabled: bool = True
    url_default_whitelist: list[str] = Field(default_factory=lambda: [
        "pypi.org", "files.pythonhosted.org", "registry.npmjs.org",
        "registry.yarnpkg.com", "crates.io", "static.crates.io",
        "proxy.golang.org", "rubygems.org", "packagist.org",
        "formulae.brew.sh", "ghcr.io", "deb.debian.org", "dl-cdn.alpinelinux.org",
        "github.com", "raw.githubusercontent.com", "objects.githubusercontent.com",
        "gitlab.com", "bitbucket.org",
    ])

    # ── File-read sensitivity mode: block | mask-send | let-go ───────────────
    file_mode: str = "block"

    # ── Masking gateway ──────────────────────────────────────────────────────
    # The agent points ANTHROPIC_BASE_URL at this server; the gateway masks
    # registered secrets in the outgoing body, forwards upstream, then
    # de-anonymises the reply on the way back.
    # Fixed upstreams, chosen by provider NAME in the gateway path. Never a
    # target supplied by the caller: a gateway that forwards wherever it is
    # told is an open proxy, and this one carries a credential in the path.
    gateway_anthropic_upstream: str = "https://api.anthropic.com"
    # Anything speaking the OpenAI chat-completions dialect. Point it at your
    # own LiteLLM/vLLM/Ollama to keep the traffic inside your network.
    gateway_openai_upstream: str = "https://api.openai.com"
    # Scan the outgoing request itself, rather than only substituting values
    # an agent has already pooled. Without this the gateway protects nothing
    # on a machine with no agent installed -- the pool is empty, so there is
    # nothing to substitute -- which is the opposite of what "point your base
    # URL here and you are covered" promises. It costs one engine call per
    # request; set false where that latency matters more than the coverage.
    gateway_scan_requests: bool = True
    # What to do when that scan CANNOT run -- engine down, wrong credentials,
    # a timeout. False (the default) refuses the request with 502. True
    # forwards it with only the existing pool substituted, which on a machine
    # with no agent means forwarding the raw PII.
    #
    # It defaults to closed because the alternative is the worst outcome this
    # tier can produce: the caller is told 200 OK, the data is on the wire in
    # clear, and nothing in the reply says protection was skipped. A DLP
    # control that fails open silently is indistinguishable from one that is
    # working, right up until the breach review. Operators who would rather
    # keep answering than keep the data in are free to set this true, but it
    # has to be a decision somebody made, not a default they inherited.
    gateway_fail_open: bool = False
    gateway_connect_timeout: float = 10.0
    gateway_read_timeout: float = 300.0    # streaming replies run long

    # ── Server-side repository scanning ─────────────────────────────────────
    # Clone a repository (or every repository under an org) on the server and
    # scan it there. Off by default: it is the one feature here that reaches
    # out to a third-party host with a credential the operator supplies, and
    # it is not ready to be offered to everyone who can sign in.
    #
    # The code stays in the tree -- services/repo_scan_service.py, the
    # /security-scan/repo route and the dashboard panel are all intact. This
    # flag is the only thing standing between them and a user: set it true
    # and the panel renders and the route answers again.
    repo_scan_enabled: bool = False

    # ── Document extraction (Apache Tika) ───────────────────────────────────
    # Office files, PDFs, images and mail are containers, not text: without
    # an extractor a folder of contracts scans "clean" because nothing in it
    # could be decoded. Tika is Java, so it runs as its own container rather
    # than inside either Python tier.
    #
    # Empty URL switches extraction off -- those files are then reported as
    # skipped, never as scanned, because a scanner that quietly reads nothing
    # is worse than one that says it could not.
    tika_url: str = "http://tika:9998"
    tika_timeout: float = 120.0       # OCR on a long scan is not quick
    tika_concurrency: int = 4         # Tika forks a JVM per document
    tika_ocr_languages: str = "eng"   # "eng+fra" for more than one
    # auto    images always, PDFs only when the text layer comes back empty
    # always  OCR every PDF as well (slow; Tika warns about this itself)
    # off     embedded text only, images skipped
    tika_ocr: str = "auto"

    # ── Detection engine (the `app/` service in this repo) ───────────────────
    # Empty URL means "not configured" -- callers treat the feature as
    # unavailable rather than failing hard (see services/guard_client.py).
    # The key/secret pair comes from the engine's POST /api/v1/apps/register.
    engine_url: str = ""
    engine_app_key: str = ""
    engine_app_secret: str = ""            # set via env only -- never commit
    # Bootstrap only. When the pair above is empty, this service registers
    # itself with the engine once to mint one (see services/engine_bootstrap).
    # Without it a stock `docker compose up` has no engine credentials at all,
    # every scan 401s, and the gateway has nothing to protect requests with.
    # Never used for data-plane calls.
    engine_admin_token: str = ""           # set via env only -- never commit
    # Where the minted pair is cached, so a restart reuses it instead of
    # minting a new app on every boot.
    engine_credentials_path: str = "/data/engine_app.json"
    # 60s proved too tight once /guardian/inspect began running the credential
    # and PII chains concurrently against the same model endpoint: the scan
    # timed out and its verdict was lost. Sized for the slower chain under
    # contention rather than in isolation.
    engine_timeout: int = 120

    @field_validator("session_cookie_samesite")
    @classmethod
    def _samesite(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("lax", "strict", "none"):
            raise ValueError("session_cookie_samesite must be lax, strict or none")
        return v

    @field_validator("file_mode")
    @classmethod
    def _file_mode(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("block", "mask-send", "let-go"):
            raise ValueError("file_mode must be block, mask-send or let-go")
        return v

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def generated_admin_password(self) -> str:
        """A fresh, strong password for first boot when none was supplied."""
        return secrets.token_urlsafe(18)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
