"""Escalera de reintentos y piso de calidad: comportamiento sin tocar la red."""
import os, sys, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import downloader as d

# bot.py tiene guarda __main__, asi que importarlo no arranca el cliente de
# Discord y podemos testear sus helpers puros.
import bot as b

calls = []

class FakeYDL:
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def extract_info(self, url, download=False):
        calls.append(self.opts)
        return FakeYDL.behaviour(len(calls), self.opts)

d.yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL)
YT, VIM = "https://youtu.be/gUEF06J5fLQ", "https://vimeo.com/12345"
BLOCK   = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
LADDER  = len(d._RETRY_LADDER)

def boom(msg):
    raise Exception(msg)

def run(url, behaviour, progress=None, download=False):
    FakeYDL.behaviour = behaviour; calls.clear()
    err = None
    try:
        res = d._extract_with_retries(url, {'quiet': True},
                                      download=download, progress=progress)
    except Exception as exc:
        res, err = None, str(exc)
    return res, err

# 1) 403 en los dos primeros → recupera en el tercero, sin marcar degradado
p = d.ProgressState()
res, err = run(YT, lambda n, o: boom(BLOCK) if n < 3 else {"ok": 1}, p)
assert res == {"ok": 1} and len(calls) == 3 and p.degraded is None
assert calls[1]['cachedir'] is False
assert calls[2]['extractor_args']['youtube']['fetch_pot'] == ['always']
print("1) recupera en el escalon 3, sin degradar")

# 2) error que no es bloqueo → un solo intento, propaga
res, err = run(YT, lambda n, o: boom("ERROR: Private video"))
assert res is None and "Private video" in err and len(calls) == 1
print("2) error no-bloqueo: 1 intento y propaga")

# 3) solo sobrevive el ultimo escalon → baja, marca degradado y avisa en Discord
p = d.ProgressState()
res, err = run(YT, lambda n, o: {"ok": 1} if n == LADDER else boom(BLOCK), p)
assert res == {"ok": 1} and len(calls) == LADDER
assert calls[-1]['extractor_args']['youtube']['player_client'] == ['android']
assert p.degraded == 'cliente android'
warn = b.degraded_warning(p)
assert 'Calidad degradada' in warn and 'cliente android' in warn
print("3) cae al escalon android:", warn.strip().replace('\n', ' ')[:78])

# 4) todos bloqueados → propaga tras recorrer la escalera, sin marcar exito
p = d.ProgressState()
res, err = run(YT, lambda n, o: boom(BLOCK), p)
assert res is None and "403" in err and len(calls) == LADDER and p.degraded is None
print(f"4) los {LADDER} escalones bloqueados: propaga el 403")

# 5) no-YouTube → sin escalera
res, err = run(VIM, lambda n, o: boom(BLOCK))
assert len(calls) == 1
print("5) URL no-YouTube: 1 intento, sin escalera")

# 6) POT_PROVIDER_URL se inyecta solo si esta la env, sin pisar player_client
d.POT_PROVIDER_URL = "http://bgutil-pot-provider:4416"
run(YT, lambda n, o: {"ok": 1})
assert calls[0]['extractor_args']['youtubepot-bgutilhttp']['base_url'] \
       == ["http://bgutil-pot-provider:4416"]
d.POT_PROVIDER_URL = ""
run(YT, lambda n, o: {"ok": 1})
assert 'youtubepot-bgutilhttp' not in calls[0]['extractor_args']
print("6) base_url del provider: se inyecta si esta la env, se omite si no")

# 7) runtime JS: por defecto deno (lo que instala la imagen), configurable por
#    env para poder correr fuera del contenedor. yt-dlp como libreria no
#    autodetecta: si no lo nombras, no lo usa.
run(YT, lambda n, o: {"ok": 1})
assert calls[0]['js_runtimes'] == {'deno': {}}

assert d._parse_js_runtimes('deno')            == {'deno': {}}
assert d._parse_js_runtimes('node')            == {'node': {}}
assert d._parse_js_runtimes('deno, node')      == {'deno': {}, 'node': {}}
assert d._parse_js_runtimes('DENO')            == {'deno': {}}
assert d._parse_js_runtimes('')                == {}
assert d._parse_js_runtimes('deno:/usr/local/bin/deno') == {
    'deno': {'path': '/usr/local/bin/deno'}}

previo = d._JS_RUNTIMES
d._JS_RUNTIMES = d._parse_js_runtimes('node')
run(YT, lambda n, o: {"ok": 1})
assert calls[0]['js_runtimes'] == {'node': {}}
d._JS_RUNTIMES = previo
print("7) js_runtimes: deno por defecto, override por JS_RUNTIMES")

# 8) _audio_stats saca el bitrate del stream de audio realmente bajado
assert d._audio_stats({'requested_downloads': [
    {'format_id': '251', 'acodec': 'opus', 'abr': 133.7}]}) == ('251', 'opus', 133.7)
assert d._audio_stats({'requested_formats': [
    {'format_id': '137', 'acodec': 'none'},
    {'format_id': '140', 'acodec': 'mp4a.40.2', 'abr': 129.0}]}) == ('140', 'mp4a.40.2', 129.0)
assert d._audio_stats({'format_id': '18', 'acodec': 'mp4a.40.2'}) == ('18', 'mp4a.40.2', None)
print("8) _audio_stats lee format_id/acodec/abr del stream de audio")

# 9) el piso de calidad rechaza y borra; no deja el mp3 en la libreria
import tempfile
def intento_musica(abr, degradado):
    tmp = tempfile.mkdtemp()
    mp3 = os.path.join(tmp, 'tema.mp3')
    open(mp3, 'w').close()
    open(os.path.join(tmp, 'tema.jpg'), 'w').close()
    fmt = {'format_id': '18', 'acodec': 'mp4a.40.2', 'filepath': mp3}
    if abr is not None:
        fmt['abr'] = abr
    prog = d.ProgressState()
    prog.degraded = 'cliente android' if degradado else None
    d._extract_with_retries = lambda *a, **k: {'requested_downloads': [fmt]}
    try:
        d.download_music("https://youtu.be/x", {'title': 'T'}, tmp, prog)
        return None, os.path.exists(mp3)
    except RuntimeError as exc:
        return str(exc), os.path.exists(mp3)

original = d._extract_with_retries
msg, quedo = intento_musica(96.0, True)
assert msg and "96 kbps" in msg and not quedo
print("9) fuente de 96 kbps: rechazada y borrada ->", msg.split(';')[0])

msg, quedo = intento_musica(None, True)
assert msg and "desconocido" in msg and not quedo
print("9b) bitrate desconocido en escalon degradado: tambien rechazada")

# 9c) fuente buena: pasa el piso y el mp3 se queda
msg, quedo = intento_musica(133.7, False)
assert msg is None and quedo
print("9c) fuente de 134 kbps: pasa el piso, el mp3 se queda")

# 9d) MIN_MUSIC_ABR=0 apaga el piso entero, tambien la rama de "sin bitrate".
#     Sin esto el escape hatch no escapaba: el itag 18 del escalon degradado no
#     trae abr, asi que caia por la segunda condicion aunque el piso fuera 0.
piso = d.MIN_MUSIC_ABR
d.MIN_MUSIC_ABR = 0.0
msg, quedo = intento_musica(None, True)
assert msg is None and quedo
msg, quedo = intento_musica(48.0, True)
assert msg is None and quedo
d.MIN_MUSIC_ABR = piso
print("9d) MIN_MUSIC_ABR=0 desactiva el piso, incluso sin bitrate")

d._extract_with_retries = original

# 10) noplaylist va SIEMPRE, y como default (un caller puede pedir lo contrario).
#     Sin esto, un link copiado mientras se mira un video arrastra el
#     `&list=...&index=N` y yt-dlp se lleva la playlist entera: el 2026-08-22 un
#     link sano fallo reportando el copyright takedown de OTRO video de la lista.
run(YT, lambda n, o: {"ok": 1})
assert calls[0]['noplaylist'] is True

res, err = run(YT, lambda n, o: {"ok": 1})
d._extract_with_retries(YT, {'quiet': True, 'noplaylist': False}, download=False)
assert calls[-1]['noplaylist'] is False
print("10) noplaylist: True por defecto, el caller puede pedir lo contrario")

# 11) el titular de error dice la verdad. "URL invalida o no accesible" para un
#     video dado de baja manda a revisar el link, que es lo unico que estaba bien.
casos = [
    ("ERROR: [youtube] X: Video unavailable. It was removed following a "
     "copyright removal request by BELLIA THIERRY", "copyright"),
    ("ERROR: [youtube] X: Video unavailable",        "ya no esta disponible"),
    # el video directo lo dice con un "is" en el medio; la entrada de playlist no
    ("ERROR: [youtube] X: This video is unavailable", "ya no esta disponible"),
    ("ERROR: [youtube] X: Private video",            "privado"),
    ("ERROR: Sign in to confirm your age",           "restriccion de edad"),
    ("ERROR: Join this channel to get access",       "solo para miembros"),
    ("ERROR: The uploader has not made this video available in your country",
                                                     "bloqueado en esta region"),
    ("ERROR: unable to open for writing: No space left on device",
                                                     "No pude leer esa URL"),
]
for texto, esperado in casos:
    got = b.explain_info_error(Exception(texto))
    assert esperado in got, f"{texto[:40]!r} -> {got!r}"
assert "copyright" in b.explain_info_error(Exception(
    "Video unavailable. It was removed following a copyright removal request"))
print("11) explain_info_error: 7 motivos distinguidos, copyright gana a genericos")

print("\nTODO OK")
