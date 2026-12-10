FROM python:3.12-slim

WORKDIR /app

# Install system dependencies cleanly
RUN apt-get update && apt-get install -y --no-install-recommends gcc && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1
ENV PORT=5000

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=6s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"5000\")}/health', timeout=5)"

CMD ["sh", "-c", "exec gunicorn -w 1 -k gthread --threads 8 --timeout 120 -b 0.0.0.0:${PORT:-5000} app:app"]
