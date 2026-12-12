#!/usr/bin/env python3
"""
🎵 Atyro Cloud Music — Ultra Advanced Edition v3.0
Single-file production-ready Discord music bot.
Features:
  • YouTube / direct-URL streaming (no full-file download) via yt-dlp + FFmpeg
  • Live-updating Now-Playing embed with animated EQ bars & real-time progress bar
  • SQLite3 persistence (favorites, per-guild settings, playlists, stats)
  • Proper FFmpeg audio filters (Bass Boost, Nightcore, Vaporwave, 8D, Lo-Fi, Treble)
  • Vote skip, DJ role, 24/7 mode, loop (off/track/queue), shuffle, seek, jump, move
  • Paginated queue & history with button UI
  • Lyrics, grab (DM), saved playlists, search with selection menu
  • Prefix + slash hybrid commands, auto-install deps, cross-platform FFmpeg
"""

import os
import sys
import subprocess
import importlib

# ======================================================================
#  STEP 1: AUTO-INSTALL DEPENDENCIES
# ======================================================================

REQUIRED = [
    ("discord",        "discord.py[voice]>=2.4.0"),
    ("nacl",           "PyNaCl>=1.5.0"),
    ("yt_dlp",         "yt-dlp>=2024.10.22"),
    ("dotenv",         "python-dotenv>=1.0.1"),
    ("imageio_ffmpeg", "imageio-ffmpeg>=0.5.1"),
    ("aiohttp",        "aiohttp>=3.10.0"),
]
if sys.version_info >= (3, 13):
    REQUIRED.append(("audioop", "audioop-lts"))

def _ensure_pip():
    try:
        import pip  # noqa: F401
    except ImportError:
        print("📦 pip missing, installing...")
        subprocess.check_call([sys.executable, "-m", "ensurepip", "--upgrade"])

def _install_pkg(spec: str):
    print(f"📥 Installing {spec} ...")
    last_err = None
    for extra in ([], ["--user"]):
        try:
            subprocess.check_call([
                sys.executable, "-m", "pip", "install",
                "--upgrade", "--no-cache-dir",
                "--disable-pip-version-check",
                *extra, spec,
            ])
            return
        except subprocess.CalledProcessError as e:
            last_err = e
            print(f"⚠️  Retry failed for {spec}: {e}")
    raise RuntimeError(f"Failed to install {spec}: {last_err}")

def _check_and_install():
    _ensure_pip()
    installed_any = False
    for mod, spec in REQUIRED:
        try:
            importlib.import_module(mod)
            print(f"✅ {mod} ready")
        except ImportError:
            print(f"⚠️  {mod} missing → installing {spec}")
            _install_pkg(spec)
            installed_any = True
    if installed_any:
        print("\n🔄 Restarting to load new packages...\n")
        os.execv(sys.executable, [sys.executable] + sys.argv)

_check_and_install()

# ======================================================================
#  STEP 2: IMPORTS
# ======================================================================

import asyncio
import random
import time
import shutil
import tempfile
import traceback
import json
import math
import re
import sqlite3
import aiohttp
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Deque, Dict, List, Any, Tuple

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import yt_dlp

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
DEFAULT_PREFIX = os.getenv("DEFAULT_PREFIX", "!")
BOT_OWNER_ID = int(os.getenv("OWNER_ID", "0") or "0")
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")

# ======================================================================
#  STEP 3: AUDIOOP COMPAT
# ======================================================================

try:
    import audioop  # type: ignore
    _HAS_AUDIOOP = True
except ImportError:
    try:
        import audioop_lts as audioop  # type: ignore
        _HAS_AUDIOOP = True
    except ImportError:
        audioop = None
        _HAS_AUDIOOP = False
        print("⚠️  audioop unavailable — software volume scaling disabled.")

# ======================================================================
#  STEP 4: FFMPEG DETECTION
# ======================================================================

_FFMPEG_BIN: Optional[str] = None

def _find_system_ffmpeg() -> Optional[str]:
    env_path = os.getenv("FFMPEG_PATH")
    if env_path and Path(env_path).exists():
        return env_path
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
        "/home/container/.local/bin/ffmpeg",
        "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg", "/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg", "/snap/bin/ffmpeg",
    ]
    for c in candidates:
        if Path(c).exists():
            try:
                r = subprocess.run([c, "-version"], capture_output=True, timeout=5)
                if r.returncode == 0:
                    return c
            except Exception:
                continue
    found = shutil.which("ffmpeg")
    if found:
        try:
            r = subprocess.run([found, "-version"], capture_output=True, timeout=5)
            if r.returncode == 0:
                return found
        except Exception:
            pass
    return None

_FFMPEG_BIN = _find_system_ffmpeg()
if _FFMPEG_BIN:
    print(f"✅ System FFmpeg: {_FFMPEG_BIN}")
else:
    try:
        import imageio_ffmpeg
        _FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
        print(f"✅ imageio-ffmpeg: {_FFMPEG_BIN}")
    except Exception as e:
        print(f"❌ No FFmpeg — audio will fail! ({e})")

if _FFMPEG_BIN:
    os.environ["PATH"] = str(Path(_FFMPEG_BIN).parent) + os.pathsep + os.environ.get("PATH", "")

# ======================================================================
#  CONSTANTS & THEME
# ======================================================================

DISCORD_SAMPLE_RATE = 48000
DISCORD_CHANNELS = 2
DISCORD_SAMPLE_WIDTH = 2
MAX_QUEUE = 1000
MAX_HISTORY = 200
IDLE_DISCONNECT_SECONDS = 120  # disconnect if alone for 2 min (unless 24/7)
NP_UPDATE_INTERVAL = 6         # seconds between NP embed refreshes
PAGE_SIZE = 10

# Spotify-inspired theme
THEME = {
    "playing":  0x1DB954,  # green
    "queued":   0x5865F2,  # blurple
    "paused":   0xFAA61A,  # yellow
    "error":    0xED4245,  # red
    "info":     0x5865F2,
    "skip":     0xEB459E,
    "stop":     0x99AAB5,
    "radio":    0xFF6B6B,
    "filter":   0x9B59B6,
    "success":  0x57F287,
    "warning":  0xFEE75C,
}

# Smoother EQ bar animation frames (pre-rendered)
EQ_FRAMES = [
    "▁▃▅▇█▇▅▃", "▃▅▇█▇▅▃▁", "▅▇█▇▅▃▁▃", "▇█▇▅▃▁▃▅",
    "█▇▅▃▁▃▅▇", "▇▅▃▁▃▅▇█", "▅▃▁▃▅▇█▇", "▃▁▃▅▇█▇▅",
]

def eq_frame_at(t: float) -> str:
    return EQ_FRAMES[int(t * 2.5) % len(EQ_FRAMES)]

def progress_bar(elapsed: float, total: float, length: int = 18) -> str:
    if not total or total <= 0 or total > 86400 * 2:
        return "🔴  **`LIVE  •  `**`━━━━━━━━━━━━━━━━━━`**`●`**"
    ratio = max(0.0, min(1.0, elapsed / total))
    filled = int(length * ratio)
    if filled >= length:
        filled = length - 1
    bar = "━" * filled + "●" + "─" * (length - filled - 1)
    return f"`{bar}`"

def fmt_duration(sec) -> str:
    if sec is None:
        return "🔴 LIVE"
    try:
        sec = int(sec)
        if sec <= 0:
            return "🔴 LIVE"
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    except Exception:
        return "—"

def fmt_short(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"

# ======================================================================
#  FILTER PRESETS (implemented via FFmpeg audio filters)
# ======================================================================

FILTER_PRESETS = {
    "off":       {"label": "Off",          "desc": "No effects",                     "af": ""},
    "bassboost": {"label": "Bass Boost",   "desc": "Punchy low-end (+12 dB @ 80Hz)",  "af": "bass=g=12:f=80:w=0.7"},
    "hardbass":  {"label": "Hard Bass",    "desc": "Heavy bass (+18 dB @ 100Hz)",     "af": "bass=g=18:f=100:w=0.6"},
    "treble":    {"label": "Treble Boost", "desc": "Crisp highs (+9 dB @ 6kHz)",      "af": "treble=g=9:f=6000:w=0.8"},
    "nightcore": {"label": "Nightcore",    "desc": "Faster + higher pitch (1.25x)",   "af": "asetrate=48000*1.25,aresample=48000,bass=g=3"},
    "vaporwave": {"label": "Vaporwave",    "desc": "Slow + dreamy (0.85x)",           "af": "asetrate=48000*0.85,aresample=48000,tremolo=f=0.3:d=0.4"},
    "8d":        {"label": "8D Audio",     "desc": "Rotating surround pan",           "af": "apulsator=hz=0.125:amount=0.9"},
    "lofi":      {"label": "Lo-Fi",        "desc": "Chill / warm / compressed",       "af": "lowpass=f=4000,highpass=f=200,aecho=0.6:0.3:40|60:0.2|0.15,volume=1.1"},
    "earrape":   {"label": "Earrape",      "desc": "⚠️ Loud & distorted",             "af": "volume=3.0,acrusher=level_in=3:level_out=1:bits=8:mode=log"},
    "mono":      {"label": "Mono",         "desc": "Combine to mono",                 "af": "pan=mono|c0=0.5*c0+0.5*c1"},
    "wide":      {"label": "Wide Stereo",  "desc": "Expanded stereo field",           "af": "stereowiden=delay=20:feedback=0.3:crossfeed=0.3:drymix=0.7"},
}

# ======================================================================
#  SQLITE3 PERSISTENCE
# ======================================================================

DB_PATH = Path(".dmb_data.sqlite3")

def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn

def _init_db():
    with _db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS guild_settings (
            guild_id INTEGER PRIMARY KEY,
            prefix TEXT DEFAULT '!',
            dj_role_id INTEGER DEFAULT 0,
            twentyfourseven INTEGER DEFAULT 0,
            voteskip_ratio REAL DEFAULT 0.5,
            max_queue INTEGER DEFAULT 1000,
            default_volume INTEGER DEFAULT 100
        );
        CREATE TABLE IF NOT EXISTS favorites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at REAL DEFAULT (strftime('%s','now')),
            UNIQUE(user_id, name)
        );
        CREATE TABLE IF NOT EXISTS playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            created_at REAL DEFAULT (strftime('%s','now')),
            UNIQUE(user_id, name)
        );
        CREATE TABLE IF NOT EXISTS playlist_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            uploader TEXT DEFAULT '',
            duration INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS stats (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """)
_init_db()

def get_guild_settings(guild_id: int) -> Dict[str, Any]:
    with _db() as c:
        row = c.execute("SELECT * FROM guild_settings WHERE guild_id=?", (guild_id,)).fetchone()
        if not row:
            c.execute(
                "INSERT INTO guild_settings(guild_id,prefix) VALUES(?,?)",
                (guild_id, DEFAULT_PREFIX)
            )
            c.commit()
            row = c.execute("SELECT * FROM guild_settings WHERE guild_id=?", (guild_id,)).fetchone()
        return dict(row)

def set_guild_setting(guild_id: int, key: str, value):
    get_guild_settings(guild_id)  # ensure row exists
    with _db() as c:
        c.execute(f"UPDATE guild_settings SET {key}=? WHERE guild_id=?", (value, guild_id))

def fav_list(user_id: int) -> List[Dict]:
    with _db() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM favorites WHERE user_id=? ORDER BY created_at DESC", (user_id,)
        )]

def fav_add(user_id: int, name: str, url: str, title: str):
    with _db() as c:
        c.execute(
            "INSERT INTO favorites(user_id,name,url,title) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,name) DO UPDATE SET url=excluded.url,title=excluded.title",
            (user_id, name, url, title)
        )

def fav_remove(user_id: int, name: str) -> bool:
    with _db() as c:
        cur = c.execute("DELETE FROM favorites WHERE user_id=? AND lower(name)=lower(?)", (user_id, name))
        return cur.rowcount > 0

def fav_get(user_id: int, name: str) -> Optional[Dict]:
    with _db() as c:
        r = c.execute("SELECT * FROM favorites WHERE user_id=? AND lower(name)=lower(?)", (user_id, name)).fetchone()
        return dict(r) if r else None

# Playlists
def pl_create(user_id: int, name: str) -> int:
    with _db() as c:
        c.execute("INSERT INTO playlists(user_id,name) VALUES(?,?) ON CONFLICT(user_id,name) DO NOTHING", (user_id, name))
        r = c.execute("SELECT id FROM playlists WHERE user_id=? AND name=?", (user_id, name)).fetchone()
        return r["id"]

def pl_delete(user_id: int, name: str) -> bool:
    with _db() as c:
        cur = c.execute("DELETE FROM playlists WHERE user_id=? AND lower(name)=lower(?)", (user_id, name))
        return cur.rowcount > 0

def pl_list(user_id: int) -> List[Dict]:
    with _db() as c:
        rows = c.execute("SELECT * FROM playlists WHERE user_id=? ORDER BY name", (user_id,)).fetchall()
        result = []
        for r in rows:
            cnt = c.execute("SELECT COUNT(*) c FROM playlist_tracks WHERE playlist_id=?", (r["id"],)).fetchone()["c"]
            d = dict(r); d["count"] = cnt
            result.append(d)
        return result

def pl_add(user_id: int, name: str, title: str, url: str, uploader: str, duration: int):
    pid = pl_create(user_id, name)
    with _db() as c:
        c.execute(
            "INSERT INTO playlist_tracks(playlist_id,title,url,uploader,duration) VALUES(?,?,?,?,?)",
            (pid, title, url, uploader, duration or 0)
        )

def pl_tracks(user_id: int, name: str) -> List[Dict]:
    with _db() as c:
        pl = c.execute("SELECT * FROM playlists WHERE user_id=? AND lower(name)=lower(?)", (user_id, name)).fetchone()
        if not pl:
            return []
        return [dict(r) for r in c.execute(
            "SELECT * FROM playlist_tracks WHERE playlist_id=?", (pl["id"],)
        )]

# ======================================================================
#  YT-DLP HELPERS
# ======================================================================

_YTDL_BASE = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "nocheckcertificate": True,
    "default_search": "ytsearch1",
    "source_address": "0.0.0.0",
    "user_agent": USER_AGENT,
    "retries": 5,
    "fragment_retries": 5,
    "concurrent_fragment_downloads": 4,
    "extractor_args": {"youtube": {"player_client": ["android", "web", "ios"]}},
}

# Optional YouTube authentication cookies.
# Upload cookies.txt beside this bot.py, or set YTDLP_COOKIES_FILE
# to the absolute path of your Netscape-format cookies file in Pterodactyl.
_COOKIES_ENV = os.getenv("YTDLP_COOKIES_FILE", "").strip()
_COOKIES_PATH = Path(_COOKIES_ENV).expanduser() if _COOKIES_ENV else Path(__file__).resolve().parent / "cookies.txt"

if _COOKIES_PATH.is_file():
    _YTDL_BASE["cookiefile"] = str(_COOKIES_PATH.resolve())
    print(f"🍪 YouTube cookies enabled: {_COOKIES_PATH.name}")
elif _COOKIES_ENV:
    print(f"⚠️ YTDLP_COOKIES_FILE was set but file was not found: {_COOKIES_PATH}")
else:
    print("ℹ️ No cookies.txt found; YouTube may request authentication.")

@dataclass
class Track:
    title: str
    url: str              # direct stream URL (for ffmpeg), or webpage_url
    duration: Optional[int]
    uploader: str
    thumbnail: Optional[str]
    requester_id: int
    requester_name: str
    webpage_url: str
    is_radio: bool = False
    stream_url: Optional[str] = None  # resolved direct audio URL

def _is_url(s: str) -> bool:
    s = s.strip().lower()
    return s.startswith(("http://", "https://", "spotify:", "soundcloud:"))

def _match_yt_id(url: str) -> Optional[str]:
    m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None

def _extract_source_url(info: dict) -> Optional[str]:
    """Pick the best audio-format direct URL from yt-dlp info."""
    fmts = info.get("formats") or []
    # Prefer audio-only formats, sorted by bitrate
    audio_fmts = [f for f in fmts if f.get("acodec") and f["acodec"] != "none" and (not f.get("vcodec") or f["vcodec"] == "none")]
    if not audio_fmts:
        audio_fmts = [f for f in fmts if f.get("acodec") and f["acodec"] != "none"]
    if not audio_fmts:
        return info.get("url")
    audio_fmts.sort(key=lambda f: f.get("abr") or f.get("tbr") or 0, reverse=True)
    return audio_fmts[0].get("url") or info.get("url")

def _resolve_sync(query: str, rid: int, rname: str, *, is_radio: bool = False) -> Track:
    query = query.strip()
    target = query if _is_url(query) else f"ytsearch1:{query}"
    opts = {
        **_YTDL_BASE,
        "skip_download": True,
        "format": "bestaudio/best",
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(target, download=False)
        except Exception as e:
            raise RuntimeError(f"YouTube lookup failed: {str(e)[:200]}")
    if not info:
        raise RuntimeError("No results found.")
    if "entries" in info:
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise RuntimeError("No results found.")
        info = entries[0]
    return Track(
        title=info.get("title") or "Unknown",
        url=info.get("webpage_url") or query,
        duration=info.get("duration"),
        uploader=info.get("uploader") or info.get("channel") or "",
        thumbnail=(info.get("thumbnails") or [{}])[-1].get("url") if info.get("thumbnails") else info.get("thumbnail"),
        requester_id=rid,
        requester_name=rname,
        webpage_url=info.get("webpage_url") or query,
        is_radio=is_radio,
        stream_url=_extract_source_url(info),
    )

async def resolve_track(query: str, rid: int, rname: str, *, is_radio: bool = False) -> Track:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: _resolve_sync(query, rid, rname, is_radio=is_radio))

def _resolve_playlist_sync(url: str, rid: int, rname: str, limit: int = 100) -> List[Track]:
    opts = {**_YTDL_BASE, "noplaylist": False, "extract_flat": False,
            "skip_download": True, "playlistend": limit,
            "format": "bestaudio/best"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        return []
    entries = info.get("entries") or [info]
    tracks = []
    for e in entries:
        if not e:
            continue
        tracks.append(Track(
            title=e.get("title") or "Unknown",
            url=e.get("webpage_url") or e.get("url") or "",
            duration=e.get("duration"),
            uploader=e.get("uploader") or e.get("channel") or "",
            thumbnail=(e.get("thumbnails") or [{}])[-1].get("url") if e.get("thumbnails") else e.get("thumbnail"),
            requester_id=rid,
            requester_name=rname,
            webpage_url=e.get("webpage_url") or e.get("url") or "",
            stream_url=_extract_source_url(e),
        ))
    return tracks

async def resolve_playlist(url: str, rid: int, rname: str, limit: int = 100) -> List[Track]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _resolve_playlist_sync, url, rid, rname, limit)

def _search_sync(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    opts = {**_YTDL_BASE, "default_search": f"ytsearch{limit}", "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    results = []
    for e in (info.get("entries") or [])[:limit]:
        if not e:
            continue
        results.append({
            "title": e.get("title") or "Unknown",
            "url": e.get("webpage_url") or e.get("url"),
            "duration": e.get("duration"),
            "uploader": e.get("uploader") or "",
            "thumbnail": (e.get("thumbnails") or [{}])[-1].get("url") if e.get("thumbnails") else e.get("thumbnail"),
        })
    return results

async def search_tracks(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _search_sync, query, limit)

async def fetch_lyrics(title: str, artist: str = "", *, player_ref: Optional["MusicPlayer"] = None) -> Optional[str]:
    """Lightweight lyrics lookup via lrclib.net (best-effort)."""
    try:
        if player_ref:
            s = await player_ref._get_aio()
        else:
            s = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        q = f"{title} {artist}".strip()
        url = f"https://lrclib.net/api/search?q={requests_quote(q)}"
        r = await s.get(url)
        if r.status == 200:
            data = await r.json()
            if isinstance(data, list) and data:
                best = max(data, key=lambda x: x.get("score") or 0)
                if best.get("plainLyrics"):
                    return best["plainLyrics"][:3800]
                if best.get("syncedLyrics"):
                    text = re.sub(r"\[\d{2}:\d{2}\.\d+\]", "", best["syncedLyrics"])
                    return text[:3800]
        if not player_ref and not s.closed:
            await s.close()
    except Exception as e:
        print(f"[lyrics] lookup failed: {e}")
    return None

def requests_quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")

# ======================================================================
#  AUDIO SOURCE — Volume-controlled PCM wrapper around FFmpeg
# ======================================================================

class VolumeSource(discord.PCMVolumeTransformer):
    """A PCMVolumeTransformer that exposes elapsed-time tracking."""

    def __init__(self, source, volume: float = 1.0, started_at: float = 0.0):
        super().__init__(source, volume=volume)
        self.started_at = started_at
        self.paused_at: Optional[float] = None
        self.paused_total: float = 0.0

    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        if self.paused_at:
            return self.paused_at - self.started_at - self.paused_total
        return time.time() - self.started_at - self.paused_total

    def pause(self):
        self.paused_at = time.time()

    def resume(self):
        if self.paused_at:
            self.paused_total += time.time() - self.paused_at
            self.paused_at = None

def build_ffmpeg_source(url: str, filter_key: str = "off", seek_sec: int = 0) -> discord.FFmpegPCMAudio:
    """Build a FFmpegPCMAudio that streams directly from URL with optional audio filter."""
    before = []
    if seek_sec and seek_sec > 0:
        before += ["-ss", str(seek_sec)]
    before += ["-reconnect", "1", "-reconnect_streamed", "1",
               "-reconnect_delay_max", "5", "-analyzeduration", "0", "-probesize", "4096"]
    af = FILTER_PRESETS.get(filter_key, {}).get("af", "")
    opts = {
        "before_options": " ".join(before),
        "options": f'-vn -b:a 192k -ac 2 -ar 48000 -af "{af}"' if af else "-vn -b:a 192k -ac 2 -ar 48000",
        "executable": _FFMPEG_BIN,
    }
    return discord.FFmpegPCMAudio(url, **opts)

# ======================================================================
#  PLAYER STATE
# ======================================================================

@dataclass
class GuildState:
    queue: Deque[Track] = field(default_factory=deque)
    history: Deque[Track] = field(default_factory=deque)
    current: Optional[Track] = None
    voice: Optional[discord.VoiceClient] = None
    task: Optional[asyncio.Task] = None
    volume: float = 1.0
    loop_mode: str = "off"
    now_playing_msg: Optional[discord.Message] = None
    source: Optional[VolumeSource] = None
    skip_requested: bool = False
    started_at: Optional[float] = None
    np_task: Optional[asyncio.Task] = None
    autoplay: bool = False
    filter: str = "off"
    last_channel: Optional[discord.abc.Messageable] = None
    last_text_channel: Optional[discord.TextChannel] = None
    votes: set = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    twentyfourseven: bool = False
    dj_role_id: int = 0
    idle_since: Optional[float] = None

    def push_history(self, t: Track):
        self.history.append(t)
        while len(self.history) > MAX_HISTORY:
            self.history.popleft()

    def elapsed(self) -> float:
        if self.source:
            return self.source.elapsed()
        if self.started_at:
            return time.time() - self.started_at
        return 0.0

    def is_dj(self, member: discord.Member) -> bool:
        if member.guild_permissions.manage_guild or member.id == BOT_OWNER_ID:
            return True
        if self.dj_role_id:
            return any(r.id == self.dj_role_id for r in member.roles)
        return True  # no DJ role set → everyone is DJ

# ======================================================================
#  MUSIC PLAYER
# ======================================================================

class MusicPlayer:
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.states: Dict[int, GuildState] = {}
        self._aio: Optional[aiohttp.ClientSession] = None

    async def _get_aio(self) -> aiohttp.ClientSession:
        if self._aio is None or self._aio.closed:
            self._aio = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15)
            )
        return self._aio

    async def close(self):
        if self._aio and not self._aio.closed:
            await self._aio.close()
            self._aio = None

    def state(self, guild: discord.Guild) -> GuildState:
        if guild.id not in self.states:
            self.states[guild.id] = GuildState()
            s = get_guild_settings(guild.id)
            self.states[guild.id].volume = max(0.0, min(2.0, (s.get("default_volume") or 100) / 100))
            self.states[guild.id].dj_role_id = s.get("dj_role_id") or 0
            self.states[guild.id].twentyfourseven = bool(s.get("twentyfourseven"))
        return self.states[guild.id]

    async def _ensure_voice(self, guild: discord.Guild, channel: discord.VoiceChannel) -> discord.VoiceClient:
        st = self.state(guild)
        vc = guild.voice_client
        if vc and vc.is_connected():
            if vc.channel and vc.channel.id != channel.id:
                await vc.move_to(channel)
                await asyncio.sleep(0.6)
            st.voice = vc
            return vc
        if vc:
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass
            await asyncio.sleep(0.4)
        try:
            vc = await channel.connect(self_deaf=True, timeout=30.0, reconnect=True)
        except Exception as e:
            raise RuntimeError(f"Voice connect failed: {e}")
        await asyncio.sleep(1.0)
        if not vc.is_connected():
            raise RuntimeError("Voice dropped instantly — check UDP/FFmpeg/PyNaCl.")
        st.voice = vc
        st.idle_since = None
        return vc

    async def enqueue(self, guild, voice_channel, text_channel, track: Track) -> int:
        st = self.state(guild)
        settings = get_guild_settings(guild.id)
        if len(st.queue) >= (settings.get("max_queue") or MAX_QUEUE):
            raise RuntimeError("Queue is full.")
        st.queue.append(track)
        st.last_text_channel = text_channel
        st.last_channel = voice_channel
        if not st.task or st.task.done():
            st.task = asyncio.create_task(self._runner(guild, text_channel))
        return len(st.queue)

    async def _runner(self, guild, text_channel):
        st = self.state(guild)
        try:
            while st.queue or (st.loop_mode == "track" and st.current) or st.autoplay:
                if st.skip_requested:
                    st.skip_requested = False

                if st.loop_mode == "track" and st.current and not st.skip_requested:
                    track = st.current
                else:
                    if not st.queue:
                        if st.autoplay and st.current:
                            try:
                                new_tracks = await self._fetch_radio(st.current)
                                for t in new_tracks:
                                    st.queue.append(t)
                            except Exception as e:
                                print(f"[autoplay] err: {e}")
                        if not st.queue:
                            break
                    track = st.queue.popleft()
                    st.current = track

                st.skip_requested = False
                st.votes.clear()
                st.started_at = time.time()

                vc = guild.voice_client
                if not vc or not vc.is_connected():
                    target_ch = st.voice.channel if st.voice and st.voice.channel else st.last_channel
                    if not target_ch:
                        break
                    try:
                        vc = await self._ensure_voice(guild, target_ch)
                    except Exception as e:
                        print(f"[runner] reconnect failed: {e}")
                        break

                try:
                    await self._play(guild, vc, text_channel, track)
                except Exception as e:
                    traceback.print_exc()
                    try:
                        await text_channel.send(embed=err_embed(f"Playback error: `{e}`"))
                    except Exception:
                        pass

                if st.loop_mode == "queue" and track:
                    st.queue.append(track)
                if st.loop_mode != "track":
                    if track:
                        st.push_history(track)
                    st.current = None

            # Idle / 24/7 handling
            vc = guild.voice_client
            if vc and vc.is_connected() and not st.twentyfourseven:
                st.idle_since = time.time()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            traceback.print_exc()
            try:
                await text_channel.send(embed=err_embed(f"Player error: `{e}`"))
            except Exception:
                pass

    async def _fetch_radio(self, seed: Track, count: int = 6) -> List[Track]:
        """Fetch a mix/radio list from a seed track."""
        try:
            vid = _match_yt_id(seed.webpage_url)
            if not vid:
                return []
            mix_url = f"https://www.youtube.com/watch?v={vid}&list=RD{vid}"
            tracks = await resolve_playlist(mix_url, seed.requester_id, seed.requester_name, limit=count + 5)
            random.shuffle(tracks)
            out = []
            for t in tracks:
                tid = _match_yt_id(t.webpage_url)
                if tid and tid == vid:
                    continue
                if t.title and t.duration:
                    out.append(t)
                if len(out) >= count:
                    break
            for t in out:
                t.is_radio = True
            return out
        except Exception as e:
            print(f"[radio] err: {e}")
            return []

    async def _resolve_stream(self, track: Track) -> str:
        """Resolve a fresh direct-stream URL (they expire ~6h)."""
        if track.stream_url:
            return track.stream_url
        fresh = await resolve_track(track.webpage_url, track.requester_id, track.requester_name)
        track.stream_url = fresh.stream_url or fresh.webpage_url
        return track.stream_url

    async def _play(self, guild, vc, text_channel, track: Track):
        st = self.state(guild)
        url = await self._resolve_stream(track)
        try:
            raw = build_ffmpeg_source(url, st.filter, 0)
        except Exception as e:
            raise RuntimeError(f"FFmpeg build failed: {e}")

        source = VolumeSource(raw, volume=st.volume, started_at=time.time())
        st.source = source

        if vc.is_playing() or vc.is_paused():
            vc.stop()
            await asyncio.sleep(0.2)

        finished = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _after(err):
            if err:
                print(f"[playback err] {err}")
            loop.call_soon_threadsafe(finished.set)

        try:
            vc.play(source, after=_after)
        except discord.ClientException as e:
            raise RuntimeError(f"Voice play failed: {e}")

        st.now_playing_msg = await text_channel.send(embed=now_playing_embed(track, st, live=True))
        if st.np_task and not st.np_task.done():
            st.np_task.cancel()
        st.np_task = asyncio.create_task(self._np_updater(guild, track))

        await finished.wait()
        if st.np_task and not st.np_task.done():
            st.np_task.cancel()
        # Final NP update: mark finished
        try:
            if st.now_playing_msg:
                await st.now_playing_msg.edit(embed=now_playing_embed(track, st, live=False), view=None)
        except Exception:
            pass
        try:
            source.cleanup()
        except Exception:
            pass
        st.source = None

    async def _np_updater(self, guild, track: Track):
        """Live-update the Now Playing embed every few seconds."""
        st = self.state(guild)
        try:
            while st.current is track and st.now_playing_msg:
                await asyncio.sleep(NP_UPDATE_INTERVAL)
                try:
                    await st.now_playing_msg.edit(embed=now_playing_embed(track, st, live=True))
                except discord.NotFound:
                    break
                except Exception as e:
                    if "rate limited" in str(e).lower() or "429" in str(e):
                        await asyncio.sleep(5)
        except asyncio.CancelledError:
            pass
        except Exception:
            traceback.print_exc()

    async def pause(self, guild) -> bool:
        st = self.state(guild)
        vc = guild.voice_client
        if vc and vc.is_playing():
            vc.pause()
            if st.source:
                st.source.pause()
            return True
        return False

    async def resume(self, guild) -> bool:
        st = self.state(guild)
        vc = guild.voice_client
        if vc and vc.is_paused():
            vc.resume()
            if st.source:
                st.source.resume()
            return True
        return False

    async def skip(self, guild) -> bool:
        st = self.state(guild)
        st.skip_requested = True
        vc = guild.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            return True
        return False

    async def stop(self, guild, disconnect: bool = True) -> bool:
        st = self.state(guild)
        st.queue.clear()
        st.current = None
        st.skip_requested = True
        st.autoplay = False
        if st.np_task and not st.np_task.done():
            st.np_task.cancel()
        vc = guild.voice_client
        if vc:
            try:
                vc.stop()
                if disconnect:
                    await vc.disconnect(force=True)
            except Exception:
                pass
        if disconnect:
            st.voice = None
        return True

    async def set_volume(self, guild, vol: float):
        st = self.state(guild)
        st.volume = max(0.0, min(2.0, vol))
        if st.source:
            st.source.volume = st.volume

    async def seek(self, guild, seconds: int) -> bool:
        """Restart playback from position by reconnecting stream at -ss."""
        st = self.state(guild)
        if not st.current or not st.voice:
            return False
        track = st.current
        # Restart stream at position
        url = await self._resolve_stream(track)
        try:
            raw = build_ffmpeg_source(url, st.filter, seek_sec=max(0, seconds))
            new_source = VolumeSource(raw, volume=st.volume, started_at=time.time() - seconds)
            st.source = new_source
            vc = guild.voice_client
            if vc and (vc.is_playing() or vc.is_paused()):
                vc.stop()
                await asyncio.sleep(0.2)
            finished = asyncio.Event()
            loop = asyncio.get_running_loop()
            def _after(err):
                loop.call_soon_threadsafe(finished.set)
            vc.play(new_source, after=_after)
            return True
        except Exception:
            traceback.print_exc()
            return False

# ======================================================================
#  EMBEDS
# ======================================================================

def _embed(title: str, desc: str, color: int, *, thumb: Optional[str] = None,
           author: Optional[Tuple[str, Optional[str]]] = None,
           footer: Optional[str] = None) -> discord.Embed:
    e = discord.Embed(title=title, description=desc, color=color)
    if thumb:
        e.set_thumbnail(url=thumb)
    if author:
        e.set_author(name=author[0], icon_url=author[1])
    if footer:
        e.set_footer(text=footer)
    else:
        e.set_footer(text="🎧 Atyro Cloud Music • Ultra v3.0", icon_url=None)
    e.timestamp = discord.utils.utcnow()
    return e

def now_playing_embed(track: Track, st: GuildState, live: bool = True) -> discord.Embed:
    elapsed = st.elapsed()
    total = track.duration or 0
    bar = progress_bar(elapsed, total)
    ts_now = fmt_duration(int(elapsed)) if total else "🔴 LIVE"
    ts_tot = fmt_duration(total) if total else "∞"

    if live:
        eq = eq_frame_at(time.time())
        title = f"{eq}  Now Playing"
        color = THEME["playing"]
    else:
        title = "✅ Finished"
        color = THEME["stop"]
    if track.is_radio:
        title = f"📻 {title.replace('📻 ','').lstrip()}"
        color = THEME["radio"]

    desc_lines = [
        f"### **[{track.title}]({track.webpage_url})**",
        f"{bar}",
        f"**`{ts_now}`**  /  **`{ts_tot}`**  " + ("• :red_circle: **LIVE**" if not total else ""),
    ]
    e = discord.Embed(title=title, description="\n".join(desc_lines), color=color)
    if track.thumbnail:
        e.set_thumbnail(url=track.thumbnail)
    e.add_field(name="🎤 Artist", value=f"`{fmt_short(track.uploader or 'Unknown',48)}`", inline=True)
    e.add_field(name="👤 Requested by", value=f"**{track.requester_name}**", inline=True)
    loop_icon = {"off": "➡️", "track": "🔂", "queue": "🔁"}[st.loop_mode]
    e.add_field(name=f"{loop_icon} Loop", value=f"`{st.loop_mode}`", inline=True)
    e.add_field(name="🔊 Volume", value=f"`{int(st.volume*100)}%`", inline=True)
    filt = FILTER_PRESETS.get(st.filter, FILTER_PRESETS["off"])
    e.add_field(name="🎛️ Filter", value=f"`{filt['label']}`", inline=True)
    e.add_field(name="📜 Queue", value=f"`{len(st.queue)}` tracks", inline=True)
    if st.autoplay:
        e.add_field(name="🎲 Autoplay", value="`ON` 🟢", inline=True)
    e.set_footer(text="🎧 Atyro Cloud Music • Live NP updates" if live else "🎧 Track ended")
    return e

def queued_embed(track: Track, pos: int, plural: int = 1) -> discord.Embed:
    desc = f"**[{fmt_short(track.title,80)}]({track.webpage_url})**"
    if plural > 1:
        desc = f"Added **{plural}** tracks — first:\n" + desc
    e = _embed("➕ Added to Queue", desc, THEME["queued"], thumb=track.thumbnail)
    e.add_field(name="📍 Position", value=f"`#{pos}`", inline=True)
    e.add_field(name="⏱️ Duration", value=f"`{fmt_duration(track.duration)}`", inline=True)
    e.add_field(name="👤 By", value=f"**{track.requester_name}**", inline=True)
    return e

def err_embed(msg: str) -> discord.Embed:
    return _embed("❌ Error", msg, THEME["error"])

def info_embed(title: str, desc: str, color_key: str = "info") -> discord.Embed:
    return _embed(title, desc, THEME.get(color_key, THEME["info"]))

def queue_embed(st: GuildState, page: int = 0) -> discord.Embed:
    items = list(st.queue)
    per_page = PAGE_SIZE
    pages = max(1, math.ceil(len(items) / per_page)) if items else 1
    page = max(0, min(page, pages - 1))
    chunk = items[page * per_page:(page + 1) * per_page]
    total_dur = (st.current.duration or 0) if st.current else 0
    total_dur += sum((t.duration or 0) for t in st.queue)

    e = _embed("📜 Music Queue", "", THEME["info"])
    if st.current:
        e.add_field(
            name=f"{eq_frame_at(time.time())}  Now Playing",
            value=f"**[{fmt_short(st.current.title,70)}]({st.current.webpage_url})** `[{fmt_duration(st.current.duration)}]`",
            inline=False,
        )
    if not chunk:
        e.add_field(name="⏭️ Up Next", value="*Queue is empty — use `/play`!*", inline=False)
    else:
        lines = []
        for i, t in enumerate(chunk, start=page * per_page + 1):
            lines.append(f"`{i:>3}.` **{fmt_short(t.title,55)}** `[{fmt_duration(t.duration)}]`  — *{t.requester_name}*")
        e.add_field(name=f"⏭️ Up Next  (page {page+1}/{pages})", value="\n".join(lines), inline=False)
    e.set_footer(text=f"🎵 {len(st.queue)+(1 if st.current else 0)} total • ⏱️ {fmt_duration(total_dur)} • Page {page+1}/{pages}")
    return e

def history_embed(st: GuildState, page: int = 0) -> discord.Embed:
    items = list(reversed(list(st.history)))
    per_page = PAGE_SIZE
    pages = max(1, math.ceil(len(items) / per_page)) if items else 1
    page = max(0, min(page, pages - 1))
    chunk = items[page * per_page:(page + 1) * per_page]
    e = _embed("🕘 Recently Played", "", THEME["info"])
    if not chunk:
        e.description = "*Nothing played yet.*"
    else:
        lines = []
        for i, t in enumerate(chunk, start=page * per_page + 1):
            lines.append(f"`{i:>3}.` **{fmt_short(t.title,55)}** `[{fmt_duration(t.duration)}]`")
        e.description = "\n".join(lines)
    e.set_footer(text=f"Page {page+1}/{pages}")
    return e

# ======================================================================
#  PAGINATION VIEW
# ======================================================================

class Paginator(discord.ui.View):
    def __init__(self, st: GuildState, mode: str, user_id: int):
        super().__init__(timeout=120)
        self.st = st
        self.mode = mode  # "queue" or "history"
        self.user_id = user_id
        self.page = 0
        self._update()

    def _total_pages(self) -> int:
        items = list(self.st.queue) if self.mode == "queue" else list(reversed(list(self.st.history)))
        pages = max(1, math.ceil(len(items) / PAGE_SIZE)) if items else 1
        return pages

    def _update(self):
        total = self._total_pages()
        self.prev_btn.disabled = (self.page <= 0)
        self.next_btn.disabled = (self.page >= total - 1)
        self.page_label.label = f"{self.page+1}/{total}"

    async def _refresh(self, interaction: discord.Interaction):
        if self.mode == "queue":
            e = queue_embed(self.st, self.page)
        else:
            e = history_embed(self.st, self.page)
        self._update()
        await interaction.response.edit_message(embed=e, view=self)

    @discord.ui.button(emoji="⏮️", style=discord.ButtonStyle.secondary)
    async def first_btn(self, interaction: discord.Interaction, btn):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your UI.", ephemeral=True)
        self.page = 0; await self._refresh(interaction)

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, btn):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your UI.", ephemeral=True)
        self.page = max(0, self.page - 1); await self._refresh(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.primary, disabled=True)
    async def page_label(self, interaction: discord.Interaction, btn):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, btn):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your UI.", ephemeral=True)
        self.page = min(self._total_pages() - 1, self.page + 1); await self._refresh(interaction)

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def last_btn(self, interaction: discord.Interaction, btn):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your UI.", ephemeral=True)
        self.page = self._total_pages() - 1; await self._refresh(interaction)

# ======================================================================
#  SEARCH VIEW
# ======================================================================

class SearchView(discord.ui.View):
    def __init__(self, results, user_id, guild, channel):
        super().__init__(timeout=120)
        self.results = results
        self.user_id = user_id
        self.guild = guild
        self.channel = channel
        self.message = None

        sel = discord.ui.Select(
            placeholder="🎯 Choose a track…",
            min_values=1, max_values=1,
            options=[
                discord.SelectOption(
                    label=fmt_short(r["title"], 90),
                    description=f"{fmt_short(r['uploader'] or 'Unknown',40)} • {fmt_duration(r['duration'])}",
                    value=str(i),
                    emoji=f"{i+1}\uFE0F\u20E3" if i < 10 else "🎵",
                ) for i, r in enumerate(results)
            ],
        )
        sel.callback = self._on_select
        self.add_item(sel)

    async def _on_select(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your search.", ephemeral=True)
        idx = int(interaction.data["values"][0])
        r = self.results[idx]
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("Join a voice channel first.", ephemeral=True)
        await interaction.response.defer()
        try:
            track = await resolve_track(r["url"], interaction.user.id, interaction.user.display_name)
            vc_user = interaction.user.voice.channel
            await player._ensure_voice(self.guild, vc_user)
            pos = await player.enqueue(self.guild, vc_user, self.channel, track)
            await interaction.followup.send(embed=queued_embed(track, pos))
            for c in self.children:
                c.disabled = True
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
            self.stop()
        except Exception as e:
            await interaction.followup.send(embed=err_embed(str(e)))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, btn):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Not your search.", ephemeral=True)
        for c in self.children:
            c.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

# ======================================================================
#  BOT
# ======================================================================

def _get_prefix(bot, msg):
    if not msg.guild:
        return commands.when_mentioned_or(DEFAULT_PREFIX)(bot, msg)
    s = get_guild_settings(msg.guild.id)
    return commands.when_mentioned_or(s.get("prefix") or DEFAULT_PREFIX)(bot, msg)

class MusicBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=_get_prefix, intents=intents, help_command=None,
                         description="Atyro Cloud Music — Ultra v3.0")
        self.launch_at = time.time()

    async def setup_hook(self):
        # Only global sync once; per-guild sync on the fly
        try:
            await self.tree.sync()
            print("[sync] Global slash commands synced.")
        except Exception as e:
            print(f"[sync] warn: {e}")

intents = discord.Intents.default()
intents.voice_states = True
intents.guilds = True
intents.message_content = True
intents.members = True

bot = MusicBot()
player = MusicPlayer(bot)

# ======================================================================
#  EVENTS
# ======================================================================

@bot.event
async def on_ready():
    print("=" * 60)
    print(f"✅ Logged in as {bot.user} (ID: {bot.user.id})")
    print(f"🎵 Guilds: {len(bot.guilds)}")
    print("=" * 60)
    bot.loop.create_task(_presence_loop())
    bot.loop.create_task(_idle_monitor())

@bot.event
async def on_close():
    await player.close()

async def _presence_loop():
    await bot.wait_until_ready()
    phrases = [
        lambda: f"/play | {len(bot.guilds)} servers 🎶",
        lambda: "/radio 📻 for endless music",
        lambda: "/help for commands 🎧",
        lambda: f"{sum(len(player.state(g).queue) for g in bot.guilds)} tracks queued 📜",
        lambda: f"{sum(1 for g in bot.guilds if g.voice_client and g.voice_client.is_playing())} live VCs 🔊",
    ]
    i = 0
    while not bot.is_closed():
        try:
            await bot.change_presence(
                activity=discord.Activity(type=discord.ActivityType.listening, name=phrases[i % len(phrases)]()),
                status=discord.Status.online,
            )
        except Exception:
            pass
        i += 1
        await asyncio.sleep(20)

async def _idle_monitor():
    """Disconnect from VCs where bot is alone for too long (unless 24/7)."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        await asyncio.sleep(15)
        for vc in list(bot.voice_clients):
            try:
                if not vc or not vc.is_connected():
                    continue
                st = player.state(vc.guild)
                humans = [m for m in vc.channel.members if not m.bot]
                if not humans and not st.twentyfourseven:
                    if st.idle_since is None:
                        st.idle_since = time.time()
                    elif time.time() - st.idle_since > IDLE_DISCONNECT_SECONDS:
                        await player.stop(vc.guild, disconnect=True)
                        try:
                            if st.last_text_channel:
                                await st.last_text_channel.send(
                                    embed=info_embed("👋 Left VC", "I was alone — disconnecting.", "stop")
                                )
                        except Exception:
                            pass
                else:
                    st.idle_since = None
            except Exception:
                traceback.print_exc()

@bot.event
async def on_voice_state_update(member, before, after):
    if member.id == bot.user.id:
        if before.channel and not after.channel:
            st = player.state(before.channel.guild)
            st.voice = None
            st.idle_since = time.time()

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingPermissions):
        return await ctx.send(embed=err_embed(f"Missing permissions: `{error}`"), delete_after=10)
    traceback.print_exception(type(error), error, error.__traceback__)
    try:
        await ctx.send(embed=err_embed(f"`{type(error).__name__}: {str(error)[:200]}`"), delete_after=15)
    except Exception:
        pass

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    print("\n" + "=" * 70)
    traceback.print_exception(type(error), error, error.__traceback__)
    print("=" * 70 + "\n")
    orig = getattr(error, "original", error)
    msg = f"`{type(orig).__name__}: {str(orig)[:200]}`"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=err_embed(msg), ephemeral=True)
        else:
            await interaction.response.send_message(embed=err_embed(msg), ephemeral=True)
    except Exception:
        pass

# ======================================================================
#  COMMAND HELPERS
# ======================================================================

def _user_voice(interaction: discord.Interaction) -> Optional[discord.VoiceChannel]:
    if not interaction.user.voice or not interaction.user.voice.channel:
        return None
    return interaction.user.voice.channel

def _same_voice(interaction: discord.Interaction) -> bool:
    vc = interaction.guild.voice_client
    if not vc or not vc.channel:
        return True
    u = interaction.user.voice.channel if interaction.user.voice else None
    return u == vc.channel

async def _ensure_dj(interaction: discord.Interaction) -> bool:
    st = player.state(interaction.guild)
    if st.is_dj(interaction.user):
        return True
    await interaction.response.send_message(
        embed=err_embed("You need the DJ role or Manage Server permission."), ephemeral=True
    )
    return False

def _reply(interaction, embed, **kw):
    if interaction.response.is_done():
        return interaction.followup.send(embed=embed, **kw)
    return interaction.response.send_message(embed=embed, **kw)

# ======================================================================
#  SLASH COMMANDS
# ======================================================================

@bot.tree.command(name="play", description="🎵 Play a song, playlist, or search query")
@app_commands.describe(query="Song name or URL (YouTube/Spotify/SoundCloud)")
async def play(interaction: discord.Interaction, query: str):
    await interaction.response.defer()
    vc_user = _user_voice(interaction)
    if not vc_user:
        return await interaction.edit_original_response(embed=err_embed("Join a voice channel first."))
    try:
        if _is_url(query) and ("list=" in query or "/playlist/" in query or "playlist?" in query):
            tracks = await resolve_playlist(query, interaction.user.id, interaction.user.display_name, 200)
            if not tracks:
                raise RuntimeError("Playlist empty or unreadable.")
            await player._ensure_voice(interaction.guild, vc_user)
            n = 0
            for t in tracks:
                try:
                    await player.enqueue(interaction.guild, vc_user, interaction.channel, t)
                    n += 1
                except Exception:
                    pass
            await interaction.edit_original_response(
                embed=info_embed("📋 Playlist Queued", f"Added **{n}** tracks to the queue.", "queued")
            )
            return
        track = await resolve_track(query, interaction.user.id, interaction.user.display_name)
        await player._ensure_voice(interaction.guild, vc_user)
        pos = await player.enqueue(interaction.guild, vc_user, interaction.channel, track)
        await interaction.edit_original_response(embed=queued_embed(track, pos))
    except Exception as e:
        traceback.print_exc()
        await interaction.edit_original_response(embed=err_embed(str(e)))

@bot.tree.command(name="search", description="🔍 Search YouTube and pick from results")
@app_commands.describe(query="Search query")
async def search_cmd(interaction: discord.Interaction, query: str):
    await interaction.response.defer()
    try:
        results = await search_tracks(query, 10)
    except Exception as e:
        return await interaction.edit_original_response(embed=err_embed(str(e)))
    if not results:
        return await interaction.edit_original_response(embed=err_embed("No results found."))
    e = info_embed("🔍 Search Results", f"Query: **{query[:120]}**\nPick a track below 👇")
    view = SearchView(results, interaction.user.id, interaction.guild, interaction.channel)
    msg = await interaction.edit_original_response(embed=e, view=view)
    try:
        view.message = await interaction.original_response()
    except Exception:
        view.message = msg

@bot.tree.command(name="pause", description="⏸️ Pause playback")
async def pause_cmd(interaction: discord.Interaction):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    ok = await player.pause(interaction.guild)
    await _reply(interaction, info_embed("⏸️ Paused", "Playback paused.", "paused") if ok else err_embed("Nothing playing."))

@bot.tree.command(name="resume", description="▶️ Resume playback")
async def resume_cmd(interaction: discord.Interaction):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    ok = await player.resume(interaction.guild)
    await _reply(interaction, info_embed("▶️ Resumed", "Back to the music!", "playing") if ok else err_embed("Nothing paused."))

@bot.tree.command(name="skip", description="⏭️ Skip the current track (or vote-skip)")
async def skip_cmd(interaction: discord.Interaction):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."))
    if st.is_dj(interaction.user):
        ok = await player.skip(interaction.guild)
        return await _reply(interaction, info_embed("⏭️ Skipped", "DJ skipped the track.", "skip") if ok else err_embed("Nothing to skip."))
    # Vote skip
    st.votes.add(interaction.user.id)
    vc = interaction.guild.voice_client
    listeners = [m for m in vc.channel.members if not m.bot] if vc and vc.channel else [interaction.user]
    needed = max(1, math.ceil(len(listeners) * (get_guild_settings(interaction.guild.id).get("voteskip_ratio") or 0.5)))
    if len(st.votes) >= needed:
        await player.skip(interaction.guild)
        await _reply(interaction, info_embed("⏭️ Vote Skip Passed", f"`{len(st.votes)}/{needed}` votes — skipping!", "skip"))
    else:
        await _reply(interaction, info_embed("🗳️ Vote Skip", f"`{len(st.votes)}/{needed}` votes needed to skip."))

@bot.tree.command(name="stop", description="⏹️ Stop playback and clear queue")
async def stop_cmd(interaction: discord.Interaction):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    if not await _ensure_dj(interaction):
        return
    await player.stop(interaction.guild, disconnect=False)
    await _reply(interaction, info_embed("⏹️ Stopped", "Queue cleared. Still in VC — use `/leave` to disconnect.", "stop"))

@bot.tree.command(name="leave", description="📤 Disconnect bot from voice")
async def leave_cmd(interaction: discord.Interaction):
    await player.stop(interaction.guild, disconnect=True)
    await _reply(interaction, info_embed("📤 Left", "Disconnected from voice.", "stop"))

@bot.tree.command(name="join", description="📥 Make bot join your voice channel")
async def join_cmd(interaction: discord.Interaction):
    ch = _user_voice(interaction)
    if not ch:
        return await _reply(interaction, err_embed("Join a voice channel first."), ephemeral=True)
    try:
        await player._ensure_voice(interaction.guild, ch)
        await _reply(interaction, info_embed("📥 Joined", f"Connected to {ch.mention}", "success"))
    except Exception as e:
        await _reply(interaction, err_embed(str(e)), ephemeral=True)

@bot.tree.command(name="queue", description="📜 Show the queue (paginated)")
async def queue_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    view = Paginator(st, "queue", interaction.user.id)
    await _reply(interaction, queue_embed(st, 0), view=view)

@bot.tree.command(name="history", description="🕘 Show recently played tracks")
async def history_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    view = Paginator(st, "history", interaction.user.id)
    await _reply(interaction, history_embed(st, 0), view=view)

@bot.tree.command(name="nowplaying", description="🎶 Show the currently playing track")
async def np_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."), ephemeral=True)
    await _reply(interaction, now_playing_embed(st.current, st, live=True))

@bot.tree.command(name="volume", description="🔊 Set volume (0–200%)")
@app_commands.describe(percent="Volume in percent (0-200)")
async def volume_cmd(interaction: discord.Interaction, percent: app_commands.Range[int, 0, 200]):
    await player.set_volume(interaction.guild, percent / 100)
    await _reply(interaction, info_embed("🔊 Volume", f"Set to **{percent}%**", "success"))

@bot.tree.command(name="loop", description="🔁 Set loop mode")
@app_commands.choices(mode=[
    app_commands.Choice(name="Off — no loop", value="off"),
    app_commands.Choice(name="Track — repeat current", value="track"),
    app_commands.Choice(name="Queue — repeat all", value="queue"),
])
async def loop_cmd(interaction: discord.Interaction, mode: app_commands.Choice[str]):
    st = player.state(interaction.guild)
    st.loop_mode = mode.value
    icon = {"off": "➡️", "track": "🔂", "queue": "🔁"}[mode.value]
    await _reply(interaction, info_embed(f"{icon} Loop", f"Loop mode: **{mode.value}**"))

@bot.tree.command(name="shuffle", description="🔀 Shuffle the queue")
async def shuffle_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    if not st.queue:
        return await _reply(interaction, err_embed("Queue is empty."), ephemeral=True)
    items = list(st.queue); random.shuffle(items)
    st.queue.clear(); st.queue.extend(items)
    await _reply(interaction, info_embed("🔀 Shuffled", f"Shuffled **{len(items)}** tracks."))

@bot.tree.command(name="seek", description="⏩ Seek to a specific position (seconds)")
@app_commands.describe(seconds="Position in seconds")
async def seek_cmd(interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 86400]):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    ok = await player.seek(interaction.guild, seconds)
    await _reply(interaction, info_embed("⏩ Seeked", f"Jumped to **{fmt_duration(seconds)}**", "success") if ok else err_embed("Cannot seek."))

@bot.tree.command(name="forward", description="⏩ Fast-forward by N seconds")
@app_commands.describe(seconds="Seconds to skip forward")
async def forward_cmd(interaction: discord.Interaction, seconds: app_commands.Range[int, 1, 3600] = 10):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."))
    cur = int(st.elapsed())
    await player.seek(interaction.guild, cur + seconds)
    await _reply(interaction, info_embed("⏩ Forward", f"Jumped ahead **{seconds}s** → `{fmt_duration(cur+seconds)}`", "success"))

@bot.tree.command(name="rewind", description="⏪ Rewind by N seconds")
@app_commands.describe(seconds="Seconds to rewind")
async def rewind_cmd(interaction: discord.Interaction, seconds: app_commands.Range[int, 1, 3600] = 10):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."))
    cur = int(st.elapsed())
    await player.seek(interaction.guild, max(0, cur - seconds))
    await _reply(interaction, info_embed("⏪ Rewind", f"Rewound **{seconds}s** → `{fmt_duration(max(0,cur-seconds))}`", "success"))

@bot.tree.command(name="replay", description="🔁 Replay current track from start")
async def replay_cmd(interaction: discord.Interaction):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."), ephemeral=True)
    await player.seek(interaction.guild, 0)
    await _reply(interaction, info_embed("🔁 Replay", f"Restarted **{fmt_short(st.current.title,60)}**"))

@bot.tree.command(name="jump", description="⏭️ Jump to a specific queue position")
@app_commands.describe(position="Queue position (1-based)")
async def jump_cmd(interaction: discord.Interaction, position: app_commands.Range[int, 1, MAX_QUEUE]):
    if not _same_voice(interaction):
        return await _reply(interaction, err_embed("Join the same voice channel."), ephemeral=True)
    st = player.state(interaction.guild)
    if position > len(st.queue):
        return await _reply(interaction, err_embed("Invalid position."), ephemeral=True)
    items = list(st.queue)
    target = items[position - 1]
    st.queue.clear()
    st.queue.extend([target] + items[:position-1] + items[position:])
    await player.skip(interaction.guild)
    await _reply(interaction, info_embed("⏭️ Jump", f"Jumping to **{fmt_short(target.title,60)}**"))

@bot.tree.command(name="remove", description="🗑️ Remove a track from queue")
@app_commands.describe(position="Queue position (1-based)")
async def remove_cmd(interaction: discord.Interaction, position: app_commands.Range[int, 1, MAX_QUEUE]):
    st = player.state(interaction.guild)
    if position > len(st.queue):
        return await _reply(interaction, err_embed("Invalid position."), ephemeral=True)
    items = list(st.queue)
    removed = items.pop(position - 1)
    st.queue.clear(); st.queue.extend(items)
    await _reply(interaction, info_embed("🗑️ Removed", f"Removed **{fmt_short(removed.title,60)}**"))

@bot.tree.command(name="move", description="↔️ Move a track to a new position")
@app_commands.describe(fr="From position", to="To position")
async def move_cmd(interaction: discord.Interaction, fr: int, to: int):
    st = player.state(interaction.guild)
    if fr < 1 or to < 1 or fr > len(st.queue) or to > len(st.queue):
        return await _reply(interaction, err_embed("Invalid position."), ephemeral=True)
    items = list(st.queue)
    track = items.pop(fr - 1)
    items.insert(to - 1, track)
    st.queue.clear(); st.queue.extend(items)
    await _reply(interaction, info_embed("↔️ Moved", f"Moved **{fmt_short(track.title,50)}** to position **{to}**"))

@bot.tree.command(name="clear", description="🧹 Clear the queue")
async def clear_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    n = len(st.queue); st.queue.clear()
    await _reply(interaction, info_embed("🧹 Cleared", f"Removed **{n}** tracks."))

@bot.tree.command(name="radio", description="📻 Start endless radio from a seed song")
@app_commands.describe(seed="Seed song")
async def radio_cmd(interaction: discord.Interaction, seed: str):
    await interaction.response.defer()
    vc_user = _user_voice(interaction)
    if not vc_user:
        return await interaction.edit_original_response(embed=err_embed("Join a voice channel first."))
    try:
        seed_track = await resolve_track(seed, interaction.user.id, interaction.user.display_name, is_radio=False)
        await player._ensure_voice(interaction.guild, vc_user)
        st = player.state(interaction.guild)
        st.autoplay = True
        await player.enqueue(interaction.guild, vc_user, interaction.channel, seed_track)
        await interaction.edit_original_response(embed=info_embed(
            "📻 Radio Started", f"Seeded with **{fmt_short(seed_track.title,80)}**\nAutoplay is **ON** 🟢", "radio"))
    except Exception as e:
        await interaction.edit_original_response(embed=err_embed(str(e)))

@bot.tree.command(name="autoplay", description="🎲 Toggle autoplay (related tracks)")
async def autoplay_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    st.autoplay = not st.autoplay
    state = "🟢 **ON**" if st.autoplay else "🔴 **OFF**"
    await _reply(interaction, info_embed("🎲 Autoplay", f"Autoplay is now {state}", "radio"))

@bot.tree.command(name="filter", description="🎛️ Apply an audio filter (takes effect on next play/seek)")
@app_commands.choices(filter=[
    app_commands.Choice(name=v["label"], value=k) for k, v in FILTER_PRESETS.items()
])
async def filter_cmd(interaction: discord.Interaction, filter: app_commands.Choice[str]):
    st = player.state(interaction.guild)
    st.filter = filter.value
    preset = FILTER_PRESETS[filter.value]
    await _reply(interaction, info_embed(
        "🎛️ Filter Applied",
        f"**{preset['label']}** — *{preset['desc']}*\n\n-# Use `/seek` or wait for next track to apply.",
        "filter",
    ))

@bot.tree.command(name="lyrics", description="📝 Show lyrics for the current track")
async def lyrics_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."), ephemeral=True)
    await interaction.response.defer()
    text = await fetch_lyrics(st.current.title, st.current.uploader, player_ref=player)
    if not text:
        return await interaction.edit_original_response(embed=err_embed("Lyrics not found for this track."))
    # Split if too long
    e = info_embed(f"📝 Lyrics — {fmt_short(st.current.title,60)}", f"```{text[:3900]}```", "info")
    await interaction.edit_original_response(embed=e)

@bot.tree.command(name="grab", description="📨 DM you the current track info")
async def grab_cmd(interaction: discord.Interaction):
    st = player.state(interaction.guild)
    if not st.current:
        return await _reply(interaction, err_embed("Nothing playing."), ephemeral=True)
    t = st.current
    e = discord.Embed(title="🎵 Saved for you!", description=f"**[{t.title}]({t.webpage_url})**", color=THEME["playing"])
    if t.thumbnail: e.set_thumbnail(url=t.thumbnail)
    e.add_field(name="⏱️ Duration", value=f"`{fmt_duration(t.duration)}`", inline=True)
    e.add_field(name="🎤 Artist", value=f"`{fmt_short(t.uploader,40)}`", inline=True)
    e.add_field(name="👤 From", value=f"**{interaction.guild.name}**", inline=True)
    try:
        await interaction.user.send(embed=e)
        await _reply(interaction, info_embed("📨 Grabbed", "Sent you a DM with the current track!", "success"), ephemeral=True)
    except discord.Forbidden:
        await _reply(interaction, err_embed("I can't DM you — open DMs from server members."), ephemeral=True)

# ---- Favorites ----
@bot.tree.command(name="favorite", description="⭐ Manage your favorite tracks")
@app_commands.choices(action=[
    app_commands.Choice(name="add", value="add"),
    app_commands.Choice(name="list", value="list"),
    app_commands.Choice(name="play", value="play"),
    app_commands.Choice(name="remove", value="remove"),
])
@app_commands.describe(action="Action", name="Favorite name")
async def favorite_cmd(interaction: discord.Interaction, action: app_commands.Choice[str], name: Optional[str] = None):
    uid = interaction.user.id
    if action.value == "add":
        st = player.state(interaction.guild)
        if not st.current:
            return await _reply(interaction, err_embed("Nothing playing to save."), ephemeral=True)
        nm = name or st.current.title[:40]
        fav_add(uid, nm, st.current.webpage_url, st.current.title)
        await _reply(interaction, info_embed("⭐ Saved", f"Added **{nm}** to your favorites!", "success"))
    elif action.value == "list":
        favs = fav_list(uid)
        if not favs:
            return await _reply(interaction, info_embed("⭐ Favorites", "*You have no favorites yet.*"))
        lines = [f"`{i+1}.` **{f['name']}** — [{fmt_short(f['title'],45)}]({f['url']})" for i,f in enumerate(favs[:25])]
        await _reply(interaction, info_embed("⭐ Your Favorites", "\n".join(lines)))
    elif action.value == "play":
        if not name:
            return await _reply(interaction, err_embed("Provide a name."), ephemeral=True)
        f = fav_get(uid, name)
        if not f:
            return await _reply(interaction, err_embed("Favorite not found."), ephemeral=True)
        vc_user = _user_voice(interaction)
        if not vc_user:
            return await _reply(interaction, err_embed("Join a voice channel first."), ephemeral=True)
        await interaction.response.defer()
        track = await resolve_track(f["url"], uid, interaction.user.display_name)
        await player._ensure_voice(interaction.guild, vc_user)
        pos = await player.enqueue(interaction.guild, vc_user, interaction.channel, track)
        await interaction.edit_original_response(embed=queued_embed(track, pos))
    elif action.value == "remove":
        if not name:
            return await _reply(interaction, err_embed("Provide a name."), ephemeral=True)
        ok = fav_remove(uid, name)
        await _reply(interaction, info_embed("⭐ Removed", f"Removed **{name}**.", "success") if ok else err_embed("Not found."))

# ---- Settings ----
@bot.tree.command(name="settings", description="⚙️ View/change server settings")
@app_commands.choices(key=[
    app_commands.Choice(name="prefix", value="prefix"),
    app_commands.Choice(name="dj-role", value="dj_role_id"),
    app_commands.Choice(name="24-7", value="twentyfourseven"),
    app_commands.Choice(name="default-volume", value="default_volume"),
    app_commands.Choice(name="voteskip-ratio", value="voteskip_ratio"),
])
@app_commands.describe(key="Setting to change", value="New value (omit to view)")
async def settings_cmd(interaction: discord.Interaction, key: Optional[app_commands.Choice[str]] = None, value: Optional[str] = None):
    if not interaction.user.guild_permissions.manage_guild and interaction.user.id != BOT_OWNER_ID:
        return await _reply(interaction, err_embed("You need Manage Server permission."), ephemeral=True)
    s = get_guild_settings(interaction.guild.id)
    if key is None:
        e = info_embed("⚙️ Server Settings", "", "info")
        e.add_field(name="prefix", value=f"`{s['prefix']}`", inline=True)
        e.add_field(name="dj-role", value=f"<@&{s['dj_role_id']}>" if s['dj_role_id'] else "`none`", inline=True)
        e.add_field(name="24/7", value=f"`{'ON' if s['twentyfourseven'] else 'OFF'}`", inline=True)
        e.add_field(name="default-volume", value=f"`{s['default_volume']}%`", inline=True)
        e.add_field(name="voteskip-ratio", value=f"`{int(s['voteskip_ratio']*100)}%`", inline=True)
        return await _reply(interaction, e)
    if value is None:
        return await _reply(interaction, info_embed(f"⚙️ {key.value}", f"Current value: `{s[key.value]}`"))
    k = key.value
    if k == "prefix":
        if len(value) > 5:
            return await _reply(interaction, err_embed("Prefix must be ≤5 chars."), ephemeral=True)
        set_guild_setting(interaction.guild.id, "prefix", value)
    elif k == "dj_role_id":
        rid = 0
        try:
            rid = int(value.strip("<@&>"))
        except Exception:
            pass
        set_guild_setting(interaction.guild.id, "dj_role_id", rid)
        # live update
        player.state(interaction.guild).dj_role_id = rid
        value = f"<@&{rid}>" if rid else "none"
    elif k == "twentyfourseven":
        v = value.lower() in ("1","on","true","yes","enable","enabled")
        set_guild_setting(interaction.guild.id, "twentyfourseven", 1 if v else 0)
        player.state(interaction.guild).twentyfourseven = v
        value = "ON" if v else "OFF"
    elif k == "default_volume":
        try:
            v = max(0, min(200, int(value)))
        except Exception:
            return await _reply(interaction, err_embed("Volume must be 0–200."), ephemeral=True)
        set_guild_setting(interaction.guild.id, "default_volume", v)
        value = f"{v}%"
    elif k == "voteskip_ratio":
        try:
            if value.endswith("%"):
                v = float(value[:-1]) / 100
            else:
                v = float(value)
                if v > 1: v = v / 100
            v = max(0.1, min(1.0, v))
        except Exception:
            return await _reply(interaction, err_embed("Ratio must be 0.1–1.0 or 10–100%."), ephemeral=True)
        set_guild_setting(interaction.guild.id, "voteskip_ratio", v)
        value = f"{int(v*100)}%"
    await _reply(interaction, info_embed("⚙️ Updated", f"Set **{k}** → `{value}`", "success"))

@bot.tree.command(name="24-7", description="🕒 Toggle 24/7 mode (bot stays in VC even when empty)")
async def twenty47_cmd(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_guild and interaction.user.id != BOT_OWNER_ID:
        return await _reply(interaction, err_embed("Manage Server required."), ephemeral=True)
    st = player.state(interaction.guild)
    st.twentyfourseven = not st.twentyfourseven
    set_guild_setting(interaction.guild.id, "twentyfourseven", 1 if st.twentyfourseven else 0)
    await _reply(interaction, info_embed("🕒 24/7 Mode", f"24/7 is now {'🟢 ON' if st.twentyfourseven else '🔴 OFF'}", "success"))

@bot.tree.command(name="ping", description="🏓 Check bot latency")
async def ping_cmd(interaction: discord.Interaction):
    e = info_embed("🏓 Pong!", "", "info")
    e.add_field(name="WebSocket", value=f"`{round(bot.latency*1000)}ms`", inline=True)
    vc = interaction.guild.voice_client
    if vc and vc.is_connected():
        e.add_field(name="Voice", value=f"`{round(vc.latency*1000)}ms`", inline=True)
    e.add_field(name="Uptime", value=f"<t:{int(bot.launch_at)}:R>", inline=True)
    await _reply(interaction, e)

@bot.tree.command(name="stats", description="📊 Bot statistics")
async def stats_cmd(interaction: discord.Interaction):
    total_playing = sum(1 for g in bot.guilds if g.voice_client and g.voice_client.is_playing())
    total_queued = sum(len(player.state(g).queue) for g in bot.guilds)
    total_listeners = sum(
        len([m for m in g.voice_client.channel.members if not m.bot])
        for g in bot.guilds if g.voice_client and g.voice_client.channel
    )
    e = info_embed("📊 Bot Statistics", "", "info")
    e.add_field(name="🏠 Servers", value=f"`{len(bot.guilds)}`", inline=True)
    e.add_field(name="🎵 Playing", value=f"`{total_playing}`", inline=True)
    e.add_field(name="🎧 Listeners", value=f"`{total_listeners}`", inline=True)
    e.add_field(name="📜 Queued", value=f"`{total_queued}`", inline=True)
    e.add_field(name="💓 WS Latency", value=f"`{round(bot.latency*1000)}ms`", inline=True)
    e.add_field(name="🐍 Python", value=f"`{sys.version.split()[0]}`", inline=True)
    e.add_field(name="🎬 FFmpeg", value=f"`{'✅' if _FFMPEG_BIN else '❌'}`", inline=True)
    e.add_field(name="⏱️ Uptime", value=f"<t:{int(bot.launch_at)}:R>", inline=True)
    await _reply(interaction, e)

@bot.tree.command(name="help", description="📖 Show all commands")
async def help_cmd(interaction: discord.Interaction):
    s = get_guild_settings(interaction.guild.id)
    pfx = s["prefix"]
    e = discord.Embed(
        title="🎵 Atyro Cloud Music — Ultra v3.0",
        description=(
            "Slash `/` commands + prefix commands (`{pfx}`).\n"
            "**[Invite me]** • **[Support]** • **[GitHub]**"
        ),
        color=THEME["playing"],
    )
    e.add_field(name="▶️ Playback", value=(
        "`/play <query>` • `/pause` • `/resume` • `/skip` • `/stop`\n"
        "`/replay` • `/seek` • `/forward` • `/rewind` • `/nowplaying`"
    ), inline=False)
    e.add_field(name="📻 Radio & Search", value="`/radio <seed>` • `/autoplay` • `/search <query>`", inline=False)
    e.add_field(name="📜 Queue", value="`/queue` • `/shuffle` • `/remove` • `/clear` • `/jump` • `/move` • `/history`", inline=False)
    e.add_field(name="⚙️ Audio", value="`/volume` • `/loop` • `/filter` • `/lyrics` • `/grab`", inline=False)
    e.add_field(name="⭐ Favorites", value="`/favorite add|list|play|remove`", inline=False)
    e.add_field(name="🔊 Voice", value="`/join` • `/leave` • `/24-7`", inline=False)
    e.add_field(name="🛡️ Admin", value=f"`/settings` — prefix, DJ role, voteskip, default volume", inline=False)
    e.add_field(name="ℹ️ Info", value="`/ping` • `/stats` • `/help`", inline=False)
    e.set_footer(text="🎧 Now with live-updating Now Playing embeds • SQLite3 • Real FFmpeg filters")
    await _reply(interaction, e)

# ======================================================================
#  PREFIX COMMANDS (duplicate essentials for non-slash use)
# ======================================================================

@bot.command(name="play", aliases=["p"], hidden=True)
async def p_play(ctx, *, query: str):
    vc = ctx.author.voice.channel if ctx.author.voice else None
    if not vc:
        return await ctx.send(embed=err_embed("Join a voice channel first."), delete_after=10)
    async with ctx.typing():
        try:
            if _is_url(query) and "list=" in query:
                tracks = await resolve_playlist(query, ctx.author.id, ctx.author.display_name, 200)
                await player._ensure_voice(ctx.guild, vc)
                n = 0
                for t in tracks:
                    try:
                        await player.enqueue(ctx.guild, vc, ctx.channel, t); n += 1
                    except Exception: pass
                await ctx.send(embed=info_embed("📋 Playlist Queued", f"Added **{n}** tracks.", "queued"))
                return
            track = await resolve_track(query, ctx.author.id, ctx.author.display_name)
            await player._ensure_voice(ctx.guild, vc)
            pos = await player.enqueue(ctx.guild, vc, ctx.channel, track)
            await ctx.send(embed=queued_embed(track, pos))
        except Exception as e:
            await ctx.send(embed=err_embed(str(e)))

@bot.command(name="skip", aliases=["s"], hidden=True)
async def p_skip(ctx):
    st = player.state(ctx.guild)
    if not ctx.author.voice or (ctx.guild.voice_client and ctx.author.voice.channel != ctx.guild.voice_client.channel):
        return await ctx.send(embed=err_embed("Join the same VC."), delete_after=10)
    ok = await player.skip(ctx.guild)
    await ctx.send(embed=info_embed("⏭️ Skipped", "Skipping...", "skip") if ok else err_embed("Nothing playing."))

@bot.command(name="pause", hidden=True)
async def p_pause(ctx):
    ok = await player.pause(ctx.guild); await ctx.send(embed=info_embed("⏸️ Paused","","paused") if ok else err_embed("Nothing playing."))
@bot.command(name="resume", hidden=True)
async def p_resume(ctx):
    ok = await player.resume(ctx.guild); await ctx.send(embed=info_embed("▶️ Resumed","","playing") if ok else err_embed("Nothing paused."))
@bot.command(name="stop", hidden=True)
async def p_stop(ctx):
    await player.stop(ctx.guild, disconnect=False); await ctx.send(embed=info_embed("⏹️ Stopped","","stop"))
@bot.command(name="leave", aliases=["dc"], hidden=True)
async def p_leave(ctx):
    await player.stop(ctx.guild, disconnect=True); await ctx.send(embed=info_embed("📤 Left","","stop"))
@bot.command(name="queue", aliases=["q"], hidden=True)
async def p_queue(ctx):
    st = player.state(ctx.guild)
    await ctx.send(embed=queue_embed(st, 0))
@bot.command(name="np", aliases=["nowplaying"], hidden=True)
async def p_np(ctx):
    st = player.state(ctx.guild)
    await ctx.send(embed=now_playing_embed(st.current, st, True) if st.current else err_embed("Nothing playing."))
@bot.command(name="volume", aliases=["v","vol"], hidden=True)
async def p_volume(ctx, val: int = 100):
    await player.set_volume(ctx.guild, val/100); await ctx.send(embed=info_embed("🔊", f"Volume **{val}%**", "success"))
@bot.command(name="shuffle", hidden=True)
async def p_shuffle(ctx):
    st = player.state(ctx.guild)
    if not st.queue: return await ctx.send(embed=err_embed("Empty."))
    items = list(st.queue); random.shuffle(items); st.queue.clear(); st.queue.extend(items)
    await ctx.send(embed=info_embed("🔀", f"Shuffled **{len(items)}** tracks."))
@bot.command(name="help", hidden=True)
async def p_help(ctx):
    e = info_embed("🎵 Commands", "Use `/play` or `!play` to play music! Type `/help` for full list.", "playing")
    await ctx.send(embed=e)

# ======================================================================
#  ENTRYPOINT
# ======================================================================

if __name__ == "__main__":
    if not TOKEN:
        print("❌ DISCORD_TOKEN not set in .env")
        print("   Create a .env file with: DISCORD_TOKEN=your_bot_token_here")
        sys.exit(1)
    if not _FFMPEG_BIN:
        print("⚠️  No FFmpeg found — audio will not work. Install via: pip install imageio-ffmpeg")
    print("🚀 Starting Atyro Cloud Music v3.0 Ultra...")
    try:
        bot.run(TOKEN, log_level=40)
    except KeyboardInterrupt:
        print("\n👋 Bot stopped.")
    except Exception as e:
        print(f"❌ Fatal: {e}")
        traceback.print_exc()
