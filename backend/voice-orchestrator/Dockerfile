FROM python:3.12-slim

WORKDIR /app
COPY backend/voice-orchestrator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/voice-orchestrator/app ./app
COPY frontend/sms-location-web ./location-web
ENV LOCATION_WEB_DIR=/app/location-web
EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
