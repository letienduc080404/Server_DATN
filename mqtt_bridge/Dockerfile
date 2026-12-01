FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir "paho-mqtt>=2.1.0,<3.0.0"

COPY bridge.py .

CMD ["python", "-u", "bridge.py"]
