# syntax=docker/dockerfile:1

# Stage 1: install the locked dependencies into a virtualenv. Only the lock files are
# copied, so this layer stays cached until they change (make lock).
FROM python:3.15-slim AS deps

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY requirements.lock requirements-dev.lock ./

# Set INSTALL_DEV=true for the dev image (tests, Ruff, mypy).
ARG INSTALL_DEV=false
RUN if [ "$INSTALL_DEV" = "true" ]; then lock=requirements-dev.lock; else lock=requirements.lock; fi \
    && pip install --require-hashes -r "$lock"

# Stage 2: optional vocal separation (docs/vocal-separation.md). Set WITH_VOCALS=true in .env.
# It brings its own Python, because the library does not work on 3.14 or newer yet. The lock
# file is for the CPU: containers rarely reach a graphics chip, and CUDA adds gigabytes.
FROM python:3.13-slim AS separator

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY separator/requirements-docker.lock /build/
ARG WITH_VOCALS=false
RUN mkdir /opt/separator \
    && if [ "$WITH_VOCALS" = "true" ]; then \
        cp -a /usr/local /opt/separator/python \
        && /opt/separator/python/bin/python3.13 -m venv /opt/separator/venv \
        && /opt/separator/venv/bin/pip install --no-deps --require-hashes \
            --extra-index-url https://download.pytorch.org/whl/cpu \
            -r /build/requirements-docker.lock; \
    fi

# Stage 3: slim runtime image running as a non-root user.
FROM python:3.15-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    SEPARATOR_VENV=/opt/separator/venv

# FFmpeg is the audio engine's fallback decoder for files libsndfile cannot read.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 app
WORKDIR /app

COPY --from=deps /opt/venv /opt/venv
COPY --from=separator /opt/separator /opt/separator
COPY --chown=app:app . .
# The SQLite database and project workspaces. Mount a volume here to keep them.
RUN mkdir -p /app/data && chown app:app /app/data

USER app
EXPOSE 8000

# Migrations run on every start; Alembic does nothing when the schema is current.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips='*'"]
