FROM python:3.11-slim

ARG TARGETARCH

WORKDIR /app

# Same amd64/arm64 split as services/forecaster/Dockerfile: avoids ~2GB of
# unused CUDA packages on x86_64 while still building on the Pi-class
# "stellar" host (see that file's comment for the full reasoning).
COPY validation/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir pandas==2.2.2 numpy==1.26.4 scikit-learn==1.5.0 && \
    if [ "$TARGETARCH" = "amd64" ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.2.2 ; \
    else \
        pip install --no-cache-dir torch==2.2.2 ; \
    fi

# Reuses the exact same code the live services run (no reimplementation of
# scoring logic) — see validation/validate.py imports.
COPY services/common ./services/common
COPY services/risk_engine ./services/risk_engine
COPY validation/validate.py ./validation/validate.py

CMD ["python", "-u", "validation/validate.py"]
