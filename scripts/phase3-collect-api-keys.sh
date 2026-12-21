#!/usr/bin/env bash
# Phase 3 step 3.0: collect existing API keys from each service's own
# config on houseserver and write them straight into the ripper .env.
# Values are NEVER printed; output shows source, length, sha256 prefix,
# and a live verification status per service.
# Sources:
#   Radarr/Sonarr: ~/services/arr/<app>/config.xml  <ApiKey>
#   Seerr:         ~/services/arr/seerr/settings.json  main.apiKey
#   Jellyfin:      ~/services/jellyfin/config/data/jellyfin.db  ApiKeys
# Usage: bash phase3-collect-api-keys.sh | tee phase3-keys.txt
set -euo pipefail
python3 - <<'PY'
import hashlib, json, os, re, shutil, sqlite3, sys, urllib.error
import urllib.request, xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

HOME = Path.home()
ENV_FILE = HOME / "services/ripper/.env"
found = {}   # env name -> (value, source description)

def note(name, value, source):
    if value and str(value).strip():
        found[name] = (str(value).strip(), source)

# Radarr / Sonarr config.xml
for app, env_name in [("radarr", "RADARR_API_KEY"),
                      ("sonarr", "SONARR_API_KEY")]:
    cfg = HOME / f"services/arr/{app}/config.xml"
    if cfg.exists():
        try:
            root = ET.parse(cfg).getroot()
            for el in root.iter():
                if el.tag.lower().endswith("apikey") and el.text:
                    note(env_name, el.text, str(cfg))
        except Exception as e:
            print(f"{app}: could not parse {cfg}: {e}")
    else:
        print(f"{app}: {cfg} absent")

# Seerr settings.json (recursive apiKey search, prefer main.apiKey)
cfg = HOME / "services/arr/seerr/settings.json"
if cfg.exists():
    try:
        data = json.loads(cfg.read_text(errors="replace"))
        main = (data.get("main") or {}).get("apiKey")
        if main:
            note("JELLYSEERR_API_KEY", main, f"{cfg} main.apiKey")
        else:
            stack = [data]
            while stack:
                cur = stack.pop()
                if isinstance(cur, dict):
                    for k, v in cur.items():
                        if k.lower() == "apikey" and isinstance(v, str) and v:
                            note("JELLYSEERR_API_KEY", v, str(cfg))
                            stack = []
                            break
                        stack.append(v)
                elif isinstance(cur, list):
                    stack.extend(cur)
    except Exception as e:
        print(f"seerr: could not parse {cfg}: {e}")
else:
    print(f"seerr: {cfg} absent")

# Jellyfin ApiKeys table in its config DB
jf_dbs = sorted((HOME / "services/jellyfin/config").rglob("jellyfin.db"))
if not jf_dbs:
    print("jellyfin: no jellyfin.db found under ~/services/jellyfin/config")
for db in jf_dbs:
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        table = next((t for t in tables if t.lower() == "apikeys"), None)
        if not table:
            print(f"jellyfin: {db} has no ApiKeys table")
            con.close()
            continue
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        token_col = next((c for c in cols
                          if c.lower() in ("accesstoken", "token", "apikey")),
                         None)
        if not token_col:
            print(f"jellyfin: ApiKeys columns {cols}, no token column")
            con.close()
            continue
        name_col = next((c for c in cols if c.lower() == "name"), None)
        date_col = next((c for c in cols
                         if "date" in c.lower() or "created" in c.lower()),
                        None)
        select = f'"{token_col}"' + (f', "{name_col}"' if name_col else "")
        order = f' ORDER BY "{date_col}" DESC' if date_col else ""
        rows = con.execute(
            f'SELECT {select} FROM "{table}"{order}').fetchall()
        con.close()
        print(f"jellyfin: {len(rows)} API key(s) in {db}"
              + (f", names: {[r[1] for r in rows]}" if name_col else ""))
        if rows:
            note("JELLYFIN_API_KEY", rows[0][0],
                 f"{db} ApiKeys (newest)")
        break
    except Exception as e:
        print(f"jellyfin: could not read {db}: {e}")

URLS = {
    "JELLYFIN_URL": "http://127.0.0.1:8096",
    "JELLYSEERR_URL": "http://192.168.0.150:5055",
    "RADARR_URL": "http://192.168.0.150:7878",
    "SONARR_URL": "http://192.168.0.150:8989",
}

print("\n== collected (values not shown) ==")
for name in ["JELLYFIN_API_KEY", "JELLYSEERR_API_KEY",
             "RADARR_API_KEY", "SONARR_API_KEY"]:
    if name in found:
        value, source = found[name]
        fp = hashlib.sha256(value.encode()).hexdigest()[:8]
        print(f"  {name}: found len={len(value)} sha256:{fp} from {source}")
    else:
        print(f"  {name}: NOT FOUND (create/copy it in that app's settings)")

if not found:
    sys.exit("nothing collected; .env left untouched")

# Upsert into ripper .env with backup + atomic replace, mode 600
if not ENV_FILE.exists():
    sys.exit(f"{ENV_FILE} absent; refusing to create it here")
stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
backup = ENV_FILE.with_name(f".env.bak-phase3-{stamp}")
shutil.copy2(ENV_FILE, backup)
os.chmod(backup, 0o600)
print(f"\nenv backup: {backup}")

updates = dict(URLS)
updates.update({k: v for k, (v, _s) in found.items()})
lines = ENV_FILE.read_text(errors="replace").splitlines()
seen = set()
out = []
for line in lines:
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", line)
    if m and m.group(1) in updates:
        out.append(f"{m.group(1)}={updates[m.group(1)]}")
        seen.add(m.group(1))
    else:
        out.append(line)
missing = [k for k in updates if k not in seen]
if missing:
    out.append("")
    out.append("# Phase 3 existing-stack integration (collected "
               f"{stamp}, values from each service's own config)")
    for k in missing:
        out.append(f"{k}={updates[k]}")
tmp = ENV_FILE.with_name(".env.phase3-tmp")
tmp.write_text("\n".join(out) + "\n")
os.chmod(tmp, 0o600)
tmp.replace(ENV_FILE)
os.chmod(ENV_FILE, 0o600)
print(f"updated {ENV_FILE}: {', '.join(sorted(updates))}")

# Verify each collected key live (GET only, status codes only)
print("\n== verify ==")
def probe(url, headers):
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            r.read(200_000)
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None

checks = [
    ("JELLYFIN_API_KEY", URLS["JELLYFIN_URL"] + "/Library/VirtualFolders",
     lambda k: {"Authorization": f'MediaBrowser Token="{k}"'}),
    ("JELLYSEERR_API_KEY", URLS["JELLYSEERR_URL"] + "/api/v1/request?take=1",
     lambda k: {"X-Api-Key": k}),
    ("RADARR_API_KEY", URLS["RADARR_URL"] + "/api/v3/system/status",
     lambda k: {"X-Api-Key": k}),
    ("SONARR_API_KEY", URLS["SONARR_URL"] + "/api/v3/system/status",
     lambda k: {"X-Api-Key": k}),
]
ok = True
for name, url, hdr in checks:
    if name not in found:
        print(f"  {name}: skipped (not found)")
        ok = False
        continue
    code = probe(url, hdr(found[name][0]))
    print(f"  {name}: HTTP {code}")
    ok = ok and code == 200
print("KEYS_OK" if ok else "KEYS_INCOMPLETE see above")
PY
