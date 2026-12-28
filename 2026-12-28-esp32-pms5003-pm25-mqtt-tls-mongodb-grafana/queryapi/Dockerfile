FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY query_api.py .
RUN useradd --system --uid 10002 queryapi
USER queryapi
EXPOSE 8080
CMD ["python", "-u", "query_api.py"]
