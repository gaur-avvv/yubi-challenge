FROM python:3.12.8-slim

WORKDIR /app

# Copy dependency files first for layer caching
COPY pyproject.toml ./
COPY . .

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Security: Run as non-root user
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

# Healthcheck for orchestration readiness
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1

CMD ["sh", "-c", "python -m unittest discover -s tests -v && python tools/benchmark.py"]
