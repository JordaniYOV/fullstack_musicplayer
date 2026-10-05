FROM python:3.11-slim

WORKDIR /app

COPY requirements/celery.txt .
RUN pip install --no-cache-dir -r celery.txt

COPY . .

RUN mkdir -p /app/logs
