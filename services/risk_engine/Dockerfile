FROM python:3.11-slim

WORKDIR /app

COPY services/risk_engine/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY services/common ./common
COPY services/risk_engine/crop_profiles.py .
COPY services/risk_engine/demo_feedback.py .
COPY services/risk_engine/risk_engine.py .

CMD ["python", "-u", "risk_engine.py"]
