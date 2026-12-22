# Jarvis Guardian detection server.
#
# Two stages so the compiler toolchain needed to build psycopg2 and the
# scientific wheels does not ship in the runtime image.
#
# Model weights are NOT baked in. spaCy's en_core_web_lg is ~587MB and the
# GLiNER checkpoints are larger; baking them would put several gigabytes into
# every layer push for files that change on a different cadence from the code.
# They are fetched on first start into /models, which docker-compose.yml backs
# with a named volume, so the download happens once per host and not once per
# image pull.

# ── build ────────────────────────────────────────────────────────────────────
FROM python:3.12-slim AS build

# CPU-only torch by default. torch on PyPI is the CUDA build and drags in the
# bundled NVIDIA runtime libraries, which took the finished image to 9.13 GB
# against 2.13 GB with the CPU wheels -- both measured in CI. Nothing in the
# default configuration can use them: Presidio's spaCy engine is CPU-only by design, and the optional NER
# ensemble that could use a GPU ships disabled.
#
# For a GPU host, build with the CUDA index instead:
#   docker build --build-arg TORCH_INDEX_URL=https://pypi.org/simple -t jarvis-guardian .
# and run with docker-compose.gpu.yml. A CPU-only image cannot use a GPU
# however the container is started, so that rebuild is required, not optional.
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /w
COPY requirements.txt .
# Installed into a venv so the whole tree copies to the runtime stage as one
# directory, with no second resolve.
#
# torch goes in first from its own index so the CPU build is what lands;
# requirements.txt then resolves against an already-satisfied torch. --extra-
# index-url rather than --index-url, because everything else comes from PyPI.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --upgrade pip \
 && /opt/venv/bin/pip install --extra-index-url "${TORCH_INDEX_URL}" \
        "$(grep -E '^torch==' requirements.txt)" \
 && /opt/venv/bin/pip install --extra-index-url "${TORCH_INDEX_URL}" \
        -r requirements.txt

# ── runtime ──────────────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

# libpq5 is psycopg2's runtime half; curl is the healthcheck's.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl tini \
 && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/venv /opt/venv

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    # One cache root for every model library, so a single volume covers them.
    HF_HOME=/models/huggingface \
    TRANSFORMERS_CACHE=/models/huggingface \
    JG_MODEL_DIR=/models

WORKDIR /app
COPY . /app

# Run as a non-root user. A process whose whole job is reading other people's
# sensitive documents is exactly the one that should not be root.
RUN useradd --system --uid 10001 --home /app guardian \
 && mkdir -p /models /app/logs /app/db \
 && chown -R guardian:guardian /app /models
USER guardian

EXPOSE 8600

# tini reaps the children torch's dataloaders leave behind, so a stopped
# container does not linger with zombies.
ENTRYPOINT ["/usr/bin/tini", "--"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=5 \
  CMD curl -fsS http://localhost:8600/health || exit 1

CMD ["./docker/entrypoint.sh"]
