# syntax=docker/dockerfile:1
# Sprinter server image: FastAPI app + feed worker (same image, different command), plus the
# built PWA when web/app exists. Base images are pinned by tag and digest (organisation policy).
# Each base image is named in a literal FROM line, the form Dependabot (docker ecosystem,
# .github/dependabot.yml) reads and updates; it does not resolve ARG values in FROM.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS python-base

# ---- 1. PWA (skipped when web/app/package.json is absent) -------------------------------------
# Static files only, so it runs on the build machine's platform: a multi-platform build runs npm
# once, natively, and every target platform copies the same /pwa.
FROM --platform=$BUILDPLATFORM node:24.24.0-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS web
WORKDIR /src/web
COPY web/ ./
# --ignore-scripts: no third-party install scripts run during the build (supply-chain hygiene).
RUN mkdir -p /pwa \
 && if [ -f app/package.json ]; then \
      npm ci --ignore-scripts --no-audit --no-fund \
      && npm run build --workspace app \
      && cp -R app/dist/. /pwa/; \
    fi

# ---- 2. Python environment (locked, no dev dependencies) --------------------------------------
FROM python-base AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3
WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock server/.python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY server/src ./src
# The project is installed editable, so /app is the repository root at runtime (config/ etc.).
RUN uv sync --locked --no-dev

# ---- 3. Runtime ---------------------------------------------------------------------------------
FROM python-base AS runtime
# Debian security updates published after the base image was built, and no pip (the app runs
# from the uv-built venv; pip and the packages it vendors are not needed at runtime).
# SECURITY_UPDATES_STAMP is part of the cache key of every RUN below: CI passes its run id, so each
# CI run applies the updates of that moment, and the builds within one run share the layer.
ARG SECURITY_UPDATES_STAMP=""
RUN echo "security updates stamp: ${SECURITY_UPDATES_STAMP:-none}" \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get upgrade --yes \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall --yes --no-input --root-user-action=ignore pip
RUN groupadd --system --gid 10001 sprinter \
 && useradd --system --uid 10001 --gid sprinter --home-dir /nonexistent --shell /usr/sbin/nologin sprinter \
 && mkdir -p /data \
 && chown 10001:10001 /data
WORKDIR /app
COPY --from=build /app/server /app/server
COPY config/ /app/config/
COPY data/stations/ /app/stations/
# NS's standard change time per station (CC0, decision D28): the worker's snapshot build reads it
# from /app/data/official (sprinter_data.settings.CHANGE_TIMES_FILE). Nothing in the image
# contacts NDOV.
COPY data/official/ns-change-times.csv /app/data/official/ns-change-times.csv
COPY --from=web /pwa /app/pwa
ENV PATH="/app/server/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPRINTER_DATA_DIR=/data \
    SPRINTER_STATIC_DIR=/app/pwa \
    SPRINTER_STATIONS_DIR=/app/stations \
    FORWARDED_ALLOW_IPS=127.0.0.1 \
    MALLOC_ARENA_MAX=2
USER 10001:10001
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
# The uvicorn access log is off (it records query strings); the app logs route templates (D16).
# --proxy-headers trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (set it to NPM's address).
CMD ["uvicorn", "--factory", "sprinter_api.app:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers", "--no-server-header"]
