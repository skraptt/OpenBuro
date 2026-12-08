FROM python:3.12-slim

RUN pip install --no-cache-dir uv==0.11.32

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY core ./core
COPY packs ./packs

RUN useradd --system --uid 10001 openburo \
    && mkdir -p /var/lib/openburo/files \
    && chown -R openburo /var/lib/openburo \
    && chmod 700 /var/lib/openburo/files
ENV OPENBURO_STORAGE_DIR=/var/lib/openburo/files
USER openburo

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn core.api.app:app --host 0.0.0.0 --port 8000 --proxy-headers"]
