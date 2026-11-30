FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY song_service.py anison_service.py library_service.py web_app.py ./
COPY web ./web
# Le cartelle appartengono all'utente del container: i volumi con nome vuoti ne copiano il proprietario.
ARG PUID=1000
ARG PGID=1000
RUN mkdir /downloads /config && chown "$PUID:$PGID" /downloads /config

ENV DOWNLOAD_DIR=/downloads CONFIG_DIR=/config PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "web_app.py"]
