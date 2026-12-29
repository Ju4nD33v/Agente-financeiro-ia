# syntax=docker/dockerfile:1

# ---------- dependencias
FROM python:3.13-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt /tmp/requirements.txt

RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install -r /tmp/requirements.txt


# ---------- imagem final
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    ENVIRONMENT=production \
    LOG_FORMAT=json \
    STORAGE_DIR=/data/storage \
    # IPs de proxy confiaveis para X-Forwarded-For (lido pelo uvicorn).
    # Ajuste para o IP do proxy reverso/balanceador.
    FORWARDED_ALLOW_IPS=127.0.0.1

# Usuario sem privilegios. O codigo pertence ao root (somente leitura
# para a aplicacao); apenas o armazenamento de documentos e gravavel.
# Validador JPEG/PNG, atualizado pelo repositório da distribuição.
RUN apt-get update \
 && apt-get install -y --no-install-recommends imagemagick \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd --system app \
 && useradd --system --gid app --no-create-home --shell /usr/sbin/nologin app \
 && mkdir -p /data/storage \
 && chown app:app /data/storage \
 && chmod 700 /data/storage

WORKDIR /app

COPY --from=build /opt/venv /opt/venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY app ./app

USER app

VOLUME ["/data/storage"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Processos: WEB_CONCURRENCY (lido pelo uvicorn). Com mais de 1,
# configure RATE_LIMIT_STORAGE_URI=redis://...
# Migrations rodam separadas: docker run ... alembic upgrade head
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
