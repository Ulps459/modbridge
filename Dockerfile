# modbridge – ein Image für Gateway und Simulator (amd64; aarch64 optional)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MODBRIDGE_CONFIG_DIR=/config \
    MODBRIDGE_PROFILE_DIR=/app/profiles

WORKDIR /app

# Install dependencies + package first (better layer caching)
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Bundled device library and example configuration
COPY profiles ./profiles
COPY config/devices.example.yaml ./config/devices.example.yaml

RUN useradd --system --uid 1000 --no-create-home modbridge \
    && mkdir -p /config \
    && chown modbridge /config
USER modbridge

VOLUME ["/config"]

# Web-UI (nur mit WEB_PASSWORD von außerhalb des Containers erreichbar)
EXPOSE 8080

CMD ["modbridge"]
