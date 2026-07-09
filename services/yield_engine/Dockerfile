FROM python:3.11-slim

WORKDIR /app

COPY services/yield_engine/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy shared DB module (same pattern as all other services)
COPY services/common ./common

# Copy the yield engine package
COPY services/yield_engine/__init__.py        ./yield_engine/__init__.py
COPY services/yield_engine/yield_engine.py   ./yield_engine/yield_engine.py
COPY services/yield_engine/daily_stress_runner.py ./daily_stress_runner.py

CMD ["python", "-u", "daily_stress_runner.py"]
