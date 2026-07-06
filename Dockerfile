# Media-Bot — Discord bot que descarga media con yt-dlp a la librería de Plex
FROM python:3.12-slim

# ffmpeg: requerido por yt-dlp (FFmpegExtractAudio) para extraer/convertir audio
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

# Usuario no-root con uid/gid 1000 (= 'luca' en el host) para que los archivos
# descargados a /mnt/virtual_storage/Plex queden con el owner correcto.
RUN groupadd -g 1000 app && useradd -m -u 1000 -g 1000 app

WORKDIR /app

# Dependencias primero (mejor cache de capas Docker)
COPY --chown=app:app requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Código
COPY --chown=app:app . .

USER app

# -u = stdout sin buffer → los logs se ven en tiempo real en Dokploy
CMD ["python", "-u", "bot.py"]
