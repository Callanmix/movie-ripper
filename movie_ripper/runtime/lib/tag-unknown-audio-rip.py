#!/usr/bin/env python3
"""Organize Whipper output, apply FreeDB fallback tags, then encode tagged Opus."""
import ast
import base64
import os
import re
import subprocess
import sys
from pathlib import Path

if len(sys.argv) != 4:
    raise SystemExit("usage: tag-unknown-audio-rip.py RUN_DIR MUSIC_ROOT CONTAINER")

run_dir, music_root, container = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
log_text = (run_dir / "rip.log").read_text(errors="replace")
disc_match = re.search(r"MusicBrainz disc id\s+([A-Za-z0-9_-]+)", log_text)
disc_id = disc_match.group(1) if disc_match else "unknown-disc"
output_match = re.search(r"creating output directory\s+/music/(.+)", log_text)
source = music_root / output_match.group(1).strip() if output_match else None
if source is None or not source.is_dir():
    candidates = [p for p in music_root.rglob(f"*{disc_id}*") if p.is_dir() and p.name != "extras"]
    source = max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None
if source is None:
    print(f"Could not locate Whipper output for {disc_id}; leaving files in place.")
    raise SystemExit(0)

def safe_component(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " - ", value)
    return re.sub(r"\s+", " ", value).strip(" .")

def apply_freedb_fallback(folder):
    match = re.search(r"FreeDB identifies disc as (\[[^\r\n]*\])", log_text)
    if not match:
        return folder, None
    try:
        candidates = ast.literal_eval(match.group(1))
        identification = str(candidates[0]).strip()
    except (ValueError, SyntaxError, IndexError, TypeError):
        return folder, None
    if "/" in identification:
        artist, album = (part.strip() for part in identification.split("/", 1))
    else:
        artist, album = "Various Artists", identification
    if not album:
        return folder, None
    artist = "Various Artists" if artist.casefold() in {"various", "various artists", "va"} else artist
    safe_artist = safe_component(artist) or "Unknown Artist"
    safe_album = safe_component(album) or "Unknown Album"

    unknown_output = "Unknown Artist" in folder.parts or folder.parent.name == "Unknown Artist"
    if not unknown_output:
        return folder, None

    destination = music_root / safe_artist / f"{safe_album} [{disc_id}]"
    if destination.exists() and destination != folder:
        raise SystemExit(f"Refusing to overwrite existing album directory: {destination}")
    tracks = []
    for path in folder.glob("*.flac"):
        track_match = re.match(r"(\d+)\s+-\s+.*\.flac$", path.name, re.IGNORECASE)
        if track_match:
            tracks.append((int(track_match.group(1)), path))
    tracks.sort(key=lambda item: item[0])
    if not tracks:
        return folder, None

    for number, path in tracks:
        title = f"Track {number:02d}"
        container_path = "/music/" + path.relative_to(music_root).as_posix()
        args = [
            "docker", "exec", container, "metaflac",
            "--remove-tag=ARTIST", "--remove-tag=ALBUMARTIST", "--remove-tag=ALBUM",
            "--remove-tag=TITLE", "--remove-tag=TRACKNUMBER", "--remove-tag=TRACKTOTAL",
            "--remove-tag=DISCNUMBER", "--remove-tag=COMPILATION", "--remove-tag=GENRE",
            f"--set-tag=ARTIST={safe_artist}", f"--set-tag=ALBUMARTIST={safe_artist}",
            f"--set-tag=ALBUM={album}", f"--set-tag=TITLE={title}",
            f"--set-tag=TRACKNUMBER={number:02d}", f"--set-tag=TRACKTOTAL={len(tracks):02d}",
            "--set-tag=DISCNUMBER=1", "--set-tag=COMPILATION=1",
            "--set-tag=GENRE=Christmas", container_path,
        ]
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        renamed = folder / f"{number:02d} - {title}.flac"
        if path != renamed:
            if renamed.exists():
                raise SystemExit(f"Refusing to overwrite track file: {renamed}")
            path.rename(renamed)

    cue_files, m3u_files = list(folder.glob("*.cue")), list(folder.glob("*.m3u"))
    for path in cue_files + m3u_files:
        text = path.read_text(errors="replace")
        text = re.sub(r"(\d+)\s+-\s+Unknown Track \d+\.flac",
                      lambda m: f"{int(m.group(1)):02d} - Track {int(m.group(1)):02d}.flac", text)
        text = re.sub(r"Unknown Track (\d+)",
                      lambda m: f"Track {int(m.group(1)):02d}", text)
        text = text.replace("Unknown Artist", safe_artist)
        path.write_text(text)
    (music_root / safe_artist).mkdir(parents=True, exist_ok=True)
    if destination != folder:
        folder.rename(destination)
    if cue_files:
        (destination / cue_files[0].name).rename(destination / f"{safe_album}.cue")
    if m3u_files:
        (destination / m3u_files[0].name).rename(destination / f"{safe_album}.m3u")
    return destination, (safe_artist, album, len(tracks))

def encode_opus_album(folder):
    tracks = sorted(folder.glob("*.flac"))
    if not tracks:
        raise RuntimeError(f"No FLAC tracks found in {folder}; refusing to claim an Opus conversion")
    for src in tracks:
        target = src.with_suffix(".opus")
        if target.exists():
            raise RuntimeError(f"Refusing to overwrite existing Opus track: {target}")

    mutagen_script = r'''import base64, sys
from mutagen.flac import FLAC
from mutagen.oggopus import OggOpus
src, dst = sys.argv[1:3]
original = FLAC(src)
encoded = OggOpus(dst)
if encoded.tags is None:
    encoded.add_tags()
encoded.tags.clear()
for key, values in (original.tags or {}).items():
    encoded[key] = [str(value) for value in values]
pictures = []
for picture in original.pictures:
    pictures.append(base64.b64encode(picture.write()).decode("ascii"))
if pictures:
    encoded["metadata_block_picture"] = pictures
encoded.save()
check = OggOpus(dst)
for key in ("TITLE", "ARTIST", "ALBUM", "TRACKNUMBER"):
    expected = (original.tags or {}).get(key)
    actual = (check.tags or {}).get(key)
    if expected and actual != expected:
        raise SystemExit(f"Tag verification failed for {key}: {actual!r} != {expected!r}")
if not check.info.length or check.info.length <= 0:
    raise SystemExit("Encoded Opus file has no readable audio duration")
'''
    pending = []
    finalized = []
    try:
        for src in tracks:
            target = src.with_suffix(".opus")
            temp = folder / f".{target.name}.{os.getpid()}.partial"
            container_src = "/music/" + src.relative_to(music_root).as_posix()
            container_temp = "/music/" + temp.relative_to(music_root).as_posix()
            pending.append((src, temp, target))
            subprocess.run([
                "docker", "exec", container, "ffmpeg", "-nostdin", "-hide_banner",
                "-loglevel", "error", "-i", container_src, "-map", "0:a:0",
                "-vn", "-c:a", "libopus", "-b:a", "128k", "-application", "audio",
                "-f", "opus", container_temp,
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            subprocess.run([
                "docker", "exec", container, "python3", "-c", mutagen_script,
                container_src, container_temp,
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        for src, temp, target in pending:
            temp.rename(target)
            finalized.append(target)
        for src, _, _ in pending:
            src.unlink()
    except Exception:
        for _, temp, _ in pending:
            temp.unlink(missing_ok=True)
        for target in finalized:
            target.unlink(missing_ok=True)
        raise

    for sidecar in list((folder / "extras").glob("*.cue")) + list((folder / "extras").glob("*.m3u")):
        text = sidecar.read_text(errors="replace")
        text = re.sub(r"(?i)\.flac(?=[\"\r\n]|$)", ".opus", text)
        sidecar.write_text(text)
    return len(tracks)

source, fallback = apply_freedb_fallback(source)
extras = source / "extras"
extras.mkdir(exist_ok=True)
(extras / ".ignore").touch(exist_ok=True)

for suffix in (".cue", ".m3u", ".log", ".toc", ".jpg", ".jpeg", ".png", ".webp", ".txt", ".json"):
    for sidecar in list(source.glob(f"*{suffix}")):
        if sidecar.name in {"NEEDS_PICARD.txt"}:
            continue
        if suffix == ".cue":
            content = sidecar.read_text(errors="replace")
            content = re.sub(r'FILE "((?!\.\./)[^"]+\.flac)"', r'FILE "../\1"', content)
            target_name = f"{safe_component(fallback[1])}.cue" if fallback else sidecar.name
        elif suffix == ".m3u":
            content = sidecar.read_text(errors="replace")
            content = "\n".join("../" + line if line.lower().endswith(".flac") and not line.startswith("../") else line
                                for line in content.splitlines()) + "\n"
            target_name = f"{safe_component(fallback[1])}.m3u" if fallback else sidecar.name
        elif suffix == ".log":
            target_name = "rip.log"
        elif suffix == ".toc":
            target_name = "disc.toc"
        else:
            target_name = sidecar.name
        target = extras / target_name
        if target.exists():
            target = extras / sidecar.name
        if suffix in {".cue", ".m3u"}:
            sidecar.write_text(content)
        sidecar.rename(target)

if fallback:
    artist, album, count = fallback
    (extras / "NEEDS_PICARD.txt").write_text(
        f"Album title from FreeDB: {album}\n"
        f"Album artist: {artist}\n"
        f"Track count: {count}\n"
        "Track names and individual artists were not available from the disc lookup.\n"
        "To identify them, open this album folder in MusicBrainz Picard, select the tracks, use Tools > Scan, review the matches, then save.\n"
    )

count = encode_opus_album(source)
print(f"Organized audio rip at {source}; encoded {count} tagged Opus tracks at 128 kbps; sidecars are in extras.")