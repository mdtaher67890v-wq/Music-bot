# Telegram Music Bot + File Store

Search YouTube and receive songs as MP3, get synced lyrics (.lrc), and store
any file on Telegram's own servers with a public share link — all inside
Telegram.

## Commands
- Send any text – shows top 5 song results as buttons
- `/search <name>` – same as above
- `/play <name>` – sends the best-matching song instantly
- `/lrc <name>` – get synced lyrics as a `.lrc` file
- Send any document / photo / video / audio / voice note – the bot stores it
  and replies with a public link (`t.me/yourbot?start=file_<code>`) and a
  short code. Anyone with the link or code can fetch the file, no login needed.
- `/getfile <code>` – fetch a stored file by its code
- `/help` – usage

## Setup

1. Install Python 3.10+ and **ffmpeg**
   - Ubuntu/Debian: `sudo apt install ffmpeg`
   - macOS: `brew install ffmpeg`
   - Windows: `winget install ffmpeg`
2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
3. Create your config:
   ```
   cp .env.example .env
   ```
   Open `.env` and paste your BotFather token after `BOT_TOKEN=`.
4. **Set up file storage** (skip if you only want music):
   - In Telegram, create a new **private channel** (or group) — this is
     where files actually live ("Telegram Cloud" storage). Keep it private;
     nobody needs to see it, the bot just uses it as a locker.
   - Add your bot to that channel as an **administrator** (needs permission
     to post messages).
   - Get the channel's numeric ID. Easiest way: forward any message from the
     channel to **@userinfobot** or **@JsonDumpBot**, or temporarily add
     **@RawDataBot** to the channel — it will show an `id` like
     `-1001234567890`.
   - Add that value to `.env`:
     ```
     STORAGE_CHAT_ID=-1001234567890
     ```
5. Run:
   ```
   python bot.py
   ```

## Docker
```
docker build -t musicbot .
docker run -d --restart unless-stopped --env-file .env -v $(pwd)/data:/app/data musicbot
```
Mounting a volume at `/app/data` (and setting `FILESTORE_DB=/app/data/filestore.json`
in `.env`) keeps your file-store codes working across container restarts.
On Railway, add a **Volume** mounted at `/app/data` for the same reason —
without it, the code → file map resets whenever the service redeploys
(previously shared links stop working, though the original files stay safe
in your storage channel).

## Notes
- Telegram bots can upload/download files up to 50 MB through this API.
- "Public" access means anyone with the link/code can fetch the file —
  there's no password. Don't store anything sensitive this way.
- Keep `.env` private and never commit it. If your token ever leaks, revoke
  it in @BotFather with `/revoke`.
- If YouTube downloads start failing, update yt-dlp: `pip install -U yt-dlp`.
- Only store/share content you have the right to.
