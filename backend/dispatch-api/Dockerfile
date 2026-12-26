FROM python:3.12-slim

WORKDIR /app
COPY backend/dispatch-api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/dispatch-api/app ./app
COPY frontend/driver-web ./driver-web
ENV DRIVER_WEB_DIR=/app/driver-web
EXPOSE 8081

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8081"]
