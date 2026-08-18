"""Escalera de reintentos: comportamiento sin tocar la red."""
import sys, types
sys.path.insert(0, '/home/resnullius/Projects/bots/Media-Bot')
import downloader as d

# bot.py llama a bot.run(TOKEN) al importarse (no tiene guarda __main__), asi
# que lo neutralizamos para poder testear sus helpers puros.
from discord.ext import commands
commands.Bot.run = lambda self, *a, **k: None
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

def run(url, behaviour, progress=None):
    FakeYDL.behaviour = behaviour; calls.clear()
    err = None
    try:
        res = d._extract_with_retries(url, {'quiet': True}, progress=progress)
    except Exception as exc:
        res, err = None, str(exc)
    return res, err

# 1) 403 en los dos primeros → recupera en el tercero, sin marcar degradado
p = d.ProgressState()
res, err = run(YT, lambda n, o: (_ for _ in ()).throw(Exception(BLOCK)) if n < 3 else {"ok": 1}, p)
assert res == {"ok": 1} and len(calls) == 3 and p.degraded is None
assert calls[1]['cachedir'] is False and calls[2]['source_address'] == '0.0.0.0'
print("1) recupera en el escalon 3, sin degradar")

# 2) error que no es bloqueo → un solo intento, propaga
res, err = run(YT, lambda n, o: (_ for _ in ()).throw(Exception("ERROR: Private video")))
assert res is None and "Private video" in err and len(calls) == 1
print("2) error no-bloqueo: 1 intento y propaga")

# 3) solo sobrevive el ultimo escalon → baja, marca degradado y avisa en Discord
p = d.ProgressState()
res, err = run(YT, lambda n, o: {"ok": 1} if n == 5 else (_ for _ in ()).throw(Exception(BLOCK)), p)
assert res == {"ok": 1} and len(calls) == 5
assert calls[4]['extractor_args']['youtube']['player_client'] == ['android']
assert p.degraded == 'cliente android'
warn = b.degraded_warning(p)
assert 'Calidad degradada' in warn and 'cliente android' in warn
print("3) cae al escalon android:", warn.strip().replace('\n', ' ')[:78])

# 4) todos bloqueados → propaga tras 5 intentos, sin marcar exito
p = d.ProgressState()
res, err = run(YT, lambda n, o: (_ for _ in ()).throw(Exception(BLOCK)), p)
assert res is None and "403" in err and len(calls) == 5 and p.degraded is None
print("4) los 5 escalones bloqueados: propaga el 403")

# 5) no-YouTube → sin escalera
res, err = run(VIM, lambda n, o: (_ for _ in ()).throw(Exception(BLOCK)))
assert len(calls) == 1
print("5) URL no-YouTube: 1 intento, sin escalera")

# 6) POT_PROVIDER_URL se inyecta en todos los escalones sin pisar player_client
d.POT_PROVIDER_URL = "http://bgutil-pot-provider:4416"
res, err = run(YT, lambda n, o: {"ok": 1})
ea = calls[0]['extractor_args']
assert ea['youtubepot-bgutilhttp']['base_url'] == ["http://bgutil-pot-provider:4416"]
d.POT_PROVIDER_URL = ""
res, err = run(YT, lambda n, o: {"ok": 1})
assert 'youtubepot-bgutilhttp' not in calls[0]['extractor_args']
print("6) base_url del provider: se inyecta si esta la env, se omite si no")

print("\nTODO OK")
