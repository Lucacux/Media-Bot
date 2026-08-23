import os
import re
import asyncio
import discord
from discord.ext import commands
from dotenv import load_dotenv
import downloader
from downloader import ProgressState

load_dotenv()

TOKEN              = os.getenv("DISCORD_TOKEN")
MUSIC_BASE         = os.getenv("MUSIC_BASE", "/mnt/virtual_storage/Plex/Music")
VIDEO_BASE         = os.getenv("VIDEO_BASE", "/mnt/virtual_storage/Plex/Personal")
ALLOWED_CHANNEL_ID = int(os.getenv("ALLOWED_CHANNEL_ID", "0"))
STATUS_CHANNEL_ID  = int(os.getenv("STATUS_CHANNEL_ID", "0"))

REFRESH_INTERVAL = 3

YOUTUBE_REGEX = re.compile(
    r'https?://(?:www\.)?(?:'
    r'youtube\.com/watch\?(?:[^&\s]*&)*v=[\w\-]+'
    r'|youtu\.be/[\w\-]+'
    r'|youtube\.com/shorts/[\w\-]+'
    r'|youtube\.com/live/[\w\-]+'
    r')(?:[\?&][^\s]*)?'
)

# Detecta cualquier URL válida
GENERIC_URL_REGEX = re.compile(r'https?://[^\s]+')

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)


# ──────────────────────────────────────────────
# Barra de progreso
# ──────────────────────────────────────────────
def progress_bar(percent: float, length: int = 16) -> str:
    filled = int(length * percent / 100)
    return f"`[{'█' * filled}{'░' * (length - filled)}]`"


def degraded_warning(progress: ProgressState) -> str:
    """
    Aviso cuando la descarga solo salio por un escalon de peor calidad. Aplica
    a video: la musica por debajo de MIN_MUSIC_ABR se rechaza directamente en
    downloader.py en vez de entrar a la libreria disfrazada de 320.
    """
    if not progress.degraded:
        return ""
    return (f"\n⚠️ Calidad degradada: salio por `{progress.degraded}`, "
            f"el unico camino que quedaba. Si se repite, rebuildeá la imagen "
            f"sin cache para traer el ultimo yt-dlp.")


# Motivos por los que get_info() falla que NO son "URL invalida". Decir
# "URL invalida o no accesible" cuando el link esta perfecto y el video fue
# dado de baja manda a revisar lo que no es. Orden = prioridad: el primero que
# matchee gana.
_MOTIVOS_INFO = [
    (re.compile(r'copyright', re.I),
     "🚫 **Ese video fue dado de baja por copyright.** El link esta bien; el "
     "video ya no esta en YouTube."),
    # Dos redacciones distintas segun de donde venga: una entrada de playlist
    # da "Video unavailable" y el video directo da "This video is
    # unavailable". El `is` opcional cubre las dos.
    (re.compile(r'video (is )?unavailable|video no disponible'
                r'|has been removed|no longer available', re.I),
     "🚫 **Ese video ya no esta disponible en YouTube.** El link esta bien, "
     "pero YouTube lo dio de baja. Si lo estas viendo ahora, es la pestana "
     "reproduciendo lo que ya tenia cargado."),
    (re.compile(r'private video', re.I),
     "🔒 **El video es privado.**"),
    (re.compile(r'confirm your age|age-restricted', re.I),
     "🔞 **El video tiene restriccion de edad** y no se puede bajar sin sesion."),
    (re.compile(r'members-only|join this channel', re.I),
     "💳 **El video es solo para miembros del canal.**"),
    # yt-dlp lo dice de varias formas: "not available in your country" y
    # "has not made this video available in your country". Basta el sufijo.
    (re.compile(r'available in your country|geo.?restricted', re.I),
     "🌍 **El video esta bloqueado en esta region.**"),
]


def explain_info_error(exc: Exception) -> str:
    """Titular honesto para un fallo de get_info()."""
    texto = str(exc)
    for patron, mensaje in _MOTIVOS_INFO:
        if patron.search(texto):
            return mensaje
    return "❌ No pude leer esa URL."


def build_progress_content(progress: ProgressState, media_type: str) -> str:
    icons = {"music": "🎵", "video": "🎬", "other": "🎞️"}
    icon  = icons.get(media_type, "⬇️")

    if progress.postprocessing:
        return (
            f"{icon} **Convirtiendo y escribiendo metadatos…**\n"
            f"{progress_bar(100)} `100%`\n"
            f"⚙️ FFmpeg procesando el archivo, casi listo…"
        )

    size_info = (
        f"`{progress.downloaded_mb:.1f} MB / {progress.total_mb:.1f} MB`"
        if progress.total_mb > 0
        else f"`{progress.downloaded_mb:.1f} MB`"
    )

    return (
        f"{icon} **Descargando…**\n"
        f"{progress_bar(progress.percent)} `{progress.percent:.1f}%`\n"
        f"⚡ Velocidad: `{progress.speed}`  ⏱️ ETA: `{progress.eta}`\n"
        f"💾 {size_info}"
    )


# ──────────────────────────────────────────────
# Updater async
# ──────────────────────────────────────────────
async def progress_updater(msg: discord.Message, progress: ProgressState, media_type: str):
    while not progress.done:
        await asyncio.sleep(REFRESH_INTERVAL)
        if progress.done:
            break
        try:
            await msg.edit(content=build_progress_content(progress, media_type))
        except discord.HTTPException:
            pass


# ──────────────────────────────────────────────
# Vista YouTube (4 botones)
# ──────────────────────────────────────────────
class MediaTypeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.choice: str | None = None

    @discord.ui.button(label="🎵  Música", style=discord.ButtonStyle.primary)
    async def music_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "music"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="🎬  Video", style=discord.ButtonStyle.secondary)
    async def video_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "video"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="🎞️  Otros Videos", style=discord.ButtonStyle.success)
    async def other_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "other"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="✖  Cancelar", style=discord.ButtonStyle.danger)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "cancel"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    def _disable_all(self):
        for item in self.children:
            item.disabled = True

    async def on_timeout(self):
        self._disable_all()


# ──────────────────────────────────────────────
# Vista sitios externos (2 botones)
# ──────────────────────────────────────────────
class OtherSiteView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.choice: str | None = None

    @discord.ui.button(label="🎞️  Descargar como Otros Videos", style=discord.ButtonStyle.success)
    async def other_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "other"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="✖  Cancelar", style=discord.ButtonStyle.danger)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choice = "cancel"
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    def _disable_all(self):
        for item in self.children:
            item.disabled = True

    async def on_timeout(self):
        self._disable_all()


# ──────────────────────────────────────────────
# Preview embed
# ──────────────────────────────────────────────
def build_preview_embed(info: dict, is_youtube: bool = True) -> discord.Embed:
    title     = info.get('title', 'Sin título')
    uploader  = info.get('uploader', 'Desconocido')
    duration  = info.get('duration', 0) or 0
    mins, sec = divmod(int(duration), 60)
    thumb     = info.get('thumbnail', '')

    embed = discord.Embed(
        title="📥 URL de YouTube detectada" if is_youtube else "📥 URL externa detectada",
        description=f"**{title}**",
        color=discord.Color.blurple()
    )
    embed.add_field(name="Canal",    value=uploader,             inline=True)
    embed.add_field(name="Duración", value=f"{mins}:{sec:02d}", inline=True)
    if thumb:
        embed.set_thumbnail(url=thumb)
    embed.set_footer(text="¿Dónde querés guardar este contenido?")
    return embed


# ──────────────────────────────────────────────
# on_ready
# ──────────────────────────────────────────────
@bot.event
async def on_ready():
    print(f"✅ Bot conectado como {bot.user} (ID: {bot.user.id})")

    if not STATUS_CHANNEL_ID:
        return
    channel = bot.get_channel(STATUS_CHANNEL_ID)
    if not channel:
        return

    embed = discord.Embed(
        title="🎬 Media-Bot ONLINE — Pentium-Ubuntu",
        description="Descarga activa. Rutas Plex configuradas.",
        color=discord.Color.green()
    )
    embed.add_field(
        name="📁 Rutas configuradas",
        value=(
            f"🎵 Música → `{MUSIC_BASE}`\n"
            f"🎬 Video → `{VIDEO_BASE}`\n"
            f"🎞️ Otros → `/mnt/virtual_storage/Plex/Shows/Modern Marvels/Season 01`"
        ),
        inline=False
    )
    embed.add_field(
        name="⚙️ Cómo usar",
        value=(
            "Pegá cualquier URL en este canal.\n"
            "**YouTube** → Música / Video / Otros Videos\n"
            "**Otros sitios** → Otros Videos directo"
        ),
        inline=False
    )
    embed.add_field(
        name="🎵 Música",
        value="MP3 320kbps con metadatos\n`Artista / Álbum / NN. Título.mp3`",
        inline=True
    )
    embed.add_field(
        name="🎬 Video",
        value="MP4 mejor calidad\n`Título / Título.mp4`",
        inline=True
    )
    embed.add_field(
        name="🎞️ Otros Videos",
        value="MP4 ≤1080p\n`Modern.Marvels.S15Exx.mp4`",
        inline=True
    )
    embed.set_footer(text="youtube.com • youtu.be • Shorts • Lives • otros sitios")
    await channel.send(embed=embed)


# ──────────────────────────────────────────────
# on_message
# ──────────────────────────────────────────────
@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if ALLOWED_CHANNEL_ID and message.channel.id != ALLOWED_CHANNEL_ID:
        await bot.process_commands(message)
        return

    yt_match      = YOUTUBE_REGEX.search(message.content)
    generic_match = GENERIC_URL_REGEX.search(message.content)

    # Sin ninguna URL → ignorar
    if not generic_match:
        await bot.process_commands(message)
        return

    url        = yt_match.group(0) if yt_match else generic_match.group(0)
    is_youtube = bool(yt_match)
    loop       = asyncio.get_event_loop()

    status_msg = await message.channel.send("🔍 Analizando URL...")

    # ── Intentar obtener info ──
    try:
        info = await loop.run_in_executor(None, downloader.get_info, url)
    except Exception as exc:
        await status_msg.edit(
            content=f"{explain_info_error(exc)}\n```{exc}```")
        return

    # ── Mostrar embed y botones según tipo de URL ──
    embed = build_preview_embed(info, is_youtube)

    if is_youtube:
        view = MediaTypeView()
    else:
        view = OtherSiteView()

    await status_msg.edit(content=None, embed=embed, view=view)
    await view.wait()

    choice = view.choice

    if choice in (None, "cancel"):
        await status_msg.edit(
            content="⏹️ Operación cancelada." if choice == "cancel"
                    else "⏰ Tiempo agotado. Operación cancelada.",
            embed=None, view=None
        )
        return

    # ── Música ──
    if choice == "music":
        progress = ProgressState()
        await status_msg.edit(
            content=build_progress_content(progress, "music"),
            embed=None, view=None
        )
        updater = asyncio.create_task(progress_updater(status_msg, progress, "music"))
        try:
            out_path = await loop.run_in_executor(
                None, downloader.download_music, url, info, MUSIC_BASE, progress
            )
            updater.cancel()
            await status_msg.edit(
                content=f"✅ **Música descargada exitosamente.**\n📁 `{out_path}`"
                        + degraded_warning(progress)
            )
        except Exception as exc:
            updater.cancel()
            progress.done = True
            await status_msg.edit(content=f"❌ Error al descargar música.\n```{exc}```")

    # ── Video YouTube ──
    elif choice == "video":
        progress = ProgressState()
        await status_msg.edit(
            content=build_progress_content(progress, "video"),
            embed=None, view=None
        )
        updater = asyncio.create_task(progress_updater(status_msg, progress, "video"))
        try:
            out_path = await loop.run_in_executor(
                None, downloader.download_video, url, info, VIDEO_BASE, progress
            )
            updater.cancel()
            await status_msg.edit(
                content=f"✅ **Video descargado exitosamente.**\n📁 `{out_path}`"
            )
        except Exception as exc:
            updater.cancel()
            progress.done = True
            await status_msg.edit(content=f"❌ Error al descargar video.\n```{exc}```")

    # ── Otros Videos ──
    elif choice == "other":
        progress = ProgressState()
        await status_msg.edit(
            content=build_progress_content(progress, "other"),
            embed=None, view=None
        )
        updater = asyncio.create_task(progress_updater(status_msg, progress, "other"))
        try:
            out_dir, filename = await loop.run_in_executor(
                None, downloader.download_other, url, progress
            )
            updater.cancel()
            await status_msg.edit(
                content=(
                    f"✅ **Descargado como Modern Marvels.**\n"
                    f"📁 `{out_dir}`\n"
                    f"🎬 `{filename}`"
                )
            )
        except Exception as exc:
            updater.cancel()
            progress.done = True
            await status_msg.edit(content=f"❌ Error al descargar.\n```{exc}```")

    await bot.process_commands(message)


if __name__ == "__main__":
    bot.run(TOKEN)
