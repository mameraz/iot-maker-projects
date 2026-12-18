FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ingest.py .
RUN chmod +x /app/ingest.py

USER nobody
CMD ["python3", "-u", "/app/ingest.py"]
