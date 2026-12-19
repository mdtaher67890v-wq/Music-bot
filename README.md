# Telegram Music Bot

Search YouTube and receive songs as MP3 right inside Telegram.

## Commands
- Send any text – shows top 5 results as buttons
- `/search <name>` – same as above
- `/play <name>` – downloads the best match instantly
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
4. Run:
   ```
   python bot.py
   ```

## Docker
```
docker build -t musicbot .
docker run -d --restart unless-stopped --env-file .env musicbot
```

## Notes
- Telegram bots can upload files up to 50 MB; songs longer than `MAX_DURATION_SECONDS` (default 15 min) are skipped.
- Keep `.env` private and never commit it. If your token ever leaks, revoke it in @BotFather with `/revoke`.
- If downloads start failing, update yt-dlp: `pip install -U yt-dlp`.
- Only download content you have the right to.
