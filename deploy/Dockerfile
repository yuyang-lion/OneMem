FROM python:3.11-slim

LABEL org.opencontainers.image.title="personal-memory-mcp" \
      org.opencontainers.image.description="Zero-dependency cross-client AI long-term memory MCP server with a choice of SQLite or WeKnora" \
      org.opencontainers.image.licenses="MIT"

RUN addgroup --system app && adduser --system --ingroup app app

WORKDIR /app
COPY src/server.py src/onemem_connector.py src/backup_to_markdown.py src/history_import.py src/weknora_receipts.py src/migrate_weknora_receipts.py /app/

COPY src/onemem_console/*.py src/onemem_console/*.html src/onemem_console/*.js src/onemem_console/*.css /app/onemem_console/
COPY src/onemem_connect/*.py /app/onemem_connect/

RUN mkdir -p /app/data && chown -R app:app /app
USER app

ENV MEMORY_MCP_HOST=0.0.0.0 \
    MEMORY_MCP_PORT=3789 \
    MEMORY_DATA_DIR=/app/data \
    PYTHONUNBUFFERED=1

EXPOSE 3789

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import os, urllib.request; port=os.environ.get('MEMORY_MCP_PORT','3789'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

CMD ["python3", "/app/server.py", "--http"]
