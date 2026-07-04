#!/usr/bin/env python3
"""
fix_covers.py — Normaliza carátulas y tags de una librería de música ya
descargada, para que Jellyfin/Plex las muestren bien.

Qué hace por cada .mp3:
  • Si tiene carátula embebida no-cuadrada o que no es JPEG → la recorta al
    centro a cuadrado, la pasa a JPEG y la re-embebe como COVER_FRONT.
  • Si le falta el albumartist (TPE2) → lo copia desde el artista (TPE1).
  • Reescribe los tags en ID3v2.3 (máxima compatibilidad).
Por cada carpeta de álbum:
  • Si no hay cover.jpg / folder.jpg y algún track tiene carátula → genera
    un cover.jpg de carpeta.

Lo que NO puede hacer: inventar carátulas. Los tracks que quedaron SIN ninguna
imagen no se pueden arreglar sin la fuente: re-descargalos con el bot nuevo, o
ponéles una cover.jpg en la carpeta a mano.

Uso:
  python3 fix_covers.py --dry-run                      # solo muestra qué haría
  python3 fix_covers.py /mnt/virtual_storage/Plex/Music   # aplica cambios
"""
import os
import io
import sys
import argparse

from PIL import Image
from mutagen.id3 import (
    ID3, ID3NoHeaderError,
    APIC, TPE1, TPE2,
)

DEFAULT_BASE  = "/mnt/virtual_storage/Plex/Music"
COVER_SIZE    = 1000
COVER_QUALITY = 90
FOLDER_COVERS = ("cover.jpg", "cover.png", "folder.jpg", "folder.png")


def square_jpeg_bytes(raw: bytes, size: int = COVER_SIZE) -> bytes:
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


def needs_normalizing(raw: bytes) -> bool:
    """True si la carátula no es cuadrada o no es JPEG."""
    try:
        im = Image.open(io.BytesIO(raw))
        return im.format != "JPEG" or im.width != im.height
    except Exception:
        return True  # ilegible → la reescribimos


def process_mp3(path: str, dry: bool) -> tuple[bool, bytes | None]:
    """
    Devuelve (modificado, cover_bytes). cover_bytes sirve para el cover.jpg
    de carpeta (puede ser None si el track no tenía imagen).
    """
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    except Exception as e:
        print(f"   ⚠️  no se pudo leer ID3: {os.path.basename(path)} ({e})")
        return False, None

    changed = False
    cover_out: bytes | None = None

    # ── carátula ──
    apics = tags.getall("APIC")
    if apics:
        raw = apics[0].data
        if needs_normalizing(raw):
            try:
                fixed = square_jpeg_bytes(raw)
                if not dry:
                    tags.delall("APIC")
                    tags.add(APIC(encoding=3, mime="image/jpeg", type=3,
                                  desc="Cover", data=fixed))
                cover_out = fixed
                changed = True
                print(f"   🖼️  carátula normalizada → cuadrada/JPEG")
            except Exception as e:
                print(f"   ⚠️  no se pudo normalizar carátula ({e})")
                cover_out = raw
        else:
            cover_out = raw  # ya estaba bien, sirve para el cover de carpeta
    else:
        print(f"   ⛔ sin carátula embebida (no recuperable): "
              f"{os.path.basename(path)}")

    # ── albumartist faltante ──
    if not tags.getall("TPE2"):
        artist = tags.getall("TPE1")
        if artist:
            if not dry:
                tags.setall("TPE2", [TPE2(encoding=3, text=artist[0].text[0])])
            changed = True
            print(f"   🏷️  albumartist (TPE2) seteado desde el artista")

    # Guardar en v2.3 si hubo cambios (o forzar para homogeneizar la versión).
    if changed and not dry:
        try:
            tags.save(path, v2_version=3)
        except Exception as e:
            print(f"   ⚠️  no se pudo guardar: {e}")

    return changed, cover_out


def folder_has_cover(folder: str) -> bool:
    return any(os.path.exists(os.path.join(folder, c)) for c in FOLDER_COVERS)


def main():
    ap = argparse.ArgumentParser(description="Normaliza carátulas/tags de música para Jellyfin/Plex")
    ap.add_argument("base", nargs="?", default=DEFAULT_BASE,
                    help=f"Carpeta raíz de música (default: {DEFAULT_BASE})")
    ap.add_argument("--dry-run", action="store_true",
                    help="No escribe nada, solo muestra qué haría")
    args = ap.parse_args()

    if not os.path.isdir(args.base):
        print(f"❌ No existe la carpeta: {args.base}")
        sys.exit(1)

    mode = "DRY-RUN (sin cambios)" if args.dry_run else "APLICANDO CAMBIOS"
    print(f"📂 Librería: {args.base}")
    print(f"⚙️  Modo: {mode}\n")

    stats = {"mp3": 0, "fixed": 0, "no_art": 0, "folder_covers": 0}

    for root, _dirs, files in os.walk(args.base):
        mp3s = sorted(f for f in files if f.lower().endswith(".mp3"))
        if not mp3s:
            continue

        print(f"▶ {root}")
        folder_cover_candidate: bytes | None = None

        for fname in mp3s:
            stats["mp3"] += 1
            path = os.path.join(root, fname)
            changed, cover = process_mp3(path, args.dry_run)
            if changed:
                stats["fixed"] += 1
            if cover is None:
                stats["no_art"] += 1
            elif folder_cover_candidate is None:
                folder_cover_candidate = cover

        # cover.jpg de carpeta si falta y tenemos una imagen
        if folder_cover_candidate and not folder_has_cover(root):
            dst = os.path.join(root, "cover.jpg")
            if not args.dry_run:
                try:
                    with open(dst, "wb") as f:
                        f.write(folder_cover_candidate)
                except Exception as e:
                    print(f"   ⚠️  no se pudo escribir cover.jpg ({e})")
                    continue
            stats["folder_covers"] += 1
            print(f"   📁 cover.jpg de carpeta {'(se crearía)' if args.dry_run else 'creado'}")
        print()

    print("─" * 50)
    print(f"🎵 mp3 procesados      : {stats['mp3']}")
    print(f"✅ archivos modificados: {stats['fixed']}")
    print(f"📁 cover.jpg de carpeta: {stats['folder_covers']}")
    print(f"⛔ sin carátula        : {stats['no_art']}  (re-descargar con el bot nuevo)")
    if args.dry_run:
        print("\nFue dry-run. Corré sin --dry-run para aplicar.")
    else:
        print("\nListo. En Jellyfin: Scan library files, y si hace falta, en el álbum:")
        print("Refresh metadata → Replace existing images.")


if __name__ == "__main__":
    main()
