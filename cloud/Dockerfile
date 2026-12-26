FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg tzdata \
    tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/assistant
COPY pyproject.toml ./
COPY desktop_pet ./desktop_pet
# The SSH staging account extracts with umask 077. Only the public source tree
# needs to be readable by the non-root runtime. No private volumes at build time.
RUN chmod -R a+rX ./desktop_pet
RUN python -m pip install --no-cache-dir . \
    && python -B -c "import desktop_pet.cloud_node, desktop_pet.panel, desktop_pet.core"
ENTRYPOINT ["python", "-B", "-m", "desktop_pet.cloud_node"]
