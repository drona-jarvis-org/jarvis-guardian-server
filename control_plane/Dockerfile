# Jarvis Guardian control plane.
#
# The tier the agents talk to: policy, audit, dashboard and masking gateway.
# Separate from the detection engine's image on purpose — this one carries no
# model stack, so it is ~200 MB against the engine's 2.13 GB and it answers a
# dashboard immediately instead of waiting for spaCy to load. A test
# (`test_control_plane_has_no_llm_layer`) keeps it that way.
#
# Built from the REPOSITORY ROOT, not from this directory, because the build
# context has to include control_plane/ as a package:
#   docker build -f control_plane/Dockerfile -t jarvis-guardian-control-plane .
# docker-compose.yml does this for you.

# ── build ────────────────────────────────────────────────────────────────────
FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# asyncpg ships manylinux wheels, so no compiler is needed in the normal case.
# build-essential is here for the architectures where it is not, and it stays
# out of the runtime stage either way.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /w
COPY control_plane/requirements.txt .
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --upgrade pip \
 && /opt/venv/bin/pip install -r requirements.txt

# ── runtime ──────────────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl tini \
 && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/venv /opt/venv

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    JG_CP_DATA_DIR=/data

WORKDIR /srv
# Only the package. The engine's source, its config and the model cache have
# no business in an image that must never grow a model dependency.
# The stdlib-only file-scanning primitives, shared with the engine image.
# Without this the control plane imports scanning.* and crash-loops on
# ModuleNotFoundError -- which is exactly how it failed the first time the
# project-scan feature was deployed.
COPY scanning /srv/scanning
COPY control_plane /srv/control_plane

# Non-root. This process holds session cookies, api-key hashes and the
# anonymisation pools; it is not one to run as uid 0.
RUN useradd --system --uid 10002 --home /srv guardian \
 && mkdir -p /data/logs /data/installers \
 && chown -R guardian:guardian /srv /data
USER guardian

EXPOSE 8610

ENTRYPOINT ["/usr/bin/tini", "--"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=5 \
  CMD curl -fsS http://localhost:8610/health || exit 1

# One worker by default. More is fine and supported — the stores that used to
# be per-process are in Redis — but it needs JG_CP_REDIS_URL set, which
# docker-compose.yml does. Raise with JG_CP_WORKERS.
CMD ["sh", "-c", "exec uvicorn control_plane.main:app --host 0.0.0.0 --port 8610 --workers ${JG_CP_WORKERS:-1} --proxy-headers --forwarded-allow-ips '*'"]
