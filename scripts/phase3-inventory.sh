#!/usr/bin/env bash
# Phase 3 step 3.0 read-only inventory: existing stack (Jellyfin,
# Jellyseerr, Radarr, Sonarr), ripper containers, DBs, library folders.
# Run on houseserver. GET requests and read-only DB opens only.
# Prints key NAMES and presence only, never secret values.
# Usage: bash phase3-inventory.sh | tee phase3-inventory.txt
set -u
python3 - <<'PY'
import json, os, re, shutil, sqlite3, subprocess, sys
import urllib.error, urllib.request
from pathlib import Path

HOME = Path.home()
RIPPER = Path(os.environ.get("RIPPER_ROOT", HOME / "services/ripper"))
MEDIA = Path(os.environ.get("MEDIA_ROOT", "/mnt/jellyfin"))
blockers = []

def section(title):
    print(f"\n== {title} ==")

def run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, f"error: {e}"

# --- env: load only the keys Phase 3 needs, report presence, never values
WANTED = ["JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYSEERR_URL",
          "JELLYSEERR_API_KEY", "RADARR_URL", "RADARR_API_KEY",
          "SONARR_URL", "SONARR_API_KEY", "TMDB_API_KEY",
          "DISCORD_WEBHOOK_URL"]
env = {}
env_file = RIPPER / ".env"
if os.access(env_file, os.R_OK):
    for line in env_file.read_text(errors="replace").splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line.strip())
        if m and m.group(1) in WANTED:
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
for k in WANTED:
    env.setdefault(k, os.environ.get(k, ""))

section("date / host / queue state")
rc, out = run(["bash", "-c", "date -Is; hostname; id"])
print(out.strip())
pause = RIPPER / "data/station/PAUSE"
print(f"transcode PAUSE file ({pause}): {'PRESENT (paused)' if pause.exists() else 'absent'}")

section("phase 3 env keys in ripper .env (presence only)")
print(f"env file: {env_file} readable={os.access(env_file, os.R_OK)}")
for k in WANTED:
    print(f"  {k}: {'set' if env.get(k) else 'MISSING'}")
    if k.endswith("_API_KEY") and not env.get(k):
        blockers.append(f"{k} not set in ripper .env")

URLS = {
    "jellyfin": env["JELLYFIN_URL"] or "http://127.0.0.1:8096",
    "jellyseerr": env["JELLYSEERR_URL"] or "http://192.168.0.150:5055",
    "radarr": env["RADARR_URL"] or "http://192.168.0.150:7878",
    "sonarr": env["SONARR_URL"] or "http://192.168.0.150:8989",
}
for name, url in URLS.items():
    print(f"  {name} url: {url.split('?')[0]}")

# --- docker: matching containers, mounts, env NAMES only
section("docker containers (media stack)")
rc, out = run(["docker", "ps", "-a", "--format",
               "{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"])
if rc != 0:
    print(out.strip() or "docker not accessible")
    blockers.append("docker not accessible to inventory user")
else:
    pat = re.compile(r"jellyfin|jellyseerr|seerr|radarr|sonarr|ripper|"
                     r"makemkv|whipper|review", re.I)
    names = []
    for line in out.splitlines():
        if pat.search(line):
            print(" ", line)
            names.append(line.split("\t")[0])
    if not names:
        print("  (no matching containers found)")
    for name in names:
        rc, out = run(["docker", "inspect", name])
        if rc != 0:
            continue
        try:
            info = json.loads(out)[0]
        except Exception:
            continue
        mounts = [f"{m.get('Source')}->{m.get('Destination')}"
                  for m in info.get("Mounts", [])]
        env_names = sorted({e.split("=", 1)[0]
                            for e in info.get("Config", {}).get("Env", [])})
        print(f"  [{name}] mounts: {'; '.join(mounts) or 'none'}")
        print(f"  [{name}] env names: {', '.join(env_names)}")

section("listening ports (relevant)")
rc, out = run(["ss", "-tln"])
for line in out.splitlines():
    if re.search(r":(5005|5055|7878|8000|8010|8088|8096|8989)\b", line):
        print(" ", line.strip())

# --- databases: sizes, table counts, quick_check, read-only
section("databases")
candidates = [
    RIPPER / "data/station/station.db",
    HOME / "services/movie-ripper/v2/system/database/media-ripper-queue.db",
    HOME / "services/movie-ripper/v2/system/database/media.db",
]
seen = set()
for path in candidates:
    if path in seen:
        continue
    seen.add(path)
    if not path.exists():
        print(f"-- {path} (absent)")
        continue
    print(f"-- {path} ({path.stat().st_size} bytes)")
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        print("   quick_check:", con.execute("PRAGMA quick_check").fetchone()[0])
        print("   journal_mode:", con.execute("PRAGMA journal_mode").fetchone()[0])
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for t in tables:
            n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            print(f"   {t}: {n}")
        con.close()
    except Exception as e:
        print(f"   error: {e}")
        blockers.append(f"DB unreadable: {path}")

# --- library folders
section("library folders")
for rel in ["Media/Movies", "Media/Shows", "Media/Music",
            "Media-hevc", "Media-originals"]:
    p = MEDIA / rel
    if p.is_dir():
        try:
            entries = list(p.iterdir())
            dirs = sum(1 for e in entries if e.is_dir())
            print(f"  {p}: {len(entries)} entries ({dirs} folders)")
        except Exception as e:
            print(f"  {p}: error {e}")
    else:
        print(f"  {p}: absent")
for rel in ["services/movie-ripper/v2/output/pending_review",
            "services/movie-ripper/v2/output/partial_recovery",
            "services/movie-ripper/output/pending_review",
            "services/movie-ripper/output/partial_recovery"]:
    p = HOME / rel
    if p.is_dir():
        print(f"  {p}: {len(list(p.iterdir()))} entries")
rc, out = run(["df", "-h", str(MEDIA)])
print(out.strip())

# --- HTTP probes (GET only)
def probe(name, url, headers=None):
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read(2_000_000)
            return resp.status, body
    except urllib.error.HTTPError as e:
        return e.code, e.read(200_000)
    except Exception as e:
        return None, str(e).encode()

def as_json(body):
    try:
        return json.loads(body)
    except Exception:
        return None

section("jellyfin")
code, body = probe("jellyfin", URLS["jellyfin"] + "/System/Info/Public")
data = as_json(body)
print(f"  /System/Info/Public -> {code} "
      f"{(data or {}).get('ServerName','')} {(data or {}).get('Version','')}".strip())
if code != 200:
    blockers.append(f"Jellyfin public info probe failed ({code})")
if env["JELLYFIN_API_KEY"]:
    h = {"Authorization": f'MediaBrowser Token="{env["JELLYFIN_API_KEY"]}"'}
    code, body = probe("jellyfin", URLS["jellyfin"] + "/Library/VirtualFolders", h)
    folders = as_json(body) or []
    print(f"  /Library/VirtualFolders -> {code}")
    for f in folders if isinstance(folders, list) else []:
        print(f"    library: {f.get('Name')} type={f.get('CollectionType')} "
              f"id={f.get('ItemId')} locations={f.get('Locations')}")
    code, body = probe(
        "jellyfin",
        URLS["jellyfin"] + "/Items?Recursive=true&IncludeItemTypes=Movie&Limit=0", h)
    data = as_json(body) or {}
    print(f"  movie count (all libraries) -> {code} "
          f"TotalRecordCount={data.get('TotalRecordCount')}")
    if code != 200:
        blockers.append(f"Jellyfin authenticated probe failed ({code})")

section("jellyseerr")
code, body = probe("jellyseerr", URLS["jellyseerr"] + "/api/v1/status")
data = as_json(body) or {}
print(f"  /api/v1/status -> {code} version={data.get('version')}")
if env["JELLYSEERR_API_KEY"]:
    h = {"X-Api-Key": env["JELLYSEERR_API_KEY"]}
    code, body = probe("jellyseerr",
                       URLS["jellyseerr"] + "/api/v1/request?take=1", h)
    data = as_json(body) or {}
    print(f"  /api/v1/request -> {code} "
          f"total={(data.get('pageInfo') or {}).get('results')}")

for name in ["radarr", "sonarr"]:
    section(name)
    key = env[f"{name.upper()}_API_KEY"]
    h = {"X-Api-Key": key} if key else {}
    code, body = probe(name, URLS[name] + "/api/v3/system/status", h)
    data = as_json(body) or {}
    print(f"  /api/v3/system/status -> {code} version={data.get('version')} "
          f"app={data.get('appName')}")
    if key and code == 200:
        kind = "movie" if name == "radarr" else "series"
        code, body = probe(name, f"{URLS[name]}/api/v3/{kind}", h)
        items = as_json(body) or []
        if isinstance(items, list):
            monitored = sum(1 for i in items if i.get("monitored"))
            extra = ""
            if name == "radarr":
                extra = f" hasFile={sum(1 for i in items if i.get('hasFile'))}"
            print(f"  {kind}: total={len(items)} monitored={monitored}{extra}")
        code, body = probe(name, URLS[name] + "/api/v3/queue/status", h)
        data = as_json(body) or {}
        print(f"  queue: total={data.get('totalCount')} "
              f"errors={data.get('errors')} warnings={data.get('warnings')}")
        code, body = probe(name, URLS[name] + "/api/v3/health", h)
        health = as_json(body) or []
        if isinstance(health, list):
            kinds = sorted({str(x.get('type')) for x in health})
            print(f"  health entries: {len(health)} types={kinds}")

section("summary / blockers for step 3.0")
if blockers:
    for b in blockers:
        print(f"  BLOCKER: {b}")
else:
    print("  no blockers detected by inventory")
print("\n== done ==")
PY
