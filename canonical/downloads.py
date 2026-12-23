"""Add Video: YouTube -> Kids TV downloads (Dec 22, 2026).

Paste a YouTube URL, preview it, pick show/season/episode/title and a
quality preset, and the file lands in a dedicated Kids TV Jellyfin
library (Shows-type, local NFO/thumbnail only -- see
ensure_kids_tv_library in jellyfin.py, which disables every remote
metadata/image fetcher so auto-assigned episode numbers can never
pull wrong TMDB episode descriptions).

Design rules, matching the rest of the app:
  * Downloads run immediately, one at a time, in a background thread
    in the dashboard process -- never in the 22:00-06:00 transcode
    window, and never blocking a web request.
  * Compatibility first: MP4 H.264 + AAC presets (720p default), so
    files direct-play on TV/phone/old iPad with no re-transcode.
    A lower H.264 height beats a higher VP9/AV1 one.
  * Stage on the same filesystem, verify with ffprobe, then atomic
    move into Kids TV. Jellyfin never sees a partial file.
  * Duplicate check by YouTube video ID; output-path collisions are
    refused, never silently overwritten.
  * Public videos only. No Google cookies are stored on the server;
    age-restricted/members-only videos fail with a plain error.
  * yt-dlp breaks when YouTube changes: version + update live on the
    Add Video page. It runs from /app/venv (see Dockerfile) with
    Deno on PATH for YouTube's JavaScript challenges.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from .db import open_canonical, utcnow

QUALITY_PRESETS = {
    "1080": {"label": "Best up to 1080p", "height": 1080},
    "720": {"label": "720p (recommended)", "height": 720},
    "480": {"label": "480p small", "height": 480},
}
DEFAULT_QUALITY = "720"

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com",
    "music.youtube.com", "youtube-nocookie.com",
    "www.youtube-nocookie.com", "youtu.be",
}
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_GENERIC_CHANNELS = {
    "pbs kids", "pbs", "pbskids", "youtube", "kids", "cartoon network",
    "nick jr.", "nick jr", "disney junior", "disneyjr",
}
_TITLE_SUFFIXES = (
    " | pbs kids", " - pbs kids", " | pbs", " - pbs",
    " | pbskids", " (pbs kids)", " [pbs kids]",
)


class DownloadError(ValueError):
    """User-facing problem (bad URL, duplicate, collision, ...)."""


# ------------------------------------------------------------------ paths

def kids_tv_root(cfg=None) -> Path:
    env = os.environ.get("KIDS_TV_ROOT")
    if env:
        return Path(env)
    if cfg:
        media_root = (cfg.get("paths") or {}).get("media_root")
        if media_root:
            return Path(media_root) / "Kids TV"
    return Path("/mnt/jellyfin/Media/Kids TV")


def staging_root(root: Path) -> Path:
    env = os.environ.get("DOWNLOAD_STAGING_ROOT")
    if env:
        return Path(env)
    # Same filesystem as Kids TV so the final move is atomic; a
    # sibling of the library folder, so Jellyfin never scans it.
    return root.parent / ".incoming" / "youtube"


def ytdlp_bin() -> str:
    env = os.environ.get("YT_DLP_BIN")
    if env:
        return env
    venv_bin = Path("/app/venv/bin/yt-dlp")
    if venv_bin.exists():
        return str(venv_bin)
    return shutil.which("yt-dlp") or "yt-dlp"


def sanitize_component(text: str, fallback: str = "Untitled") -> str:
    """One safe path component: no separators, no Windows-hostile chars."""
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    # Keep filenames comfortably under filesystem limits; the
    # "Show - S01E03 - " prefix is added on top of the title.
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip(" .")
    return cleaned or fallback


def clean_title(title: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(title or "")).strip()
    lowered = cleaned.lower()
    for suffix in _TITLE_SUFFIXES:
        if lowered.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip(" |-")
            lowered = cleaned.lower()
    return cleaned or "Untitled"


def suggest_show_and_title(info: dict) -> tuple[str, str]:
    """(show, episode title) guessed from channel + video title."""
    title = clean_title(info.get("title") or "")
    channel = clean_title(info.get("channel") or info.get("uploader") or "")
    if channel and channel.lower() not in _GENERIC_CHANNELS:
        # "Daniel Tiger's Neighborhood | Full Episode ..." on the
        # show's own channel: drop a leading show-name segment.
        for sep in (" | ", " - ", ": "):
            if title.lower().startswith(channel.lower() + sep):
                title = title[len(channel) + len(sep):].strip()
                break
        return channel, title
    # Generic channel (PBS KIDS): the first title segment is usually
    # the show -- "Daniel Tiger's Neighborhood | Daniel ... | PBS KIDS".
    parts = [p.strip() for p in title.split("|") if p.strip()]
    if len(parts) >= 2 and 2 <= len(parts[0]) <= 60:
        return parts[0], " | ".join(parts[1:])
    return channel or "Kids TV", title


def parse_youtube_url(url: str) -> tuple[str, str]:
    """Validate a single-video YouTube URL; return (video_id, clean_url)."""
    raw = str(url or "").strip()
    if not raw:
        raise DownloadError("Paste a YouTube video URL first.")
    if "://" not in raw:
        raw = "https://" + raw
    parts = urllib.parse.urlsplit(raw)
    host = (parts.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        raise DownloadError(
            "That is not a YouTube URL. Only YouTube videos are "
            "supported for now.")
    video_id = ""
    if host == "youtu.be":
        video_id = parts.path.strip("/").split("/")[0]
    elif parts.path == "/watch":
        video_id = (urllib.parse.parse_qs(parts.query)
                    .get("v") or [""])[0]
    elif parts.path.startswith(("/shorts/", "/embed/", "/live/", "/v/")):
        video_id = parts.path.split("/")[2]
    elif parts.path.startswith("/playlist"):
        raise DownloadError(
            "That is a playlist. Paste a single video for now -- "
            "playlist support is a later phase.")
    if not _VIDEO_ID_RE.match(video_id or ""):
        raise DownloadError(
            "Could not find a video ID in that URL. Paste a link to "
            "a single video (youtube.com/watch?v=... or youtu.be/...).")
    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def format_selector(quality: str) -> str:
    height = QUALITY_PRESETS[quality]["height"]
    return (
        f"bv*[height<={height}][vcodec^=avc1]+ba[acodec^=mp4a]"
        f"/b[height<={height}][vcodec^=avc1][acodec^=mp4a]"
        f"/bv*[height<={height}]+ba/b[height<={height}]"
    )


def _format_size(fmt: dict, duration) -> float | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return float(size)
    tbr = fmt.get("tbr")
    if tbr and duration:
        return float(tbr) * 1000 / 8 * float(duration)
    return None


def estimate_sizes(info: dict) -> dict[str, int | None]:
    """Approximate bytes per preset from the format list (or None)."""
    formats = info.get("formats") or []
    duration = info.get("duration")
    audio = [f for f in formats
             if (f.get("acodec") or "").startswith("mp4a")
             and f.get("vcodec") in (None, "none")]
    audio_size = max((_format_size(f, duration) or 0 for f in audio),
                     default=0)
    estimates: dict[str, int | None] = {}
    for key, preset in QUALITY_PRESETS.items():
        videos = [f for f in formats
                  if (f.get("vcodec") or "").startswith("avc1")
                  and (f.get("height") or 0) <= preset["height"]
                  and f.get("acodec") in (None, "none")]
        if not videos:
            estimates[key] = None
            continue
        best_height = max(f.get("height") or 0 for f in videos)
        candidates = [f for f in videos
                      if (f.get("height") or 0) == best_height]
        video_size = max((_format_size(f, duration) or 0
                          for f in candidates), default=0)
        total = video_size + audio_size
        estimates[key] = int(total) if total else None
    return estimates


def episode_relpath(show: str, season: int, episode: int,
                    title: str) -> Path:
    show_c = sanitize_component(show, "Kids TV")
    title_c = sanitize_component(title)
    filename = (f"{show_c} - S{int(season):02d}E{int(episode):02d}"
                f" - {title_c}.mp4")
    return Path(show_c) / f"Season {int(season):02d}" / filename


def existing_shows(root: Path, con: sqlite3.Connection) -> list[str]:
    shows = set()
    try:
        if root.is_dir():
            shows.update(p.name for p in root.iterdir() if p.is_dir())
    except OSError:
        pass
    try:
        shows.update(r[0] for r in con.execute(
            "SELECT DISTINCT show_name FROM download_jobs"))
    except sqlite3.Error:
        pass
    return sorted(s for s in shows if s)


def next_episode(root: Path, con: sqlite3.Connection, show: str,
                 season: int) -> int:
    """Next free episode number: scan the season folder + the DB."""
    used = set()
    season_dir = (root / sanitize_component(show, "Kids TV")
                  / f"Season {int(season):02d}")
    try:
        if season_dir.is_dir():
            for path in season_dir.iterdir():
                match = re.search(r"[Ss](\d{1,2})[Ee](\d{1,3})",
                                  path.name)
                if match and int(match.group(1)) == int(season):
                    used.add(int(match.group(2)))
    except OSError:
        pass
    try:
        used.update(r[0] for r in con.execute(
            "SELECT episode FROM download_jobs WHERE show_name=?"
            " AND season=? AND status IN"
            " ('queued','downloading','processing','done')",
            (sanitize_component(show, "Kids TV"), int(season))))
    except sqlite3.Error:
        pass
    return (max(used) + 1) if used else 1


# --------------------------------------------------------------- yt-dlp

def _plain_ytdlp_error(stderr: str) -> str:
    text = (stderr or "").strip()
    lowered = text.lower()
    if "sign in to confirm your age" in lowered or "age" in lowered \
            and "restricted" in lowered:
        return ("This video is age-restricted. The server has no "
                "YouTube login (by design), so it cannot download it.")
    if "private video" in lowered:
        return "This video is private."
    if "members" in lowered and "only" in lowered:
        return "This video is members-only."
    if "video unavailable" in lowered or "removed" in lowered:
        return "This video is unavailable (removed or region-blocked)."
    if "sign in to confirm" in lowered and "bot" in lowered:
        return ("YouTube is bot-checking the server right now. "
                "Try again later, or update yt-dlp below.")
    if "no supported javascript runtime" in lowered:
        return ("yt-dlp found no JavaScript runtime (Deno) in the "
                "container -- rebuild the image so Deno is installed.")
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.startswith("WARNING")]
    tail = lines[-1] if lines else "yt-dlp failed with no message."
    tail = re.sub(r"^ERROR:\s*", "", tail)
    return tail[:300]


def fetch_info(url: str, binary: str | None = None,
               runner=subprocess.run, timeout: float = 90) -> dict:
    """Metadata only -- no download. Raises DownloadError plainly."""
    video_id, clean_url = parse_youtube_url(url)
    cmd = [binary or ytdlp_bin(), "--dump-single-json", "--no-playlist",
           "--skip-download", "--no-warnings", clean_url]
    try:
        proc = runner(cmd, capture_output=True, text=True,
                      timeout=timeout)
    except FileNotFoundError:
        raise DownloadError(
            "yt-dlp is not installed in the container yet -- rebuild "
            "the image (docker compose build app) and recreate it.")
    except subprocess.TimeoutExpired:
        raise DownloadError(
            "YouTube took too long to answer. Try Fetch again.")
    if proc.returncode != 0:
        raise DownloadError(_plain_ytdlp_error(proc.stderr))
    try:
        info = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError):
        raise DownloadError("yt-dlp returned unreadable metadata.")
    if info.get("_type") == "playlist" or info.get("entries"):
        raise DownloadError(
            "That link resolved to a playlist. Paste a single video "
            "for now -- playlist support is a later phase.")
    if info.get("is_live"):
        raise DownloadError(
            "That is a live stream. Wait until it ends and paste the "
            "replay instead.")
    info["_video_id"] = info.get("id") or video_id
    info["_clean_url"] = clean_url
    return info


def preview_payload(info: dict, root: Path,
                    con: sqlite3.Connection) -> dict:
    show, title = suggest_show_and_title(info)
    estimates = estimate_sizes(info)
    subs = info.get("subtitles") or {}
    auto_subs = info.get("automatic_captions") or {}
    duplicate = con.execute(
        "SELECT id, status, output_path FROM download_jobs"
        " WHERE video_id=? AND status IN"
        " ('queued','downloading','processing','done')"
        " ORDER BY id DESC LIMIT 1",
        (info["_video_id"],)).fetchone()
    return {
        "video_id": info["_video_id"],
        "url": info["_clean_url"],
        "title": clean_title(info.get("title") or ""),
        "channel": info.get("channel") or info.get("uploader") or "",
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail") or "",
        "upload_date": info.get("upload_date") or "",
        "show": show,
        "episode_title": title,
        "season": 1,
        "episode": next_episode(root, con, show, 1),
        "shows": existing_shows(root, con),
        "qualities": [
            {"key": key, "label": preset["label"],
             "height": preset["height"],
             "estimated_bytes": estimates.get(key)}
            for key, preset in QUALITY_PRESETS.items()],
        "default_quality": DEFAULT_QUALITY,
        "subtitles": ("manual" if any(k.startswith("en") for k in subs)
                      else "auto" if any(k.startswith("en")
                                         for k in auto_subs)
                      else "none"),
        "duplicate": ({"job_id": duplicate[0], "status": duplicate[1],
                       "output_path": duplicate[2]}
                      if duplicate else None),
    }


# ------------------------------------------------------------------ jobs

def enqueue(con: sqlite3.Connection, root: Path, payload: dict) -> dict:
    video_id, clean_url = parse_youtube_url(payload.get("url") or "")
    if payload.get("video_id") and payload["video_id"] != video_id:
        raise DownloadError(
            "The URL changed after Fetch -- fetch it again so the "
            "name and quality match the video.")
    show = sanitize_component(payload.get("show") or "", "Kids TV")
    title = sanitize_component(payload.get("title") or "")
    try:
        season = int(payload.get("season", 1))
        episode = int(payload.get("episode", 1))
    except (TypeError, ValueError):
        raise DownloadError("Season and episode must be numbers.")
    if not 0 <= season <= 99 or not 1 <= episode <= 999:
        raise DownloadError(
            "Season must be 0-99 and episode 1-999.")
    quality = str(payload.get("quality") or DEFAULT_QUALITY)
    if quality not in QUALITY_PRESETS:
        raise DownloadError(f"Unknown quality: {quality}")
    duplicate = con.execute(
        "SELECT id, status, output_path FROM download_jobs"
        " WHERE video_id=? AND status IN"
        " ('queued','downloading','processing','done')"
        " ORDER BY id DESC LIMIT 1", (video_id,)).fetchone()
    if duplicate:
        where = duplicate[2] or f"job #{duplicate[0]} ({duplicate[1]})"
        raise DownloadError(
            f"Already have this video: {where}. "
            "Delete that job/file first if you want it again.")
    relpath = episode_relpath(show, season, episode, title)
    output_path = root / relpath
    if output_path.exists():
        raise DownloadError(
            f"A file already exists at Kids TV/{relpath}. "
            "Pick a different episode number or title.")
    clash = con.execute(
        "SELECT id FROM download_jobs WHERE output_path=?"
        " AND status IN ('queued','downloading','processing')",
        (str(output_path),)).fetchone()
    if clash:
        raise DownloadError(
            f"Job #{clash[0]} is already downloading to "
            f"Kids TV/{relpath}.")
    now = utcnow()
    cur = con.execute(
        "INSERT INTO download_jobs (source_url, video_id, channel,"
        " show_name, season, episode, title, quality, status,"
        " output_path, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
        (clean_url, video_id, str(payload.get("channel") or "")[:200],
         show, season, episode, title, quality, str(output_path),
         now, now))
    con.commit()
    return get_job(con, cur.lastrowid)


def get_job(con: sqlite3.Connection, job_id: int) -> dict | None:
    row = con.execute("SELECT * FROM download_jobs WHERE id=?",
                      (job_id,)).fetchone()
    return dict(row) if row else None


def list_jobs(con: sqlite3.Connection, limit: int = 30) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM download_jobs ORDER BY id DESC LIMIT ?",
        (limit,))]


def _update_job(con: sqlite3.Connection, job_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = utcnow()
    assignments = ", ".join(f"{key}=?" for key in fields)
    con.execute(f"UPDATE download_jobs SET {assignments} WHERE id=?",
                (*fields.values(), job_id))
    con.commit()


# ------------------------------------------------------------------- NFO

def _nfo_text(root_tag: str, fields: list[tuple[str, str]]) -> str:
    root = ET.Element(root_tag)
    for tag, value in fields:
        if value:
            child = ET.SubElement(root, tag)
            child.text = str(value)
    ET.indent(root)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            + ET.tostring(root, encoding="unicode") + "\n")


def write_sidecars(dest: Path, job: dict, info: dict,
                   thumbnail: Path | None) -> None:
    """Episode NFO + thumb, show NFO/poster if the show is new."""
    upload = str(info.get("upload_date") or "")
    aired = (f"{upload[:4]}-{upload[4:6]}-{upload[6:8]}"
             if len(upload) == 8 and upload.isdigit() else "")
    episode_nfo = dest.with_suffix(".nfo")
    episode_nfo.write_text(_nfo_text("episodedetails", [
        ("title", job["title"]),
        ("showtitle", job["show_name"]),
        ("season", str(job["season"])),
        ("episode", str(job["episode"])),
        ("aired", aired),
        ("plot", (info.get("description") or "")[:4000]),
        ("uniqueid", job["video_id"]),
    ]), encoding="utf-8")
    # uniqueid needs its type attribute for Jellyfin to keep it.
    text = episode_nfo.read_text(encoding="utf-8")
    text = text.replace("<uniqueid>",
                        '<uniqueid type="youtube" default="true">')
    episode_nfo.write_text(text, encoding="utf-8")
    if thumbnail and thumbnail.is_file():
        thumb_dest = dest.with_name(dest.stem + "-thumb.jpg")
        shutil.copyfile(thumbnail, thumb_dest)
        show_dir = dest.parent.parent
        poster = show_dir / "poster.jpg"
        if not poster.exists():
            shutil.copyfile(thumbnail, poster)
    show_nfo = dest.parent.parent / "tvshow.nfo"
    if not show_nfo.exists():
        show_nfo.write_text(_nfo_text("tvshow", [
            ("title", job["show_name"]),
            ("plot", "Downloaded from YouTube with Add Video."),
        ]), encoding="utf-8")


def probe_file(path: Path, ffprobe: str = "ffprobe") -> dict:
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries",
         "format=duration,size:stream=codec_type,codec_name,height",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise DownloadError(
            f"Downloaded file failed verification: "
            f"{(proc.stderr or '').strip()[:200]}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    return {
        "duration": float(fmt.get("duration") or 0),
        "size": int(fmt.get("size") or path.stat().st_size),
        "has_video": any(s.get("codec_type") == "video"
                         for s in streams),
        "has_audio": any(s.get("codec_type") == "audio"
                         for s in streams),
        "height": max((s.get("height") or 0 for s in streams),
                      default=0),
    }


# ---------------------------------------------------------------- worker

_PROGRESS_RE = re.compile(
    r"YTDLP_PROGRESS\s+([\d.]+)%\|([^|]*)\|([^|]*)\|(\d+)\|(\d+)")


class DownloadManager:
    """One background thread, one download at a time, DB as queue."""

    def __init__(self, db_path=None, root: Path | None = None,
                 binary: str | None = None, jellyfin_hook=None,
                 notify_hook=None):
        self.db_path = db_path
        self.root = root or kids_tv_root()
        self.binary = binary
        self.jellyfin_hook = jellyfin_hook
        self.notify_hook = notify_hook
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._processes: dict[int, subprocess.Popen] = {}
        self._cancelled: set[int] = set()
        self._version_cache: tuple[float, str] = (0.0, "")

    # -- lifecycle --------------------------------------------------
    def ensure_started(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            con = open_canonical(self.db_path)
            try:
                # A restart mid-download: re-queue; yt-dlp --continue
                # resumes the partial file in staging.
                con.execute(
                    "UPDATE download_jobs SET status='queued',"
                    " detail='resumed after restart' WHERE status IN"
                    " ('downloading','processing')")
                con.commit()
            finally:
                con.close()
            self._thread = threading.Thread(
                target=self._loop, name="youtube-downloads",
                daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while True:
            try:
                job = self._claim_next()
                if job is None:
                    time.sleep(2)
                    continue
                self.run_job(job)
            except Exception:
                # The loop must survive any single job/DB hiccup.
                time.sleep(2)

    def _claim_next(self) -> dict | None:
        con = open_canonical(self.db_path)
        try:
            row = con.execute(
                "SELECT * FROM download_jobs WHERE status='queued'"
                " ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return None
            job = dict(row)
            _update_job(con, job["id"], status="downloading",
                        progress=0, detail="fetching video info",
                        error=None, started_at=utcnow())
            job["status"] = "downloading"
            return job
        finally:
            con.close()

    # -- control ----------------------------------------------------
    def cancel(self, job_id: int) -> dict:
        con = open_canonical(self.db_path)
        try:
            job = get_job(con, job_id)
            if job is None:
                raise DownloadError(f"No download job #{job_id}.")
            if job["status"] == "queued":
                _update_job(con, job_id, status="cancelled",
                            detail="cancelled before it started",
                            finished_at=utcnow())
            elif job["status"] in ("downloading", "processing"):
                self._cancelled.add(job_id)
                proc = self._processes.get(job_id)
                if proc and proc.poll() is None:
                    proc.terminate()
                _update_job(con, job_id, detail="cancelling...")
            else:
                raise DownloadError(
                    f"Job #{job_id} is {job['status']} -- "
                    "nothing to cancel.")
            return get_job(con, job_id)
        finally:
            con.close()

    def retry(self, job_id: int) -> dict:
        con = open_canonical(self.db_path)
        try:
            job = get_job(con, job_id)
            if job is None:
                raise DownloadError(f"No download job #{job_id}.")
            if job["status"] not in ("failed", "cancelled"):
                raise DownloadError(
                    f"Job #{job_id} is {job['status']} -- only failed "
                    "or cancelled jobs can retry.")
            if Path(job["output_path"]).exists():
                raise DownloadError(
                    "The output file already exists -- not retrying "
                    "over it.")
            self._cancelled.discard(job_id)
            _update_job(con, job_id, status="queued", progress=0,
                        detail="queued to retry", error=None,
                        finished_at=None)
            job = get_job(con, job_id)
        finally:
            con.close()
        self.ensure_started()
        return job

    def active(self) -> bool:
        con = open_canonical(self.db_path)
        try:
            return con.execute(
                "SELECT COUNT(*) FROM download_jobs WHERE status IN"
                " ('downloading','processing')").fetchone()[0] > 0
        finally:
            con.close()

    # -- yt-dlp version / update ------------------------------------
    def version(self) -> str:
        now = time.time()
        cached_at, cached = self._version_cache
        if cached and now - cached_at < 300:
            return cached
        try:
            proc = subprocess.run(
                [self.binary or ytdlp_bin(), "--version"],
                capture_output=True, text=True, timeout=20)
            version = (proc.stdout or "").strip().splitlines()[0] \
                if proc.returncode == 0 and proc.stdout.strip() \
                else "not installed"
        except (OSError, subprocess.TimeoutExpired):
            version = "not installed"
        self._version_cache = (now, version)
        return version

    def update_ytdlp(self) -> dict:
        if self.active():
            raise DownloadError(
                "A download is running -- update yt-dlp when it "
                "finishes.")
        binary = Path(self.binary or ytdlp_bin())
        before = self.version()
        if "venv" in binary.parts:
            python = binary.parent / "python"
            cmd = [str(python), "-m", "pip", "install", "-U",
                   "--no-cache-dir", "yt-dlp[default]"]
        else:
            cmd = [str(binary), "-U"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DownloadError(f"yt-dlp update failed: {exc}")
        self._version_cache = (0.0, "")
        after = self.version()
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            raise DownloadError(f"yt-dlp update failed: {tail}")
        return {"before": before, "after": after,
                "message": (f"yt-dlp {before} -> {after}"
                            if before != after
                            else f"yt-dlp already current ({after})")}

    # -- the download itself ----------------------------------------
    def run_job(self, job: dict) -> None:
        job_id = job["id"]
        con = open_canonical(self.db_path)
        try:
            info = fetch_info(job["source_url"],
                              binary=self.binary)
            _update_job(con, job_id,
                        channel=info.get("channel")
                        or info.get("uploader") or job.get("channel"),
                        detail="downloading")
            stage = staging_root(self.root) / str(job_id)
            stage.mkdir(parents=True, exist_ok=True)
            cmd = [
                self.binary or ytdlp_bin(),
                "--no-playlist", "--continue", "--newline",
                "--no-warnings",
                "-f", format_selector(job["quality"]),
                "--merge-output-format", "mp4",
                "--write-subs", "--write-auto-subs",
                "--sub-langs", "en.*,en", "--sub-format", "srt/best",
                "--embed-subs",
                "--write-thumbnail", "--convert-thumbnails", "jpg",
                "--embed-chapters", "--embed-metadata",
                "--progress-template",
                "download:YTDLP_PROGRESS %(progress._percent_str)s|"
                "%(progress._speed_str)s|%(progress._eta_str)s|"
                "%(progress.downloaded_bytes)s|"
                "%(progress.total_bytes_estimate)s",
                "-o", str(stage / "%(id)s.%(ext)s"),
                job["source_url"],
            ]
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1)
            self._processes[job_id] = proc
            tail: list[str] = []
            last_write = 0.0
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\n")
                match = _PROGRESS_RE.search(line)
                if match:
                    now = time.time()
                    if now - last_write >= 1.0:
                        last_write = now
                        _update_job(
                            con, job_id,
                            progress=min(100.0, float(match.group(1))),
                            detail=(f"{match.group(2).strip()} · "
                                    f"ETA {match.group(3).strip()}"))
                    continue
                if line.strip():
                    tail.append(line)
                    tail = tail[-20:]
                    if line.startswith(("[Merger]", "[EmbedSubtitle]",
                                        "[Metadata]", "[ThumbnailsConvertor]")):
                        _update_job(con, job_id, status="processing",
                                    progress=100,
                                    detail="merging / embedding "
                                           "subtitles")
            proc.wait()
            if proc.stdout:
                proc.stdout.close()
            self._processes.pop(job_id, None)
            if job_id in self._cancelled:
                self._cancelled.discard(job_id)
                _update_job(con, job_id, status="cancelled",
                            detail="cancelled -- partial file kept "
                                   "for retry",
                            finished_at=utcnow())
                return
            if proc.returncode != 0:
                raise DownloadError(
                    _plain_ytdlp_error("\n".join(tail)))
            downloaded = sorted(
                p for p in stage.iterdir()
                if p.suffix.lower() in (".mp4", ".mkv", ".webm")
                and p.stat().st_size > 0)
            if not downloaded:
                raise DownloadError(
                    "yt-dlp finished but produced no video file.")
            source = max(downloaded, key=lambda p: p.stat().st_size)
            _update_job(con, job_id, status="processing",
                        detail="verifying")
            probe = probe_file(source)
            if not probe["has_video"] or not probe["has_audio"]:
                raise DownloadError(
                    "Downloaded file is missing "
                    f"{'video' if not probe['has_video'] else 'audio'}"
                    " -- kept in staging for a retry.")
            expected = info.get("duration")
            if expected and abs(probe["duration"] - expected) > \
                    max(15.0, expected * 0.03):
                raise DownloadError(
                    f"Downloaded file is {probe['duration']:.0f}s but "
                    f"the video is {expected:.0f}s -- looks truncated, "
                    "kept in staging for a retry.")
            dest = Path(job["output_path"])
            if dest.exists():
                raise DownloadError(
                    f"A file appeared at {dest} while downloading -- "
                    "not overwriting it.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            thumbnail = stage / f"{job['video_id']}.jpg"
            try:
                os.replace(source, dest)
            except OSError:
                shutil.move(str(source), str(dest))
            write_sidecars(dest, job, info,
                           thumbnail if thumbnail.exists() else None)
            shutil.rmtree(stage, ignore_errors=True)
            detail = "in Kids TV"
            if self.jellyfin_hook:
                try:
                    note = self.jellyfin_hook()
                    if note:
                        detail = note
                except Exception as exc:
                    detail = ("in Kids TV folder, but the Jellyfin "
                              f"library/scan step failed: {exc}")
            _update_job(con, job_id, status="done", progress=100,
                        detail=detail, size_bytes=probe["size"],
                        finished_at=utcnow(), error=None)
            self._record_event(con, job, "download_done", detail)
            self._notify(
                f"✅ Kids TV: {job['show_name']} "
                f"S{job['season']:02d}E{job['episode']:02d} "
                f"{job['title']} downloaded "
                f"({probe['size'] / 1e6:.0f} MB, {job['quality']}p).")
        except Exception as exc:
            message = str(exc)[:500]
            try:
                _update_job(con, job_id, status="failed",
                            detail="failed", error=message,
                            finished_at=utcnow())
                self._record_event(con, job, "download_failed",
                                   message)
            except Exception:
                pass
            self._notify(
                f"🔴 Kids TV download failed: {job.get('show_name')} "
                f"{job.get('title')} -- {message}")
        finally:
            self._processes.pop(job_id, None)
            con.close()

    def _record_event(self, con, job, kind, message) -> None:
        try:
            con.execute(
                "INSERT INTO events (ts, source, kind, message)"
                " VALUES (?, 'downloads', ?, ?)",
                (utcnow(), kind,
                 f"job {job['id']} {job.get('video_id')}: {message}"))
            con.commit()
        except sqlite3.Error:
            pass

    def _notify(self, message: str) -> None:
        if self.notify_hook:
            try:
                self.notify_hook(message)
            except Exception:
                pass


_MANAGERS: dict[tuple, DownloadManager] = {}
_MANAGERS_LOCK = threading.Lock()


def get_manager(cfg=None, jellyfin_hook=None,
                notify_hook=None) -> DownloadManager:
    from .db import default_db_path
    root = kids_tv_root(cfg)
    key = (str(default_db_path()), str(root))
    with _MANAGERS_LOCK:
        manager = _MANAGERS.get(key)
        if manager is None:
            manager = DownloadManager(
                db_path=default_db_path(), root=root,
                jellyfin_hook=jellyfin_hook, notify_hook=notify_hook)
            _MANAGERS[key] = manager
        else:
            if jellyfin_hook:
                manager.jellyfin_hook = jellyfin_hook
            if notify_hook:
                manager.notify_hook = notify_hook
        return manager
