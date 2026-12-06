# BG Torrent търсачка. Образът съдържа само кода; индексът, дъмповете и дисковете се монтират (compose.yaml).
FROM docker.io/library/python:3.12-slim

# bsdtar (libarchive) разархивира RAR субтитрите от subsunacs и sab.bz
RUN apt-get update \
 && apt-get install -y --no-install-recommends libarchive-tools \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY static ./static
COPY docker/entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh

ENV PYTHONUNBUFFERED=1 \
    BGT_DATA_DIR=/data \
    BGT_FILES_DIR=/files \
    BGT_KODI_DB=/kodi/MyVideos131.db \
    BGT_DRIVE_M=/media/M/ \
    BGT_DRIVE_N=/media/N/

EXPOSE 8765
ENTRYPOINT ["/entrypoint.sh"]
