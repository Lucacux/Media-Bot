# Media-Bot — Discord bot que descarga media con yt-dlp a la librería de Plex
FROM python:3.12-slim

# ffmpeg: requerido por yt-dlp (FFmpegExtractAudio) para extraer/convertir audio
# nodejs: runtime JS que yt-dlp necesita para resolver los desafios del player
#         de YouTube. Sin el avisa "No supported JavaScript runtime could be
#         found" y se queda sin la mitad de los formatos.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg nodejs \
 && rm -rf /var/lib/apt/lists/*

# Usuario no-root con uid/gid 1000 (= 'luca' en el host) para que los archivos
# descargados a /mnt/virtual_storage/Plex queden con el owner correcto.
RUN groupadd -g 1000 app && useradd -m -u 1000 -g 1000 app

WORKDIR /app

# Dependencias primero (mejor cache de capas Docker)
COPY --chown=app:app requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# yt-dlp aparte y al final: YouTube rompe a las versiones viejas cada pocas
# semanas, asi que esta capa NO debe quedar cacheada. Cambiar YTDLP_REFRESH
# (o rebuildear sin cache) fuerza traer la ultima version publicada.
ARG YTDLP_REFRESH=2026-08-18
RUN pip install --no-cache-dir --upgrade yt-dlp \
 && python -c "import yt_dlp; print('yt-dlp', yt_dlp.version.__version__)"

# Código
COPY --chown=app:app . .

USER app

# -u = stdout sin buffer → los logs se ven en tiempo real en Dokploy
CMD ["python", "-u", "bot.py"]
