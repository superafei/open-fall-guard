FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

# Keep ONNX weights persistent or optionally pre-baked during CI release builds
ENV YOLO_MODEL=/app/yolov10n.onnx
ARG PRELOAD_MODEL=false
RUN if [ "$PRELOAD_MODEL" = "true" ]; then \
      python3 -c "import urllib.request; urllib.request.urlretrieve('https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx', '/app/yolov10n.onnx')"; \
    fi

CMD ["python3", "app.py"]
