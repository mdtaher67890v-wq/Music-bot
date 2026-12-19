FROM python:3.12-slim

# ffmpeg: MP3 conversion. nodejs: lets yt-dlp solve YouTube's JS challenges.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .

CMD ["python", "bot.py"]
