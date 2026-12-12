# Single-container image (interface + backend) for platforms that run one service, e.g. Railway.
# For the two-container setup with nginx, use docker-compose.yml instead.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend .
RUN npm run build

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN python -c "from ultralytics import YOLO; [YOLO(m) for m in ('yolo11s.pt', 'yolo11m.pt', 'yolo11n-pose.pt')]"
COPY backend/app app
COPY --from=web /web/dist /app/static

ENV FS_DATA_DIR=/data FS_STATIC_DIR=/app/static
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
