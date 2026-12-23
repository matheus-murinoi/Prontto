FROM python:3.11-slim

ARG INSTALL_EXTRAS=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ffmpeg é necessário para transcodificação ultrarrápida OGG/Opus (WhatsApp PTT `voice: true`)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libpq-dev \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY apps ./apps
COPY packages ./packages
COPY db ./db

RUN if [ -n "$INSTALL_EXTRAS" ]; then \
        pip install --no-cache-dir -e ".[$INSTALL_EXTRAS]"; \
    else \
        pip install --no-cache-dir -e .; \
    fi

# Executa como usuário sem privilégios de root em produção
RUN useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["uvicorn", "apps.whatsapp_gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
