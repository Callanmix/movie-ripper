"""ffprobe helpers and file classification."""
import json
import os
import re
import subprocess


def ffprobe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", path],
        capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "ffprobe failed")
    return json.loads(out.stdout)


def summarize(path, size=None):
    data = ffprobe(path)
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise RuntimeError("no video stream")
    duration = float(fmt.get("duration") or video.get("duration") or 0)
    if duration <= 0:
        raise RuntimeError("could not read the duration")
    size = size if size is not None else int(fmt.get("size") or 0)
    audio = []
    for i, s in enumerate([s for s in streams if s.get("codec_type") == "audio"]):
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        try:
            bitrate = int(s.get("bit_rate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        audio.append({
            "idx": i,
            "codec": s.get("codec_name", ""),
            "profile": s.get("profile", ""),
            "channels": int(s.get("channels") or 0),
            "channel_layout": s.get("channel_layout", ""),
            "bitrate": bitrate,
            "lang": (tags.get("language") or "").lower(),
            "title": tags.get("title", ""),
            "default": bool(disp.get("default")),
            "forced": bool(disp.get("forced")),
        })
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "vcodec": video.get("codec_name", ""),
        "field_order": video.get("field_order", "unknown"),
        "audio": audio,
        "n_sub": sum(1 for s in streams if s.get("codec_type") == "subtitle"),
        "kbps": (size * 8 / duration / 1000.0) if size else 0.0,
    }


def max_volume(path, start, span, audio_idx=0):
    """Loudest sample (dB) in a slice of the audio. -999 = silent, None = unknown."""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{start:.2f}",
         "-t", f"{span:.2f}", "-i", path, "-map", f"0:a:{audio_idx}",
         "-vn", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=300)
    m = re.search(r"max_volume:\s*(-?inf|-?[\d.]+) dB", p.stderr)
    if not m:
        return None
    return -999.0 if "inf" in m.group(1) else float(m.group(1))


def is_extra(path, cfg):
    rel = os.path.relpath(path, cfg["paths"]["media_root"])
    parts = [p.lower() for p in rel.split(os.sep)]
    folders = set(cfg["extras"]["folder_names"])
    if any(p in folders for p in parts[:-1]):
        return True
    stem = os.path.splitext(parts[-1])[0]
    return any(stem.endswith(sfx) for sfx in cfg["extras"]["suffixes"])
