FROM python:3.11-slim

ARG TARGETARCH

WORKDIR /app

# torch's CPU-only wheel index (download.pytorch.org/whl/cpu) only publishes
# x86_64 wheels; this image must also build on "stellar" (Raspberry-Pi-class,
# aarch64). So: on amd64, use the CPU-only index (avoids ~2GB of unused CUDA
# packages that default PyPI would otherwise bundle); on arm64, fall back to
# default PyPI, whose linux/aarch64 torch wheel is CPU-only anyway (no CUDA
# build exists for aarch64 in the standard channel).
COPY services/forecaster/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir pandas==2.2.2 numpy==1.26.4 && \
    if [ "$TARGETARCH" = "amd64" ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.2.2 ; \
    else \
        pip install --no-cache-dir torch==2.2.2 ; \
    fi

COPY services/common ./common
COPY services/forecaster/forecaster.py .

CMD ["python", "-u", "forecaster.py"]
