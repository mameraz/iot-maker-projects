FROM python:3.12-slim
RUN pip install --no-cache-dir paho-mqtt==2.1.0 pymongo==4.10.1 numpy scipy
WORKDIR /app
COPY ingest.py sim.py ./
CMD ["python", "-u", "ingest.py"]
