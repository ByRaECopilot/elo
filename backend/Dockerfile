FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
WORKDIR /srv
# Capa de dependencias: solo se invalida si cambian pyproject/uv.lock.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apoyo ./apoyo
RUN uv sync --frozen --no-dev --no-editable
# Sin root: el volumen nombrado hereda este dueño al crearse vacío.
RUN useradd --system --uid 10001 --home-dir /srv apoyo && mkdir /data && chown apoyo /data
USER apoyo
ENV PATH="/srv/.venv/bin:$PATH" APP_ENV=prod APOYO_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
# IP real del cliente (rate limit): solo se confía en X-Forwarded-For de la subred interna del compose
# (172.28.0.0/24, fija en docker-compose.yml). El backend no publica puertos: solo Caddy llega ahí.
# Un solo worker: los topes de rate/LLM y el scheduler viven en memoria del proceso.
CMD ["uvicorn", "apoyo.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "172.28.0.0/24", "--no-server-header"]
