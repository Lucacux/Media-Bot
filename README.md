# 🎬 Media-Bot

![Media-Bot Banner](./assets/banner.png)

A Discord bot for downloading and managing media content, integrated with a Plex library and automatic metadata handling via Jellyfin.

## ✨ Key Features

- **Download via Discord command:** uses `yt-dlp` + `ffmpeg` to fetch and process content, ready for consumption.
- **Plex-compatible structure:** organizes downloaded files following the folder convention Plex needs to auto-detect the library.
- **Real-time progress:** live progress bar inside the Discord embed while the download runs.
- **Metadata & cover art:** metadata improvements via Jellyfin and cover art fixes so thumbnails render correctly on the media server.
- **Resilient systemd service:** runs as a service with `RequiresMountsFor`, avoiding startup if the storage mount point isn't available yet (useful for external disks or mergerfs pools).

## 🧰 Stack

- Python
- discord.py
- yt-dlp
- ffmpeg

## 🚀 Installation

```bash
git clone https://github.com/Lucacux/Media-Bot.git
cd Media-Bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in your real values
python bot.py
```

## ⚙️ Environment Variables

See `.env.example` — bot token, Discord channel, destination path for downloads (Plex-compatible structure), and Jellyfin config if applicable.

## 🔑 YouTube y el 403 de googlevideo

En agosto de 2026 todas las descargas de YouTube empezaron a fallar con:

```
ERROR: unable to download video data: HTTP Error 403: Forbidden
```

Si el bot alcanza a mostrar los botones, la extraccion anduvo y el problema
esta en la fase de descarga, no en la de metadata.

**Causa:** la version de yt-dlp. La estable `2026.07.04` solo conseguia URLs
del cliente `android_vr` y googlevideo las rechazaba. **El nightly del mismo
dia bajaba los mismos videos a calidad completa** (opus 251, ~130 kbps).

**Version en uso:** el `Dockerfile` pinnea `yt-dlp[default]==2026.8.19`, la
primera estable posterior al problema. Se verifico **desde la IP del pentium**
(probarla desde otra maquina no dice nada: el 403 dependia del origen) y con
descarga real, no `--print` — `--print` implica `--simulate` y solo ejercita la
extraccion, que era justamente la parte que nunca fallaba. Resultado: 5 de 5
videos, formato 251/opus, 106-134 kbps.

Si una version futura vuelve a romperse, el diagnostico es el mismo y no hay
que editar el `Dockerfile`: se cambia por build-arg.

```
# volver al nightly
docker build --build-arg YTDLP_PIP='--pre yt-dlp[default]' .
# probar otra estable
docker build --build-arg YTDLP_PIP='yt-dlp[default]==X.Y.Z' .
```

### Links con playlist pegada

Copiar la URL mientras se mira un video en YouTube trae
`&list=...&index=N` adosado. Sin `noplaylist`, yt-dlp **se lleva la playlist
entera por delante** — lo dice el mismo: *"Downloading playlist PL... - add
--no-playlist to download just the video"* — y si una sola entrada de esa lista
esta dada de baja, aborta todo.

Eso paso el 2026-08-22: un link fallo reportando un takedown por copyright de
`57_Jlub_qTk`, un video que el usuario nunca pidio y que solo compartia
playlist con el suyo. El mensaje mandaba a revisar el link, que era lo unico
que estaba bien.

`_extract_with_retries()` inyecta `noplaylist: True` como **default** (antes de
`**opts`, asi un caller puede pedir lo contrario si algun dia hace falta).

### Runtime JS: deno, no node

Dos trampas encadenadas:

1. yt-dlp exige **node >= 22** y `python:3.12-slim` trae v20, que descarta en
   silencio dejando `JS runtimes: none` en el log verbose.
2. Usado **como libreria**, yt-dlp **no autodetecta nada**: hace
   `params.get('js_runtimes', {'deno': {}})` y se queda con deno a secas, igual
   que el CLI (*"Only 'deno' is enabled by default"*). Tener node instalado no
   alcanza — hay que nombrarlo.

Por eso la imagen instala **deno** y el codigo pide deno por defecto. Para
correr el bot fuera del contenedor, en un host con node 22+:

```bash
JS_RUNTIMES=node python bot.py
```

Acepta lista y ruta explicita: `JS_RUNTIMES=deno,node`,
`JS_RUNTIMES=deno:/usr/local/bin/deno`.

### Callejones sin salida (probados, no repetir)

Medido el 2026-08-18 desde la IP real del pentium, con la estable:

| Intento | Resultado |
|---|---|
| Sidecar bgutil de PO Token | Emite el token, pero YouTube fuerza SABR y los formatos web quedan sin URL. Sin efecto. |
| Barrido de los 12 `player_client` | Solo `android` bajaba, y solo el formato 18 (AAC ~96k). El resto: "format is not available". |
| Impersonation TLS (`curl_cffi`) | Sin efecto sobre el 403. |
| Otras versiones estables (`2026.6.9`) | Mismo 403. |
| Otros videos | Mismo 403 en los 3 probados. |

El sidecar quedo versionado en `docker-compose.pot-provider.yml`, apagado, por
si YouTube vuelve a exigir el token.

### Piso de calidad

El postproceso reencodea a mp3 320 venga lo que venga. Una fuente de 96k
entraria a la libreria con etiqueta de 320 sin serlo, y despues no hay forma
barata de encontrarla. Por eso `MIN_MUSIC_ABR` (default 100 kbps) descarta la
descarga y avisa en Discord en vez de guardarla. `MIN_MUSIC_ABR=0` lo apaga.

El escalon `cliente android` baja el itag 18, para el que yt-dlp **no reporta
`abr`**. Por eso "sin bitrate y ademas degradado" tambien reprueba: adivinar
ahi es adivinar ~96k de AAC.

Cuanto se pierde, medido sobre el mismo tema bajado dos veces y pasado por el
mismo mp3 320 (FFT promediada, dB relativos al pico):

| Banda | 251 / opus 134k | 18 / AAC ~96k |
|---|---|---|
| 15 kHz | -62.2 dB | -62.7 dB |
| 16 kHz | -70.0 dB | **-91.3 dB** |
| 17 kHz | -74.4 dB | -134.2 dB (piso) |
| 20 kHz | -79.6 dB | -131.4 dB (piso) |
| **Pared del codec** | **20.2 kHz** | **16.5 kHz** |

O sea: el escalon degradado se come la ultima octava entera. Suena a 96k con
etiqueta de 320.

Para video el ultimo escalon si se acepta, marcado con un aviso de calidad
degradada: ahi 360p es visible y el archivo no se disfraza.


## 📄 License

Personal infrastructure project — free to use as reference.
