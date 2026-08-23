import os
import re
import io
import glob
import urllib.request

import yt_dlp

from PIL import Image
from mutagen.mp3 import MP3
from mutagen.id3 import (
    ID3, ID3NoHeaderError,
    APIC, TIT2, TPE1, TPE2, TALB, TRCK, TDRC, TCON,
)

# ── Config carátula ──────────────────────────────────────────────────────────
COVER_SIZE    = 1000          # lado máximo de la carátula embebida (px)
COVER_QUALITY = 90            # calidad JPEG
IMG_EXTS      = ('.webp', '.jpg', '.jpeg', '.png')


def sanitize(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', name)
    return name.strip().strip('.')


_CHROME_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/123.0.0.0 Safari/537.36'
)

_YOUTUBE_DOMAINS = ('youtube.com', 'youtu.be', 'youtube-nocookie.com')


def _is_youtube(url: str) -> bool:
    return any(d in url for d in _YOUTUBE_DOMAINS)


def _impersonate_target():
    """
    Devuelve un ImpersonateTarget('chrome') si curl_cffi está disponible,
    si no, None. Imitar el fingerprint TLS de Chrome evita los bloqueos
    anti-bot (HTTP 410 Gone) de sitios como PornHub. Requiere curl_cffi:
        pip install curl_cffi
    """
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget
        return ImpersonateTarget('chrome')
    except Exception:
        return None


# ── Reintentos ante los bloqueos de YouTube ──────────────────────────────────
# El 403 nunca vino de la extraccion (esa andaba: por eso el bot llegaba a
# mostrar los botones) sino del GET al stream. Medido el 2026-08-18 contra la
# IP real del pentium, la causa era la version de yt-dlp: la estable 2026.07.04
# solo conseguia URLs del cliente android_vr y googlevideo las rechazaba con
# 403. Con el nightly bajan los 251/opus ~130k de siempre.
#
# Descartado con pruebas en ese mismo host, no volver a intentarlo a ciegas:
#   - Sidecar bgutil de PO Token: emite el token, pero YouTube fuerza SABR y
#     los formatos web quedan sin URL igual. Cero diferencia sobre el 403.
#   - Barrido de los 12 player_client: solo 'android' bajaba, y solo el formato
#     18 (AAC ~96k). Todos los web/tv/mweb daban "format is not available".
#   - Impersonation TLS via curl_cffi: sin efecto sobre el 403.
#
# Los escalones van de mejor a peor calidad. El ultimo degrada a ~96k: sirve
# para que un video no se pierda, pero para musica queda por debajo de
# MIN_MUSIC_ABR y se rechaza (ver download_music).

# Runtime JS para los desafios del player de YouTube. Sin uno, yt-dlp pierde la
# mitad de los formatos.
#
# OJO con el default: usado como libreria, yt-dlp NO autodetecta nada. Hace
# `params.get('js_runtimes', {'deno': {}})` (YoutubeDL.py) y se queda con deno a
# secas, exactamente igual que el CLI ("Only 'deno' is enabled by default").
# Tener node instalado no alcanza: hay que nombrarlo. Y ademas tiene que ser
# node >= 22 (utils/_jsruntime.py, NodeJsRuntime.MIN_SUPPORTED_VERSION); Debian
# slim trae v20 y yt-dlp lo descarta en silencio dejando "JS runtimes: none".
#
# La imagen instala deno a proposito, asi que el default de aca es deno. La env
# existe para poder correr el bot fuera del contenedor (por ejemplo en un host
# con node 22+ y sin deno) sin tocar codigo:
#     JS_RUNTIMES=node
#     JS_RUNTIMES=deno,node
#     JS_RUNTIMES=deno:/usr/local/bin/deno
def _parse_js_runtimes(spec: str) -> dict:
    runtimes = {}
    for item in spec.split(','):
        item = item.strip()
        if not item:
            continue
        name, _, path = item.partition(':')
        runtimes[name.strip().lower()] = {'path': path.strip()} if path.strip() else {}
    return runtimes


_JS_RUNTIMES = _parse_js_runtimes(os.getenv('JS_RUNTIMES', 'deno'))

# Proveedor de PO Token (sidecar bgutil). Viene vacio porque hoy no aporta
# nada; queda cableado para poder encenderlo por env, sin tocar codigo, si
# YouTube vuelve a cambiar. Ver docker-compose.pot-provider.yml.
POT_PROVIDER_URL = os.getenv('POT_PROVIDER_URL', '').strip()

# Piso de calidad para la libreria de musica, en kbps.
MIN_MUSIC_ABR = float(os.getenv('MIN_MUSIC_ABR', '100'))


def _pot_args() -> dict:
    if not POT_PROVIDER_URL:
        return {}
    return {'youtubepot-bgutilhttp': {'base_url': [POT_PROVIDER_URL]}}


_RETRY_LADDER = (
    ({},                                 'directo',             False),
    ({'cachedir': False},                'sin cache de player', False),
    ({'cachedir': False,
      'extractor_args': {'youtube': {
          'fetch_pot': ['always'],
      }}},                               'con PO token',        False),
    ({'cachedir': False,
      'extractor_args': {'youtube': {
          'player_client': ['android'],
      }}},                               'cliente android',     True),
)

_BLOCKED_RE = re.compile(
    r'HTTP Error 40[13]|Forbidden|Sign in to confirm|not a bot'
    r'|Requested format is not available|DRM protected',
    re.I,
)


def _audio_stats(info: dict) -> tuple[str, str, float | None]:
    """(format_id, acodec, abr en kbps) del stream de audio que se bajo."""
    fuente = None
    for clave in ('requested_downloads', 'requested_formats'):
        for entrada in info.get(clave) or ():
            if entrada.get('acodec') and entrada['acodec'] != 'none':
                fuente = entrada
                break
        if fuente:
            break
    fuente = fuente or info
    abr = fuente.get('abr') or info.get('abr')
    return (str(fuente.get('format_id') or '?'),
            str(fuente.get('acodec') or '?'),
            float(abr) if abr else None)


def _extract_with_retries(url: str, opts: dict, *, download: bool = True,
                          progress: 'ProgressState | None' = None) -> dict:
    """
    Corre extract_info bajando por la escalera mientras el error huela a bloqueo
    de YouTube. Cualquier otro error (video privado, disco lleno) se propaga en
    el primer intento: reintentar ahi solo tarda mas y confunde el diagnostico.
    """
    ladder   = _RETRY_LADDER if _is_youtube(url) else _RETRY_LADDER[:1]
    last_exc = None

    for extra, label, degraded in ladder:
        try:
            # noplaylist va como DEFAULT (antes de **opts, para que un caller
            # pueda pedir lo contrario). Una URL de YouTube copiada mientras
            # se mira un video trae `&list=...&index=N` pegado, y sin esto
            # yt-dlp se lleva la playlist entera por delante: el 2026-08-22 un
            # link sano murio con "Video unavailable ... copyright removal"
            # de OTRO video, el 57_Jlub_qTk, que era una entrada muerta de la
            # lista. Con noplaylist se baja solo el video apuntado por `v=`.
            attempt = {'noplaylist': True, **opts,
                       'js_runtimes': _JS_RUNTIMES, **extra}
            attempt['extractor_args'] = {
                **_pot_args(), **attempt.get('extractor_args', {}),
            }
            with yt_dlp.YoutubeDL(attempt) as ydl:
                result = ydl.extract_info(url, download=download)
        except Exception as exc:
            if not _BLOCKED_RE.search(str(exc)):
                raise
            last_exc = exc
            print(f"[yt-dlp] '{label}' bloqueado, sigo: {exc}", flush=True)
            continue

        if download:
            fmt, acodec, abr = _audio_stats(result)
            kbps = f"{abr:.0f} kbps" if abr else "bitrate desconocido"
            print(f"[yt-dlp] '{label}' -> formato {fmt} ({acodec}, {kbps})",
                  flush=True)
        if last_exc:
            print(f"[yt-dlp] recuperado con '{label}': {url}", flush=True)
        if degraded and progress is not None:
            progress.degraded = label
        return result

    raise last_exc


def _discard(mp3_path: str) -> None:
    """Borra un mp3 rechazado y las miniaturas que quedaron a su lado."""
    stem = os.path.splitext(mp3_path)[0]
    for path in (mp3_path, *(stem + ext for ext in IMG_EXTS)):
        try:
            os.remove(path)
        except OSError:
            pass


def get_info(url: str) -> dict:
    """
    Extrae metadata de la URL. Para sitios externos usa User-Agent de Chrome
    para evitar bloqueos en la fase de info (independientemente de la descarga).
    Si el sitio no devuelve metadata suficiente, devuelve un dict mínimo para
    que bot.py pueda mostrar los botones igualmente.
    """
    opts = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
        'no_check_certificate': True,
    }

    if not _is_youtube(url):
        opts['http_headers'] = {
            'User-Agent': _CHROME_UA,
            'Referer': url,
        }
        target = _impersonate_target()
        if target:
            opts['impersonate'] = target   # imita Chrome → evita 410 Gone

    try:
        return _extract_with_retries(url, opts, download=False)
    except Exception:
        if _is_youtube(url):
            raise   # para YouTube propagamos el error igual que antes
        # Para sitios externos: devolvemos un dict mínimo para que el bot
        # pueda mostrar los botones. La descarga real puede funcionar igual
        # aunque el get_info haya fallado (algunos sitios bloquean HEAD/info
        # pero no el download).
        return {
            'title':    'Video externo',
            'uploader': url.split('/')[2] if '/' in url else url,  # dominio
            'duration': 0,
            'thumbnail': '',
        }


class ProgressState:
    def __init__(self):
        self.status         = "iniciando"
        self.percent        = 0.0
        self.speed          = ""
        self.eta            = ""
        self.downloaded_mb  = 0.0
        self.total_mb       = 0.0
        self.postprocessing = False
        self.done           = False
        self.error          = None
        self.degraded       = None   # etiqueta del escalon degradado que salvo la descarga

    def hook(self, d: dict):
        if d['status'] == 'downloading':
            self.postprocessing = False
            downloaded = d.get('downloaded_bytes', 0) or 0
            total      = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            speed      = d.get('speed') or 0
            eta        = d.get('eta')

            self.downloaded_mb = downloaded / 1_048_576
            self.total_mb      = total      / 1_048_576
            self.percent       = (downloaded / total * 100) if total else 0
            self.speed         = f"{speed / 1_048_576:.1f} MB/s" if speed else "—"
            self.eta           = f"{int(eta)}s" if eta is not None else "—"
            self.status        = "descargando"

        elif d['status'] == 'finished':
            self.postprocessing = True
            self.percent        = 100.0
            self.status         = "procesando"
            self.eta            = "—"

        elif d['status'] == 'error':
            self.status = "error"
            self.done   = True


# ── Helpers de carátula ──────────────────────────────────────────────────────
def _square_jpeg_bytes(raw: bytes, size: int = COVER_SIZE) -> bytes:
    """Recorta al centro a cuadrado, redimensiona y devuelve JPEG en bytes."""
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    w, h = im.size
    s = min(w, h)
    left, top = (w - s) // 2, (h - s) // 2
    im = im.crop((left, top, left + s, top + s))
    if im.width > size:
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=COVER_QUALITY)
    return buf.getvalue()


def _best_square_thumb_url(info: dict) -> str | None:
    """
    Elige la mejor miniatura cuadrada disponible (típico en canales '- Topic',
    donde YouTube ofrece la carátula real cuadrada). Si no hay info de
    dimensiones, devuelve None y se usa el thumbnail local descargado.
    """
    thumbs = [t for t in (info.get('thumbnails') or [])
              if t.get('url') and t.get('width') and t.get('height')]
    if not thumbs:
        return None
    # menor desvío de la relación 1:1, y a igualdad la de mayor resolución
    thumbs.sort(key=lambda t: (abs(t['width'] / t['height'] - 1.0), -t['width']))
    best = thumbs[0]
    # solo lo aceptamos como "cuadrado" si está razonablemente cerca de 1:1
    if abs(best['width'] / best['height'] - 1.0) <= 0.05:
        return best['url']
    return None


def _local_thumb_path(mp3_path: str) -> str | None:
    """Busca el thumbnail que yt-dlp dejó junto al mp3 (mismo nombre base)."""
    stem = os.path.splitext(mp3_path)[0]
    for ext in IMG_EXTS:
        p = stem + ext
        if os.path.isfile(p):
            return p
    matches = [p for p in glob.glob(stem + '.*')
               if p.lower().endswith(IMG_EXTS)]
    return matches[0] if matches else None


def _load_cover_bytes(mp3_path: str, info: dict) -> bytes | None:
    """
    Obtiene la carátula priorizando una miniatura cuadrada de origen; si no,
    usa el thumbnail local que descargó yt-dlp. Devuelve el JPEG cuadrado.
    """
    # 1) miniatura cuadrada de origen (mejor para canales Topic)
    url = _best_square_thumb_url(info)
    if url:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=15) as r:
                return _square_jpeg_bytes(r.read())
        except Exception:
            pass  # caemos al thumbnail local

    # 2) thumbnail local descargado por yt-dlp (writethumbnail)
    local = _local_thumb_path(mp3_path)
    if local:
        try:
            with open(local, 'rb') as f:
                return _square_jpeg_bytes(f.read())
        except Exception:
            return None
    return None


def _year_from_info(info: dict) -> str | None:
    if info.get('release_year'):
        return str(info['release_year'])
    upload = info.get('upload_date') or info.get('release_date')  # YYYYMMDD
    if upload and len(str(upload)) >= 4:
        return str(upload)[:4]
    return None


def _embed_cover_and_tags(mp3_path: str, info: dict, *, artist: str,
                          album: str, title: str, track: int) -> None:
    """Escribe tags completos + carátula cuadrada embebida en ID3v2.3."""
    cover = _load_cover_bytes(mp3_path, info)

    try:
        tags = ID3(mp3_path)
    except ID3NoHeaderError:
        tags = ID3()

    tags.setall("TIT2", [TIT2(encoding=3, text=title)])
    tags.setall("TPE1", [TPE1(encoding=3, text=artist)])
    tags.setall("TPE2", [TPE2(encoding=3, text=artist)])   # albumartist → Jellyfin agrupa por esto
    tags.setall("TALB", [TALB(encoding=3, text=album)])
    if track and track > 0:
        tags.setall("TRCK", [TRCK(encoding=3, text=str(track))])

    year = _year_from_info(info)
    if year:
        tags.setall("TDRC", [TDRC(encoding=3, text=year)])

    genre = info.get('genre')
    if genre:
        tags.setall("TCON", [TCON(encoding=3, text=str(genre))])

    if cover:
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3,
                      desc="Cover", data=cover))

    tags.save(mp3_path, v2_version=3)   # ID3v2.3 = máxima compatibilidad

    # cover.jpg a nivel carpeta (Jellyfin/Plex lo usan como portada de álbum)
    if cover:
        folder_cover = os.path.join(os.path.dirname(mp3_path), "cover.jpg")
        if not os.path.exists(folder_cover):
            try:
                with open(folder_cover, "wb") as f:
                    f.write(cover)
            except Exception:
                pass

    # limpiar el thumbnail suelto que dejó yt-dlp
    leftover = _local_thumb_path(mp3_path)
    if leftover:
        try:
            os.remove(leftover)
        except OSError:
            pass


# ── MUSIC ─────────────────────────────────────────────────────────────────────
def download_music(url: str, info: dict, base_path: str, progress: ProgressState) -> str:
    raw_artist = info.get('artist') or info.get('uploader', 'Unknown Artist')
    raw_artist = re.sub(r'\s*-\s*Topic$', '', raw_artist).strip() or 'Unknown Artist'
    raw_album  = info.get('album') or f"{raw_artist} Singles"
    raw_title  = info.get('track') or info.get('title', 'Unknown')
    raw_track  = info.get('track_number') or 0

    artist  = sanitize(raw_artist)
    album   = sanitize(raw_album)
    out_dir = os.path.join(base_path, artist, album)
    os.makedirs(out_dir, exist_ok=True)

    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': os.path.join(out_dir, '%(title)s.%(ext)s'),
        'writethumbnail': True,                 # ← descarga la miniatura
        'postprocessors': [
            {
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '320',
            },
            # OJO: ya NO usamos FFmpegMetadata ni EmbedThumbnail de yt-dlp;
            # hacemos el tagging + carátula a mano con mutagen para control total.
        ],
        'progress_hooks': [progress.hook],
        'quiet': True,
        'no_warnings': True,
    }

    result = _extract_with_retries(url, ydl_opts, download=True, progress=progress)

    # ruta final del mp3 (tras la extracción de audio)
    mp3_path = result['requested_downloads'][0]['filepath']
    if not mp3_path.lower().endswith('.mp3'):
        mp3_path = os.path.splitext(mp3_path)[0] + '.mp3'

    # Piso de calidad. El postproceso reencodea a mp3 320 venga lo que venga,
    # asi que una fuente de 96k entraria a la libreria con una etiqueta de 320
    # que no se corresponde con nada: el archivo miente y despues no hay forma
    # barata de encontrarlo. Preferimos fallar y avisar.
    #
    # El escalon degradado baja el itag 18, para el que yt-dlp no reporta 'abr'
    # (verificado el 2026-08-22 bajando esa rama a mano). Por eso "sin bitrate y
    # ademas degradado" cuenta como reprobado: si tuvieramos que adivinar, ese
    # formato son ~96k de AAC.
    #
    # MIN_MUSIC_ABR=0 apaga el piso entero, incluida esa heuristica.
    fmt, acodec, abr = _audio_stats(result)
    if MIN_MUSIC_ABR > 0 and (
            (abr is not None and abr < MIN_MUSIC_ABR)
            or (abr is None and progress.degraded)):
        _discard(mp3_path)
        detalle = f"{abr:.0f} kbps" if abr else "bitrate desconocido"
        raise RuntimeError(
            f"Fuente de baja calidad ({acodec}, formato {fmt}, {detalle}); "
            f"el minimo para la libreria es {MIN_MUSIC_ABR:.0f} kbps. "
            "No lo guardo para no ensuciar la coleccion."
        )

    # tags + carátula cuadrada embebida
    _embed_cover_and_tags(
        mp3_path, info,
        artist=raw_artist, album=raw_album,
        title=raw_title,   track=raw_track,
    )

    # renombrar con prefijo NN solo si tiene número de pista real
    mp3_path = _prefix_single(mp3_path, raw_track)

    progress.done = True
    return out_dir


def _prefix_single(mp3_path: str, track_number: int) -> str:
    """Antepone 'NN. ' al archivo si tiene número de pista y aún no lo tiene."""
    if not track_number or track_number <= 0:
        return mp3_path
    directory = os.path.dirname(mp3_path)
    fname     = os.path.basename(mp3_path)
    if re.match(r'^\d{2}\.', fname):
        return mp3_path
    new_name = f"{track_number:02d}. {fname}"
    new_path = os.path.join(directory, new_name)
    os.rename(mp3_path, new_path)
    return new_path


# ── VIDEO ─────────────────────────────────────────────────────────────────────
def download_video(url: str, info: dict, base_path: str, progress: ProgressState) -> str:
    title   = sanitize(info.get('title', 'Unknown Video'))
    out_dir = os.path.join(base_path, title)
    os.makedirs(out_dir, exist_ok=True)

    ydl_opts = {
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': os.path.join(out_dir, '%(title)s.%(ext)s'),
        'merge_output_format': 'mp4',
        'progress_hooks': [progress.hook],
        'quiet': True,
        'no_warnings': True,
    }

    _extract_with_retries(url, ydl_opts, download=True, progress=progress)

    progress.done = True
    return out_dir


# ── OTROS VIDEOS (Modern Marvels hardcoded) ────────────────────────────────────
SHOW_DIR = "/mnt/virtual_storage/Plex/Shows/Modern Marvels/Season 01"
SHOW_S   = 15

def _get_next_episode() -> int:
    pattern = re.compile(r'Modern\.Marvels\.S\d+E(\d+)\.mp4', re.IGNORECASE)
    max_ep  = 0
    if os.path.isdir(SHOW_DIR):
        for fname in os.listdir(SHOW_DIR):
            m = pattern.match(fname)
            if m:
                ep = int(m.group(1))
                if ep > max_ep:
                    max_ep = ep
    return max_ep + 1

def download_other(url: str, progress: ProgressState) -> tuple[str, str]:
    os.makedirs(SHOW_DIR, exist_ok=True)

    next_ep  = _get_next_episode()
    filename = f"Modern.Marvels.S{SHOW_S:02d}E{next_ep:02d}.mp4"
    out_path = os.path.join(SHOW_DIR, filename)

    ydl_opts = {
        'format': 'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': out_path,
        'merge_output_format': 'mp4',
        'no_check_certificate': True,
        'http_headers': {
            'User-Agent': _CHROME_UA,
            'Referer': url,
        },
        'progress_hooks': [progress.hook],
        'quiet': True,
        'no_warnings': True,
    }

    target = _impersonate_target()
    if target:
        ydl_opts['impersonate'] = target   # imita Chrome → evita 410 Gone

    _extract_with_retries(url, ydl_opts, download=True, progress=progress)

    progress.done = True
    return SHOW_DIR, filename
