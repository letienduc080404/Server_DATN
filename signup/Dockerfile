FROM python:3.12-slim
RUN pip install --no-cache-dir gunicorn==23.0.0 && useradd -r -u 10001 signup && install -d -o signup /state
WORKDIR /srv
COPY service.py .
USER signup
CMD ["gunicorn", "--workers=1", "--worker-class=sync", "--timeout=90", "--bind=0.0.0.0:8000", "service:application"]
