FROM python:3.12-slim
RUN pip install --no-cache-dir "paho-mqtt==2.1.0" "psycopg[binary]==3.2.3" \
 && useradd -r -u 10001 bridge
USER bridge
WORKDIR /app
COPY bridge.py .
CMD ["python", "-u", "bridge.py"]
