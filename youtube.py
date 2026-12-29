"""YouTube access: link validation, video data and the audio stream."""

import json
import subprocess
import sys
from collections import deque
from urllib.parse import parse_qs, urlparse

import discord
import yt_dlp

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
YTDL_OPTIONS = {
    "format": "bestaudio[acodec=opus]/bestaudio/best",
    # A watch link that also names a playlist loads only the video.
    "noplaylist": True,
    # Lists the videos of a playlist without opening each one.
    "extract_flat": "in_playlist",
    "quiet": True,
}
UNAVAILABLE_TITLES = {"[Private video]", "[Deleted video]"}
# Audio loaded before playback starts: 3 seconds in packets of 20 ms.
PREBUFFER_PACKETS = 150


def is_youtube_url(url: str) -> bool:
    # Only YouTube is accepted: yt-dlp would otherwise open almost any address.
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.hostname == "youtu.be":
        return len(parsed.path) > 1
    if parsed.hostname not in YOUTUBE_HOSTS:
        return False
    if parsed.path == "/watch":
        return "v" in parse_qs(parsed.query)
    if parsed.path == "/playlist":
        return "list" in parse_qs(parsed.query)
    return parsed.path.startswith(("/shorts/", "/live/"))


def extract(url: str) -> dict:
    with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ytdl:
        return ytdl.sanitize_info(ytdl.extract_info(url, download=False))


def open_stream(info: dict) -> subprocess.Popen:
    # YouTube answers 403 when FFmpeg requests the stream itself,
    # so yt-dlp downloads the audio and pipes it into FFmpeg.
    command = [sys.executable, "-m", "yt_dlp", "--quiet", "--no-playlist"]
    command += ["--format", YTDL_OPTIONS["format"], "--output", "-"]
    # Reusing the video data avoids reading the YouTube page a second time.
    command += ["--load-info-json", "-"]
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    process.stdin.write(json.dumps(info).encode())
    process.stdin.close()
    return process


def prebuffer(source: discord.AudioSource) -> bool:
    # discord.py starts its clock when play() is called. If the audio is not
    # there yet, it then sends the late packets all at once and sounds too fast.
    buffer = deque()
    while len(buffer) < PREBUFFER_PACKETS and (packet := source.read()):
        buffer.append(packet)
    read_next = source.read
    source.read = lambda: buffer.popleft() if buffer else read_next()
    return bool(buffer)


def close_stream(
    downloader: subprocess.Popen | None, source: discord.AudioSource | None
) -> None:
    if downloader:
        downloader.kill()
        downloader.wait()
    if source:
        source.cleanup()
