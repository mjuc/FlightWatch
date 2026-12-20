FROM python:3.12-slim
WORKDIR /app
# system libs needed by opencv (cv2) which protonmail-api-client imports for captcha solving
RUN apt-get update && apt-get install -y --no-install-recommends \
        libxcb1 libgl1 libglib2.0-0 libxext6 libsm6 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
