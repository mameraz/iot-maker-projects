FROM python:3.12-slim
RUN pip install --no-cache-dir "paho-mqtt>=2.1,<3" "prometheus-client>=0.20"
COPY exporter.py /app/exporter.py
USER 10001
EXPOSE 9105
CMD ["python", "-u", "/app/exporter.py"]
