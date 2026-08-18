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

## 🔑 YouTube PO Token (required since 2026)

YouTube now binds a **PO Token** to the video before its servers will hand over a
stream. Without a token provider, `yt-dlp` extracts the metadata fine but the
media request comes back `HTTP Error 403: Forbidden` — which surfaces in Discord
as *"❌ Error al descargar música."*

The bot asks a **bgutil provider sidecar** for that token:

```bash
docker compose -f docker-compose.pot-provider.yml up -d
curl -s http://127.0.0.1:4416/ping     # {"server_uptime":...,"version":"1.3.1"}
```

Then point the bot at it with `POT_PROVIDER_URL` (see `.env.example`).

If every path is blocked anyway, `downloader.py` walks a retry ladder and, as a
last resort, falls back to the `android` player client. That one still works but
only serves format 18 (**AAC ~96 kbps**), so the bot appends a *"Calidad
degradada"* warning to the Discord message instead of silently filling the
library with low-bitrate files. Seeing that warning means the token provider is
down or blocked — check it before the whole library drifts.

## 📄 License

Personal infrastructure project — free to use as reference.
