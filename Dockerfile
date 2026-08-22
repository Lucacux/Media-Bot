# Media-Bot — Discord bot que descarga media con yt-dlp a la librería de Plex
FROM python:3.12-slim

# ffmpeg: requerido por yt-dlp (FFmpegExtractAudio) para extraer/convertir audio
# unzip/curl: solo para bajar deno unas lineas mas abajo
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl unzip ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Runtime JS para los desafios del player de YouTube.
# OJO: NO sirve el 'nodejs' de Debian. yt-dlp exige node >= 22 (ver
# utils/_jsruntime.py, NodeJsRuntime.MIN_SUPPORTED_VERSION) y slim trae v20, que
# descarta en silencio dejando "JS runtimes: none". deno es el runtime que
# yt-dlp usa por defecto y viene como binario unico.
RUN curl -fsSL -o /tmp/deno.zip \
      https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip \
 && unzip -q /tmp/deno.zip -d /usr/local/bin \
 && rm /tmp/deno.zip \
 && chmod +x /usr/local/bin/deno \
 && deno --version | head -1

# Usuario no-root con uid/gid 1000 (= 'luca' en el host) para que los archivos
# descargados a /mnt/virtual_storage/Plex queden con el owner correcto.
RUN groupadd -g 1000 app && useradd -m -u 1000 -g 1000 app

WORKDIR /app

# Dependencias primero (mejor cache de capas Docker)
COPY --chown=app:app requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# yt-dlp aparte y al final: YouTube rompe a las versiones viejas cada pocas
# semanas, y asi el rebuild no arrastra el resto de las capas.
#
# Va con --pre (nightly) a proposito: el 2026-08-18 la estable 2026.07.04 daba
# 403 en todas las descargas de YouTube y el nightly del mismo dia las bajaba a
# calidad completa, medido desde la IP del pentium. Cambiar YTDLP_REFRESH (o
# rebuildear sin cache) fuerza traer la ultima.
#
# El 2026-08-22 salio la estable 2026.8.19 y baja bien (251/opus 134k) probada
# desde la Kali, pero todavia NO desde el pentium, que es donde fallaba. Cuando
# se verifique ahi, pinnearla es un solo flag y deja los builds reproducibles:
#
#   docker build --build-arg YTDLP_PIP='yt-dlp[default]==2026.8.19' .
#
# y al reves, si una estable vuelve a romperse, --build-arg YTDLP_PIP='--pre yt-dlp[default]'.
ARG YTDLP_REFRESH=2026-08-22
ARG YTDLP_PIP="--pre yt-dlp[default]"
RUN pip install --no-cache-dir -U ${YTDLP_PIP} \
 && python -c "import yt_dlp; print('yt-dlp', yt_dlp.version.__version__)"

# Código
COPY --chown=app:app . .

USER app

# -u = stdout sin buffer → los logs se ven en tiempo real en Dokploy
CMD ["python", "-u", "bot.py"]
