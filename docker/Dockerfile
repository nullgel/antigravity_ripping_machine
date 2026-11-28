# ==========================================
# Stage 1: Build React Dashboard Frontend
# ==========================================
FROM node:20-alpine AS frontend-builder
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src ./src
COPY frontend/public ./public
COPY frontend/index.html ./
COPY frontend/vite.config.js ./
COPY frontend/tailwind.config.js ./
COPY frontend/postcss.config.js ./
RUN npm run build

# ==========================================
# Stage 2: AGRM Core Runtime Container
# ==========================================
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1
ENV AGRM_CONFIG_DIR=/config
ENV AGRM_STAGING_DIR=/staging
ENV AGRM_MEDIA_DIR=/media
ENV AGRM_DB_PATH=/config/agrm.db

# Install system utilities, media tools, and compilation dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    ffmpeg \
    handbrake-cli \
    tesseract-ocr \
    lsdvd \
    dvdbackup \
    regionset \
    openssh-client \
    eject \
    udev \
    sg3-utils \
    curl \
    wget \
    ca-certificates \
    build-essential \
    pkg-config \
    libc6-dev \
    libssl-dev \
    libexpat1-dev \
    libgl1 \
    zlib1g-dev \
    libdvd-pkg \
    && dpkg-reconfigure -f noninteractive libdvd-pkg \
    && rm -rf /var/lib/apt/lists/*

# Install MakeMKV v1.18.4
ENV MAKEMKV_VERSION=1.18.4
WORKDIR /tmp/makemkv
RUN apt-get update && apt-get install -y --no-install-recommends libavcodec-dev libavutil-dev libavformat-dev && rm -rf /var/lib/apt/lists/* && \
    (curl -fsSL -o "makemkv-oss-${MAKEMKV_VERSION}.tar.gz" "https://www.makemkv.com/download/makemkv-oss-${MAKEMKV_VERSION}.tar.gz" || \
     curl -fsSL -o "makemkv-oss-${MAKEMKV_VERSION}.tar.gz" "https://www.makemkv.com/download/old/makemkv-oss-${MAKEMKV_VERSION}.tar.gz") && \
    (curl -fsSL -o "makemkv-bin-${MAKEMKV_VERSION}.tar.gz" "https://www.makemkv.com/download/makemkv-bin-${MAKEMKV_VERSION}.tar.gz" || \
     curl -fsSL -o "makemkv-bin-${MAKEMKV_VERSION}.tar.gz" "https://www.makemkv.com/download/old/makemkv-bin-${MAKEMKV_VERSION}.tar.gz") && \
    tar -xzf "makemkv-oss-${MAKEMKV_VERSION}.tar.gz" && \
    tar -xzf "makemkv-bin-${MAKEMKV_VERSION}.tar.gz" && \
    cd "makemkv-oss-${MAKEMKV_VERSION}" && \
    ./configure --disable-gui && make -j$(nproc) && make install && \
    cd "../makemkv-bin-${MAKEMKV_VERSION}" && \
    mkdir -p tmp && touch tmp/eula_accepted && \
    make -j$(nproc) && make install && \
    rm -rf /tmp/makemkv

WORKDIR /app

# Setup Python environment
COPY backend/requirements.txt /app/backend/requirements.txt
RUN python3 -m venv /app/venv && \
    /app/venv/bin/pip install --no-cache-dir --upgrade pip && \
    /app/venv/bin/pip install --no-cache-dir -r /app/backend/requirements.txt

ENV PATH="/app/venv/bin:$PATH"

# Copy Application Backend, Monitoring Script, and Prebuilt Frontend
COPY backend/ /app/backend/
COPY scripts/system_monitor.py /app/scripts/system_monitor.py
COPY --from=frontend-builder /build/dist /app/frontend/dist
COPY docker/entrypoint.sh /app/docker/entrypoint.sh
RUN chmod +x /app/docker/entrypoint.sh

# Mount volumes for persistent config, scratch staging, and final media output
VOLUME ["/config", "/staging", "/media"]

EXPOSE 8088

ENTRYPOINT ["/app/docker/entrypoint.sh"]
