FROM python:3.12.8-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src

# Copy dependency files first for layer caching
COPY pyproject.toml ./
COPY . .

# Security: run as a non-root user
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

# Judge/test image: the default command runs the full offline verification and
# exits 0.  It intentionally does NOT start a long-running server, and it has
# no HEALTHCHECK because a batch container has no service to probe.
CMD ["python", "tools/judge_check.py"]
