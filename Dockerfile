FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app
# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev

# uid 1000 so a key file owned by the usual first user on the host is readable.
# /data is created here so a fresh named volume inherits its ownership.
# Not named "sync": Debian already has a system user of that name.
RUN useradd --uid 1000 --create-home app && mkdir /data && chown app /data
USER app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

CMD ["python", "-m", "todoist_gcal_sync.runner", "--config", "/config/config.yaml", "--state", "/data/state.sqlite", \
     "--key-file", "/run/secrets/google-service-account.json"]
