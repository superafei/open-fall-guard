# Stage 1: Install Python dependencies and prune unused tests, type stubs & non-S3 AWS service models
FROM python:3.12-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --no-compile --prefix=/install -r requirements.txt \
    && find /install -type d -name "tests" -prune -exec rm -rf {} + \
    && find /install -type f -name "*.pyi" -delete \
    && find /install/lib/python*/site-packages/botocore/data -mindepth 1 -maxdepth 1 -type d \
         ! -name "s3" ! -name "sts" -exec rm -rf {} +

# Optional: pre-bake ~9 MB yolov10n.onnx during CI release builds
ARG PRELOAD_MODEL=false
RUN mkdir -p /build/assets \
    && if [ "$PRELOAD_MODEL" = "true" ]; then \
         python3 -c "import urllib.request; urllib.request.urlretrieve('https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx', '/build/assets/yolov10n.onnx')"; \
       fi

# Stage 2: Minimal runtime image (no libgl1/Mesa/LLVM, no pip/wheel)
FROM python:3.12-slim

WORKDIR /app

RUN rm -rf /usr/local/lib/python*/site-packages/pip* \
           /usr/local/lib/python*/site-packages/wheel* \
           /usr/local/bin/pip*

COPY --from=builder /install /usr/local
COPY --from=builder /build/assets /app
COPY app.py .

# Build-time smoke test: verify all runtime imports and S3 client initialization succeed
RUN python3 -c "import cv2, numpy, onnxruntime, boto3; boto3.client('s3', region_name='ca-central-1')"

ENV YOLO_MODEL=/app/yolov10n.onnx \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

CMD ["python3", "app.py"]
