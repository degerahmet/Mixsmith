# syntax=docker/dockerfile:1

# Stage 1: install dependencies into a virtualenv. Only pyproject.toml is copied,
# so this layer stays cached until dependencies change.
FROM python:3.15-slim AS deps

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY pyproject.toml .

# Set INSTALL_DEV=true for the dev image (tests, Ruff, mypy).
ARG INSTALL_DEV=false
RUN python - > requirements.txt <<'EOF'
import os, tomllib
project = tomllib.load(open("pyproject.toml", "rb"))["project"]
deps = project["dependencies"]
if os.environ["INSTALL_DEV"] == "true":
    deps += project["optional-dependencies"]["dev"]
print("\n".join(deps))
EOF
RUN pip install -r requirements.txt

# Stage 2: slim runtime image running as a non-root user.
FROM python:3.15-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# FFmpeg is the audio engine's fallback decoder for files libsndfile cannot read.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 app
WORKDIR /app

COPY --from=deps /opt/venv /opt/venv
COPY --chown=app:app . .
# The SQLite database and project workspaces. Mount a volume here to keep them.
RUN mkdir -p /app/data && chown app:app /app/data

USER app
EXPOSE 8000

# Migrations run on every start; Alembic does nothing when the schema is current.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips='*'"]
