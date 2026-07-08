FROM python:3.11-slim

WORKDIR /app

COPY services/dashboard/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY services/common ./common
COPY services/dashboard/recorder_dashboard.py .
COPY services/dashboard/prediction_dashboard.py .

EXPOSE 8501
# Actual command (which script to run) is set per-service in docker-compose.yml
CMD ["streamlit", "run", "recorder_dashboard.py", "--server.port=8501", "--server.address=0.0.0.0"]
