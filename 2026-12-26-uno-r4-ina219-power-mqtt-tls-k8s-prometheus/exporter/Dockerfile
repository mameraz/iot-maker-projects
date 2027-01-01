FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ina219_power_exporter.py .
RUN useradd --system --uid 10001 exporter
USER 10001
EXPOSE 9108
CMD ["python", "-u", "ina219_power_exporter.py"]
