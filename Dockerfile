FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY server server
COPY web web
ENV STUDIO_WEB=1 STUDIO_DATA=/data/db STUDIO_LIBRARY=/data/library STUDIO_RUNS=/data/runs PORT=8000
VOLUME /data
EXPOSE 8000
WORKDIR /app/server
CMD ["python", "app.py"]
