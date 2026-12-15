FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# The python:* tag is only rebuilt periodically: pull Debian security updates
# (glibc, openssl, libzstd, ...) on top of it at build time.
RUN apt-get update \
    && apt-get -y upgrade --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM base AS test
COPY requirements*.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements-dev.txt && useradd --create-home app
COPY --chown=app:app . .
RUN mkdir -p /app/instance/uploads/schematics \
    && chmod 0700 /app/instance/uploads/schematics \
    && chown -R app:app /app/instance \
    && chown app:app /app

FROM base AS runtime
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt && useradd --create-home app
COPY --chown=app:app . .
RUN mkdir -p /app/instance/uploads/schematics \
    && chmod 0700 /app/instance/uploads/schematics \
    && chown -R app:app /app/instance \
    && chown app:app /app
USER app
EXPOSE 5000
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "wsgi:app"]
