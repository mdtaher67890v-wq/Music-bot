import asyncio
import logging
import os
import shutil
import tempfile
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

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO
)
log = logging.getLogger("musicbot")


# ---------- yt-dlp helpers (blocking, run in threads) ----------

def _search(query: str, limit: int = RESULTS) -> list[dict]:
    opts = {"quiet": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    return [e for e in (info.get("entries") or []) if e and e.get("id")]


def _download(video_id: str, out_dir: str) -> dict:
    opts = {
        "quiet": True,
        "noplaylist": True,
        "format": "bestaudio/best",
        "outtmpl": str(Path(out_dir) / "%(id)s.%(ext)s"),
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
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/watch?v={video_id}", download=True
        )
    path = Path(out_dir) / f"{video_id}.mp3"
    return {
        "path": path,
        "title": info.get("title", "Unknown"),
        "performer": info.get("uploader") or info.get("channel") or "",
        "duration": int(info.get("duration") or 0),
    }


def _fmt_duration(seconds) -> str:
    if not seconds:
        return "?"
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


# ---------- Telegram handlers ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎵 *Music Bot*\n\n"
        "Send me a song name and I'll find it for you.\n\n"
        "/search <name> – pick from top results\n"
        "/play <name> – download the best match instantly\n"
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


async def _send_song(chat, video_id: str):
    status = await chat.send_message("⏳ Downloading...")
    tmp = tempfile.mkdtemp(prefix="musicbot_")
    try:
        await chat.send_action(ChatAction.UPLOAD_VOICE)
        data = await asyncio.to_thread(_download, video_id, tmp)
        path: Path = data["path"]

        if not path.exists():
            await status.edit_text(
                f"❌ Couldn't download (maybe longer than {MAX_DURATION // 60} min)."
            )
            return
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
            )
        await status.delete()
    except Exception:
        log.exception("download failed")
        await status.edit_text("❌ Something went wrong while downloading.")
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
    await _send_song(update.effective_chat, results[0]["id"])


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data and q.data.startswith("dl:"):
        await _send_song(q.message.chat, q.data[3:])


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
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^dl:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, search))
    app.add_error_handler(on_error)

    log.info("Bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
