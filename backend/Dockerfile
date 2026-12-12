FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU wheels by default (small image). docker-compose.gpu.yml switches to CUDA wheels.
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir torch torchvision --index-url ${TORCH_INDEX}

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the vision model into the image so the first start needs no download
RUN python -c "from ultralytics import YOLO; [YOLO(m) for m in ('yolo11s.pt', 'yolo11m.pt', 'yolo11n-pose.pt')]"

COPY app app

ENV FS_DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
