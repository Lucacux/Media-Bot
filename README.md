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

## 📄 License

Personal infrastructure project — free to use as reference.
