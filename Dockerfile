FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV HOST=0.0.0.0
ENV PORT=8000
ENV DB_PATH=/data/measurements.db

WORKDIR /app

COPY . /app

RUN if [ -f requirements.txt ]; then pip install --no-cache-dir -r requirements.txt; fi && groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser && mkdir -p /data && chown -R appuser:appgroup /data /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=3 CMD ["python", "-m", "app.storage", "--healthcheck", "--url", "http://127.0.0.1:8000/health"]

CMD ["python", "-m", "app.storage", "--entrypoint"]
