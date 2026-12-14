FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Berlin')"
COPY *.py termin_watch/
USER 10001:10001
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os,time; exit(time.time()-os.stat('/tmp/heartbeat').st_mtime>240)"]
CMD ["python", "-m", "termin_watch.monitor"]
