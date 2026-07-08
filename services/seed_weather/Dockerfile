FROM python:3.11-slim

WORKDIR /app

COPY services/seed_weather/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY services/common ./common
COPY services/seed_weather/seed_weather.py .

CMD ["python", "-u", "seed_weather.py"]
