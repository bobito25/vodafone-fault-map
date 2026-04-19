FROM python:3.11-slim

WORKDIR /app

# Keep Python output unbuffered for easier log viewing in docker logs.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Optional dependency used by helper scripts in this repo.
RUN pip install --no-cache-dir "overpy>=0.7.0"

EXPOSE 8000

# Bind to all interfaces so the dashboard is reachable from host browser.
CMD ["python", "dashboard.py", "--host", "0.0.0.0", "--port", "8000"]
