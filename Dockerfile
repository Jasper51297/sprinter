# syntax=docker/dockerfile:1
# Sprinter server image: FastAPI app + feed worker (same image, different command), plus the
# built PWA when web/app exists. Base images are pinned by digest (organisation policy).
# .github/dependabot.yml does not cover the docker ecosystem, so digest bumps are made by hand.

ARG PYTHON_IMAGE=python:3.13.12-slim@sha256:f1927c75e81efd1e091dbd64b6c0ecaa5630b38635a3d1c04034ac636e1f94c8
ARG NODE_IMAGE=node:24.22.1-slim@sha256:be8204d4bd327363357f532187b752ff62759c31bedf98e9e18fc08c9cbd605c
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.10.1@sha256:452e02b117acd2d4eb3ba81a607bed9733b101b6c49492e352b1973463389012

FROM ${UV_IMAGE} AS uv

# ---- 1. PWA (skipped when web/app/package.json is absent) -------------------------------------
FROM ${NODE_IMAGE} AS web
WORKDIR /src/web
COPY web/ ./
# --ignore-scripts: no third-party install scripts run during the build (supply-chain hygiene).
RUN mkdir -p /pwa \
 && if [ -f app/package.json ]; then \
      npm ci --ignore-scripts --no-audit --no-fund \
      && npm run build --workspace app \
      && cp -r app/dist/. /pwa/; \
    fi

# ---- 2. Python environment (locked, no dev dependencies) --------------------------------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3
WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock server/.python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY server/src ./src
# The project is installed editable, so /app is the repository root at runtime (config/ etc.).
RUN uv sync --locked --no-dev

# ---- 3. Runtime ---------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 sprinter \
 && useradd --system --uid 10001 --gid sprinter --home-dir /nonexistent --shell /usr/sbin/nologin sprinter \
 && mkdir -p /data \
 && chown 10001:10001 /data
WORKDIR /app
COPY --from=build /app/server /app/server
COPY config/ /app/config/
COPY data/stations/ /app/stations/
COPY --from=web /pwa /app/pwa
ENV PATH="/app/server/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPRINTER_DATA_DIR=/data \
    SPRINTER_STATIC_DIR=/app/pwa \
    SPRINTER_STATIONS_DIR=/app/stations \
    FORWARDED_ALLOW_IPS=127.0.0.1
USER 10001:10001
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
# The uvicorn access log is off (it records query strings); the app logs route templates (D16).
# --proxy-headers trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (set it to NPM's address).
CMD ["uvicorn", "--factory", "sprinter_api.app:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers", "--no-server-header"]
