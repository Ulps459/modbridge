# modbridge – Home-Assistant-App (amd64, aarch64)
# Der Supervisor baut aus diesem Ordner. Den Inhalt von app/ erzeugt
# `python tools/build_app.py` im modbridge-Repository.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MODBRIDGE_PROFILE_DIR=/app/profiles

WORKDIR /app

COPY app/pyproject.toml app/README.md ./
COPY app/src ./src
RUN pip install .

COPY app/profiles ./profiles
COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL io.hass.type="app"

CMD ["/run.sh"]
