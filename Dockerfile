FROM python:3.11-slim

WORKDIR /app
COPY . /app

ENV PYTHONUNBUFFERED=1
EXPOSE 8003

# Default runs the anonymized public demo sandbox; for production persistent DB, override CMD:
# docker run -p 8003:8003 -v dqms-data:/app/data <image> python3 server.py --host 0.0.0.0 --db /app/data/dqms.sqlite3
CMD ["python3", "server.py", "--demo", "--public-demo", "--host", "0.0.0.0"]
