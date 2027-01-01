FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ingest.py .
RUN useradd --system --uid 10001 ingest
USER ingest
CMD ["python", "-u", "ingest.py"]
