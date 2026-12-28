FROM python:3.13-slim

# FFmpeg converts the audio; libopus encodes it for Discord voice.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libopus0 \
    && rm -rf /var/lib/apt/lists/*

# JavaScript runtime used by yt-dlp to access YouTube.
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py .

RUN useradd --create-home botuser
USER botuser

CMD ["python", "bot.py"]
