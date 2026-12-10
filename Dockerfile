# Base stage
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 appuser


# Test stage
FROM base AS test

COPY . .

RUN python scripts/make_data.py --output-dir /app/data

RUN mkdir -p /app/docs /app/auditpilot/.adk \
    && chown -R appuser:appuser /app

USER appuser

CMD ["pytest", "-q"]


# Runtime stage
FROM base AS runtime

ENV ADK_FORCE_LOCAL_STORAGE=1

COPY . .

RUN python scripts/make_data.py --output-dir /app/data \
    && rm -f /app/data/ground_truth.csv \
    && mkdir -p /app/docs /app/auditpilot/.adk \
    && touch /app/audit_trail.jsonl \
    && chown -R appuser:appuser /app/data /app/docs /app/auditpilot/.adk \
    && chown appuser:appuser /app/audit_trail.jsonl \
    && chown appuser:appuser /app

USER appuser

EXPOSE 8080

CMD ["python", "main.py"]
