FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_DEFAULT_TIMEOUT=60 PIP_RETRIES=10 \
    PATH="/opt/venv/bin:$PATH"
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# pip retries each download itself; the loop also covers a dropped connection mid-resolve.
RUN python -m venv /opt/venv \
    && for i in 1 2 3 4 5; do pip install . && exit 0; echo "pip install failed, retry $i"; sleep 5; done; exit 1

# Test image: the same code plus pytest and ruff. `docker build --target dev`.
FROM build AS dev
COPY tests ./tests
COPY scripts ./scripts
RUN for i in 1 2 3 4 5; do pip install -e ".[dev]" && exit 0; sleep 5; done; exit 1
CMD ["pytest", "-q"]

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

COPY --from=build /opt/venv /opt/venv
RUN useradd --create-home --uid 1000 bot \
    && mkdir -p /app/data \
    && chown bot:bot /app/data

WORKDIR /app
USER bot
VOLUME ["/app/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-m", "tenderbot", "healthcheck"]
# The default command is the demo: no token, no network. The real bot is `python -m tenderbot`
# with BOT_TOKEN set (see docker-compose.yml, profile "bot").
CMD ["python", "-m", "tenderbot", "demo", "--serve"]
