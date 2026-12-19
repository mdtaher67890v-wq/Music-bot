import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import yt_dlp
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
MAX_DURATION = int(os.getenv("MAX_DURATION_SECONDS", "900"))  # 15 min default
MAX_FILE_BYTES = 50 * 1024 * 1024  # Telegram bot upload limit
RESULTS = 5

# Optional YouTube cookies (helps when YouTube blocks datacenter IPs).
# Set COOKIES_B64 to the base64 of a Netscape-format cookies.txt,
# or COOKIES_FILE to a path of that file.
COOKIES_PATH = None
if os.getenv("COOKIES_B64"):
    COOKIES_PATH = str(Path(tempfile.gettempdir()) / "yt_cookies.txt")
    Path(COOKIES_PATH).write_bytes(base64.b64decode(os.environ["COOKIES_B64"]))
elif os.getenv("COOKIES_FILE") and Path(os.environ["COOKIES_FILE"]).exists():
    COOKIES_PATH = os.environ["COOKIES_FILE"]

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO
)
log = logging.getLogger("musicbot")


# ---------- yt-dlp helpers (blocking, run in threads) ----------

def _base_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        # YouTube needs a JS runtime (node) to solve its challenges
        "js_runtimes": {"node": {}},
        "remote_components": ["ejs:github"],
    }
    if COOKIES_PATH:
        opts["cookiefile"] = COOKIES_PATH
    return opts


def _search(query: str, limit: int = RESULTS) -> list[dict]:
    opts = {**_base_opts(), "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    return [e for e in (info.get("entries") or []) if e and e.get("id")]


def _download(video_id: str, out_dir: str, title: str | None = None) -> dict:
    """Try YouTube first; if it is blocked, fall back to SoundCloud search."""
    opts = {
        **_base_opts(),
        "noplaylist": True,
        "format": "bestaudio/best",
        "outtmpl": str(Path(out_dir) / "track.%(ext)s"),
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "match_filter": yt_dlp.utils.match_filter_func(
            f"duration <= {MAX_DURATION}"
        ),
    }
    sources = [f"https://www.youtube.com/watch?v={video_id}"]
    if title:
        sources.append(f"scsearch1:{title}")

    last_err: Exception | None = None
    for src in sources:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(src, download=True)
            if info and info.get("entries"):
                info = info["entries"][0]
            path = Path(out_dir) / "track.mp3"
            if info and path.exists():
                return {
                    "path": path,
                    "title": info.get("title") or title or "Unknown",
                    "performer": info.get("uploader") or info.get("channel") or "",
                    "duration": int(info.get("duration") or 0),
                }
        except Exception as e:
            last_err = e
            log.warning("source failed (%s): %s", src.split(":")[0], e)

    raise last_err or RuntimeError("No downloadable source found")


def _fmt_duration(seconds) -> str:
    if not seconds:
        return "?"
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


# ---------- .lrc (synced lyrics) via LRCLIB ----------

def _clean_title(title: str) -> str:
    t = re.sub(r"[\(\[].*?[\)\]]", " ", title)  # drop (Official Video), [HD] ...
    t = re.sub(r"(?i)\b(official|video|audio|lyrics?|hd|4k|mv)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -|")


def _fetch_lrc(query: str) -> tuple[str, str] | None:
    """Return (file_name, lrc_text) or None if no synced lyrics are found."""
    url = "https://lrclib.net/api/search?q=" + urllib.parse.quote(_clean_title(query))
    req = urllib.request.Request(url, headers={"User-Agent": "TelegramMusicBot/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        items = json.loads(resp.read().decode("utf-8"))

    for it in items:
        synced = it.get("syncedLyrics")
        if synced:
            track = it.get("trackName") or "lyrics"
            artist = it.get("artistName") or ""
            header = f"[ti:{track}]\n[ar:{artist}]\n"
            name = re.sub(r'[\\/:*?"<>|]', "", f"{artist} - {track}".strip(" -"))[:80]
            return f"{name}.lrc", header + synced
    return None


async def _send_lrc(chat, query: str):
    status = await chat.send_message("📝 Looking for synced lyrics...")
    try:
        found = await asyncio.to_thread(_fetch_lrc, query)
    except Exception:
        log.exception("lrc fetch failed")
        await status.edit_text("⚠️ Couldn't reach the lyrics service. Try again later.")
        return
    if not found:
        await status.edit_text("😕 No synced lyrics (.lrc) found for this song.")
        return
    name, text = found
    buf = io.BytesIO(text.encode("utf-8"))
    await chat.send_document(document=buf, filename=name)
    await status.delete()


# ---------- Telegram handlers ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎵 *Music Bot*\n\n"
        "Send me a song name and I'll send you the MP3.\n\n"
        "/search <name> – pick from top results\n"
        "/play <name> – send the best match instantly\n"
        "/lrc <name> – get the synced lyrics (.lrc) file\n"
        "/help – show this message",
        parse_mode="Markdown",
    )


async def search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args) if context.args else (update.message.text or "")
    query = query.strip()
    if not query or query.startswith("/"):
        await update.message.reply_text("Usage: /search <song name>")
        return

    await update.message.chat.send_action(ChatAction.TYPING)
    try:
        results = await asyncio.to_thread(_search, query)
    except Exception:
        log.exception("search failed")
        await update.message.reply_text("⚠️ Search failed. Try again in a moment.")
        return

    if not results:
        await update.message.reply_text("No results found 😕")
        return

    titles = context.application.bot_data.setdefault("titles", {})
    for r in results:
        titles[r["id"]] = r.get("title", "")
    if len(titles) > 500:  # keep memory small
        for k in list(titles)[:250]:
            titles.pop(k, None)

    keyboard = [
        [
            InlineKeyboardButton(
                f"{r.get('title', 'Unknown')[:45]} · {_fmt_duration(r.get('duration'))}",
                callback_data=f"dl:{r['id']}",
            )
        ]
        for r in results
    ]
    await update.message.reply_text(
        f"Results for *{query}*:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def _send_song(chat, video_id: str, title: str | None):
    status = await chat.send_message("⏳ Getting your song...")
    tmp = tempfile.mkdtemp(prefix="musicbot_")
    try:
        await chat.send_action(ChatAction.UPLOAD_VOICE)
        data = await asyncio.to_thread(_download, video_id, tmp, title)
        path: Path = data["path"]

        if path.stat().st_size > MAX_FILE_BYTES:
            await status.edit_text("❌ File is larger than Telegram's 50 MB bot limit.")
            return

        with path.open("rb") as f:
            await chat.send_audio(
                audio=f,
                title=data["title"],
                performer=data["performer"],
                duration=data["duration"],
                filename=f"{data['title'][:60]}.mp3",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("📝 Get .lrc lyrics", callback_data=f"lrc:{video_id}")]]
                ),
            )
        await status.delete()
    except Exception as e:
        log.exception("download failed")
        msg = str(e).replace("ERROR: ", "").strip()
        reason = msg.splitlines()[0][:200] if msg else type(e).__name__
        hint = ""
        if "Sign in to confirm" in msg or "not a bot" in msg:
            hint = "\n\nYouTube is blocking this server. The owner needs to add cookies (see README)."
        await status.edit_text(f"❌ Couldn't get this song:\n{reason}{hint}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def play(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text("Usage: /play <song name>")
        return
    try:
        results = await asyncio.to_thread(_search, query, 1)
    except Exception:
        log.exception("search failed")
        await update.message.reply_text("⚠️ Search failed. Try again.")
        return
    if not results:
        await update.message.reply_text("No results found 😕")
        return
    r = results[0]
    context.application.bot_data.setdefault("titles", {})[r["id"]] = r.get("title", "")
    await _send_song(update.effective_chat, r["id"], r.get("title"))


async def lrc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text("Usage: /lrc <song name>")
        return
    await _send_lrc(update.effective_chat, query)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    titles = context.application.bot_data.get("titles", {})
    if q.data and q.data.startswith("dl:"):
        vid = q.data[3:]
        await _send_song(q.message.chat, vid, titles.get(vid))
    elif q.data and q.data.startswith("lrc:"):
        title = titles.get(q.data[4:])
        if not title:
            await q.message.chat.send_message("Search the song again, then try /lrc <name>.")
            return
        await _send_lrc(q.message.chat, title)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled error", exc_info=context.error)


def main():
    if not TOKEN:
        raise SystemExit("BOT_TOKEN is missing. Copy .env.example to .env and set it.")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg not found. Install it first (see README).")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("search", search))
    app.add_handler(CommandHandler("play", play))
    app.add_handler(CommandHandler("lrc", lrc))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^(dl|lrc):"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, search))
    app.add_error_handler(on_error)

    log.info("Bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
