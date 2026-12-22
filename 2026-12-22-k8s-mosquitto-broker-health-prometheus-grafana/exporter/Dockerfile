FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mosquitto_sys_exporter.py .
RUN useradd --uid 10001 --no-create-home exporter
USER 10001
EXPOSE 9344
CMD ["python", "mosquitto_sys_exporter.py"]
