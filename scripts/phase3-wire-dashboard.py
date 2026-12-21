#!/usr/bin/env python3
"""Idempotently wire Phase 3 pages into the existing dashboard.

Inserts only; preserves Callan's station/dashboard.py edits.
Run from repo root on the laptop, then commit the touched files.
"""
from pathlib import Path

root = Path(__file__).resolve().parent.parent

dash = root / "station" / "dashboard.py"
s = dash.read_text()
if "register_canonical" not in s:
    marker = "    return app\n\n\ndef serve("
    assert marker in s, "dashboard.py return-app marker not found"
    s = s.replace(marker, """    try:
        from canonical.web import register_canonical
        register_canonical(app, cfg)
    except Exception:
        import traceback
        traceback.print_exc()

    return app


def serve(""", 1)
    dash.write_text(s)
    print("dashboard.py wired")
else:
    print("dashboard.py already wired")

compose = root / "docker-compose.yml"
s = compose.read_text()
if "CANONICAL_DB_PATH" not in s:
    s = s.replace(
        "      - ./config.toml:/app/config.toml:ro\n",
        "      - ./config.toml:/app/config.toml:ro\n"
        "      - ./data:/app/data\n", 1)
    s = s.replace(
        "      - DISCORD_WEBHOOK_URL=${DISCORD_WEBHOOK_URL:-}\n",
        "      - DISCORD_WEBHOOK_URL=${DISCORD_WEBHOOK_URL:-}\n"
        "      - CANONICAL_DB_PATH=/app/data/canonical.db\n"
        "      - POSTER_CACHE_DIR=/app/data/poster-cache\n"
        "      - JELLYFIN_URL=${JELLYFIN_URL:-http://192.168.0.150:8096}\n"
        "      - JELLYFIN_API_KEY=${JELLYFIN_API_KEY:-}\n"
        "      - JELLYSEERR_URL=${JELLYSEERR_URL:-}\n"
        "      - JELLYSEERR_API_KEY=${JELLYSEERR_API_KEY:-}\n"
        "      - RADARR_URL=${RADARR_URL:-}\n"
        "      - RADARR_API_KEY=${RADARR_API_KEY:-}\n"
        "      - SONARR_URL=${SONARR_URL:-}\n"
        "      - SONARR_API_KEY=${SONARR_API_KEY:-}\n", 1)
    compose.write_text(s)
    print("docker-compose.yml wired")
else:
    print("docker-compose.yml already wired")

index = root / "station" / "static" / "index.html"
if index.exists():
    s = index.read_text()
    if "phase3-nav" not in s and "</body>" in s:
        nav = ('<div id="phase3-nav" style="position:fixed;top:0;right:0;'
               'z-index:99;background:#171d24;padding:.5rem .9rem;'
               'border-radius:0 0 0 .6rem;font-family:system-ui">'
               '<a href="/library" style="color:#cfe0ef;margin-right:1rem">Library</a>'
               '<a href="/lookup" style="color:#cfe0ef;margin-right:1rem">Lookup</a>'
               '<a href="/health" style="color:#cfe0ef">Health</a></div>')
        index.write_text(s.replace("</body>", nav + "</body>", 1))
        print("index.html nav added")
    else:
        print("index.html nav already present or no </body>")
dockerfile = root / "Dockerfile"
if dockerfile.exists():
    s = dockerfile.read_text()
    if "COPY canonical" not in s:
        assert "COPY station /app/station" in s
        s = s.replace("COPY station /app/station",
                      "COPY station /app/station\nCOPY canonical /app/canonical", 1)
        dockerfile.write_text(s)
        print("Dockerfile wired")
    else:
        print("Dockerfile already wired")
print("WIRE_OK")
