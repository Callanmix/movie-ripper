"""Phase 3 dashboard pages: Library, Lookup, Health.

Registered into the existing station Flask app by dashboard.py.
Server-rendered, dark-first, no build step, no external assets.
Reads only the canonical DB; poster proxy keeps the Jellyfin API
key server-side. LAN-only assumption matches the existing dashboard.
"""

from __future__ import annotations

import html
import os
from pathlib import Path

from flask import Response, jsonify, request, send_file

from .db import open_canonical
from .env import load_env_file, reachable_url
from .queries import export_list, library, lookup

CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
 background:#101418;color:#e8edf2}
header{display:flex;gap:1rem;align-items:center;padding:.8rem 1.2rem;
 background:#171d24;border-bottom:1px solid #262f3a;flex-wrap:wrap}
header b{font-size:1.05rem}
nav a{color:#9fb4c8;text-decoration:none;margin-right:1rem}
nav a.on{color:#fff;font-weight:600}
main{padding:1.2rem;max-width:1400px;margin:0 auto}
.bar{display:flex;gap:.6rem;flex-wrap:wrap;margin-bottom:1rem;align-items:center}
input,select,button{background:#1c242e;color:#e8edf2;border:1px solid #33404f;
 border-radius:.5rem;padding:.55rem .8rem;font-size:1rem}
button{cursor:pointer}button:hover{background:#26313e}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:1rem}
.card{background:#171d24;border:1px solid #262f3a;border-radius:.7rem;overflow:hidden}
.card img{width:100%;aspect-ratio:2/3;object-fit:cover;background:#232c37;display:block}
.card .t{padding:.55rem .65rem;font-size:.92rem;line-height:1.3}
.card .y{color:#9fb4c8;font-size:.85rem}
.badge{display:inline-block;padding:.12rem .5rem;border-radius:1rem;font-size:.78rem;
 margin:.15rem .25rem .15rem 0;background:#26313e;color:#cfe0ef}
.badge.good{background:#173d2a;color:#9fe8c0}
.badge.warn{background:#4a3a12;color:#ffd98a}
.badge.bad{background:#4a1d1d;color:#ffb3b3}
table{width:100%;border-collapse:collapse}
td,th{padding:.45rem .6rem;border-bottom:1px solid #262f3a;text-align:left}
.muted{color:#9fb4c8}.big{font-size:1.6rem;font-weight:700}
.stats{display:flex;gap:1.4rem;flex-wrap:wrap;margin-bottom:1rem}
.stat{padding:1rem}.stat .big{font-size:2rem}.stat .sub{color:#9fb4c8;font-size:.88rem;margin-top:.25rem}
.health{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:1rem}
textarea{width:100%;min-height:8rem;background:#1c242e;color:#e8edf2;
 border:1px solid #33404f;border-radius:.5rem;padding:.6rem}
"""

JS_COPY = """
async function copyList(fmt){
  const q=new URLSearchParams(location.search);q.set('format',fmt);
  const r=await fetch('/api/library/export?'+q);const text=await r.text();
  const box=document.getElementById('copybox');box.value=text;box.select();
  try{await navigator.clipboard.writeText(text);
      document.getElementById('copystat').textContent='Copied '+text.split('\\n').length+' lines.';}
  catch(e){document.execCommand('copy');
      document.getElementById('copystat').textContent='Selected below - copy manually.';}
}
"""


def _page(title: str, active: str, body: str) -> str:
    nav = "".join(
        f'<a href="{href}" class="{"on" if name == active else ""}">{name}</a>'
        for name, href in (("Overview", "/overview"),
                           ("Library", "/library"),
                           ("Lookup", "/lookup"),
                           ("Transcode", "/transcode"),
                           ("Ripper", "/ripper"),
                           ("Drives", "/drives"),
                           ("Health", "/health"),
                           ("Settings", "/settings")))
    return (f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} - Ripper</title>"
            f"<style>{CSS}</style></head><body>"
            f"<header><b>Ripper</b><nav>{nav}</nav></header>"
            f"<main>{body}</main></body></html>")


def _badge_class(badge: str) -> str:
    if badge in ("In Jellyfin",):
        return "badge good"
    if "not in Jellyfin" in badge or badge in ("Pending review", "In sell pile"):
        return "badge warn"
    if badge in ("Missing from Jellyfin", "Not found"):
        return "badge bad"
    return "badge"


def _poster_url(row: dict) -> str | None:
    if row.get("id"):
        return f"/poster/title/{row['id']}"
    poster = row.get("poster_path") or ""
    if poster.startswith("jellyfin:"):
        return "/poster/" + poster.split(":")[1]
    return None


PLACEHOLDER = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='300' height='450'>"
    "<rect width='300' height='450' fill='#232c37'/>"
    "<text x='150' y='225' fill='#9fb4c8' font-family='sans-serif'"
    " font-size='20' text-anchor='middle'>No poster</text></svg>")


JS_SYNC = """
async function syncNow(){
  const el=document.getElementById('syncstat');
  el.textContent='Syncing…';
  try{
    const r=await fetch('/api/sync-now',{method:'POST'});
    const d=await r.json();
    el.textContent=d.skipped?d.skipped:
      'Sync done: '+(d.jellyfin&&d.jellyfin.fetched!=null?
        d.jellyfin.fetched+' Jellyfin movies':'see Health');
  }catch(e){el.textContent='Sync failed: '+e;}
}
"""


def _sync_interval() -> str:
    try:
        from .db import open_canonical
        from .settings import get_setting
        c = open_canonical()
        try:
            return get_setting(c, "sync_interval_minutes")
        finally:
            c.close()
    except Exception:
        return "15"


def register_canonical(app, cfg=None) -> None:
    load_env_file()

    def con():
        return open_canonical()

    @app.get("/library")
    def library_page():
        query = request.args.get("q") or None
        scope = request.args.get("scope", "jellyfin")
        sort = request.args.get("sort", "title")
        view = request.args.get("view", "grid")
        c = con()
        try:
            if scope == "file_only":
                rows = [dict(r) for r in c.execute(
                    "SELECT t.id,t.title,t.year,t.tmdb_id,t.poster_path,"
                    " NULL AS jellyfin_id, NULL AS missing_since,"
                    " 1 AS versions, NULL AS transcode_status"
                    " FROM titles t WHERE t.metadata_source='filesystem'"
                    " AND (? IS NULL OR lower(t.title) LIKE ?)"
                    " ORDER BY t.title LIMIT 1000",
                    (query, f"%{query.lower()}%" if query else None))]
            else:
                rows = library(c, query=query, sort=sort,
                               missing=(scope == "missing"),
                               duplicates_only=(scope == "duplicates"))
            stats = {
                "jellyfin": c.execute(
                    "SELECT COUNT(*) FROM jellyfin_items"
                    " WHERE missing_since IS NULL"
                    " AND path_local NOT LIKE '/config/%'").fetchone()[0],
                "file_only": c.execute(
                    "SELECT COUNT(*) FROM titles"
                    " WHERE metadata_source='filesystem'").fetchone()[0],
                "titles": c.execute(
                    "SELECT COUNT(*) FROM titles").fetchone()[0],
                "queued": c.execute(
                    "SELECT COUNT(*) FROM transcode_jobs"
                    " WHERE status='queued'").fetchone()[0],
            }
        finally:
            c.close()
        stat_html = "".join(
            f"<div><div class='big'>{v:,}</div>"
            f"<div class='muted'>{k.replace('_', ' ')}</div></div>"
            for k, v in stats.items())
        options = "".join(
            f"<option value='{v}'{' selected' if scope == v else ''}>{label}</option>"
            for v, label in (("jellyfin", "In Jellyfin"),
                             ("file_only", "File on disk, not in Jellyfin"),
                             ("missing", "Missing / tombstoned"),
                             ("duplicates", "Duplicate versions")))
        sorts = "".join(
            f"<option value='{v}'{' selected' if sort == v else ''}>{v}</option>"
            for v in ("title", "year", "added"))
        bar = (f"<form class='bar' method='get'>"
               f"<input name='q' placeholder='Search titles' "
               f"value='{html.escape(query or '')}'>"
               f"<select name='scope'>{options}</select>"
               f"<select name='sort'>{sorts}</select>"
               f"<select name='view'>"
               f"<option value='grid'{' selected' if view == 'grid' else ''}>grid</option>"
               f"<option value='list'{' selected' if view == 'list' else ''}>list</option>"
               f"</select><button>Apply</button>"
               f"<span class='muted'>{len(rows)} shown</span></form>"
               f"<div class='bar'><span>Copy list:</span>"
               + "".join(f"<button type='button' onclick=\"copyList('{f}')\">{f}</button>"
                         for f in ("plain", "csv", "tsv", "json"))
               + "<span id='copystat' class='muted'></span></div>"
               f"<textarea id='copybox' readonly placeholder='Copied list appears here'></textarea>")
        if view == "list":
            items = "".join(
                f"<tr><td>{html.escape(r['title'])}</td><td>{r.get('year') or ''}</td>"
                f"<td>{'missing' if r.get('missing_since') else 'in Jellyfin' if r.get('jellyfin_id') else 'file only'}</td>"
                f"<td>{r.get('transcode_status') or ''}</td></tr>" for r in rows)
            listing = f"<table><tr><th>Title</th><th>Year</th><th>Status</th><th>Transcode</th></tr>{items}</table>"
        else:
            cards = []
            for r in rows:
                poster = _poster_url(r)
                img = (f"<img loading='lazy' src='{poster}' alt=''>"
                       if poster else "<img alt=''>")
                badge = ("Missing" if r.get("missing_since")
                         else "In Jellyfin" if r.get("jellyfin_id")
                         else "File on disk, not in Jellyfin")
                cards.append(
                    f"<div class='card'>{img}<div class='t'>"
                    f"{html.escape(r['title'])}<div class='y'>{r.get('year') or ''}</div>"
                    f"<span class='{_badge_class(badge)}'>{badge}</span>"
                    + (f"<span class='badge'>{r['versions']} versions</span>"
                       if (r.get("versions") or 0) > 1 else "")
                    + "</div></div>")
            listing = f"<div class='grid'>{''.join(cards)}</div>"
        body = (f"<div class='stats'>{stat_html}</div>{bar}{listing}"
                f"<script>{JS_COPY}</script>")
        return Response(_page("Library", "Library", body),
                        mimetype="text/html")

    @app.get("/api/library/export")
    def library_export():
        fmt = request.args.get("format", "plain")
        query = request.args.get("q") or None
        c = con()
        try:
            scope = request.args.get("scope", "jellyfin")
            if scope == "file_only":
                rows = [dict(r) for r in c.execute(
                    "SELECT title, year, tmdb_id FROM titles"
                    " WHERE metadata_source='filesystem'"
                    " AND (? IS NULL OR lower(title) LIKE ?)"
                    " ORDER BY title",
                    (query, f"%{query.lower()}%" if query else None))]
            else:
                rows = library(c, query=query,
                               missing=(scope == "missing"),
                               duplicates_only=(scope == "duplicates"),
                               limit=5000)
            text = export_list(rows, fmt=fmt)
        finally:
            c.close()
        return Response(text, mimetype="text/plain")

    @app.get("/lookup")
    def lookup_page():
        query = request.args.get("q", "")
        result_html = ""
        if query:
            c = con()
            try:
                result = lookup(c, query)
            finally:
                c.close()
            if not result["results"]:
                result_html = ("<p><span class='badge bad'>Not found</span> "
                               "No match in Jellyfin, on disk, owned discs, "
                               "requests, or monitored lists.</p>")
            else:
                cards = []
                for r in result["results"]:
                    badges = "".join(
                        f"<span class='{_badge_class(b)}'>{html.escape(b)}</span>"
                        for b in r["badges"])
                    poster = _poster_url(r)
                    img = (f"<img loading='lazy' src='{poster}' alt=''>"
                           if poster else "<img alt=''>")
                    links = []
                    jf_url = os.environ.get("JELLYFIN_URL", "").rstrip("/")
                    if r.get("jellyfin_id") and jf_url:
                        links.append(
                            f"<a href='{jf_url}/web/index.html#!/details"
                            f"?id={html.escape(str(r['jellyfin_id']))}'"
                            f" target='_blank' rel='noopener'>Jellyfin</a>")
                    seerr_url = os.environ.get(
                        "JELLYSEERR_URL", "").rstrip("/")
                    if r.get("tmdb_id") and seerr_url:
                        links.append(
                            f"<a href='{seerr_url}/movie/{r['tmdb_id']}'"
                            f" target='_blank' rel='noopener'>Seerr</a>")
                    radarr_url = os.environ.get("RADARR_URL", "").rstrip("/")
                    if (r.get("external") or {}).get("radarr") and radarr_url:
                        links.append(
                            f"<a href='{radarr_url}/movie/"
                            f"{html.escape(str(r['external']['radarr']))}'"
                            f" target='_blank' rel='noopener'>Radarr</a>")
                    link_html = ("<div class='y'>" + " · ".join(links)
                                 + "</div>") if links else ""
                    cards.append(
                        f"<div class='card'>{img}<div class='t'>"
                        f"{html.escape(r['title'])}"
                        f"<div class='y'>{r.get('year') or ''} · {r['confidence']}</div>"
                        f"{badges}{link_html}</div></div>")
                result_html = f"<div class='grid'>{''.join(cards)}</div>"
        body = (f"<form class='bar' method='get'>"
                f"<input name='q' autofocus placeholder='Do I have…?' "
                f"value='{html.escape(query)}' style='flex:1;min-width:220px'>"
                f"<button>Look up</button></form>{result_html}")
        return Response(_page("Lookup", "Lookup", body),
                        mimetype="text/html")

    @app.get("/api/lookup")
    def lookup_api():
        c = con()
        try:
            return jsonify(lookup(c, request.args.get("q", "")))
        finally:
            c.close()

    @app.get("/health")
    def health_page():
        c = con()
        try:
            if request.args.get("refresh"):
                from .integrations import collect_health
                from .db import default_db_path
                collect_health(c, dict(os.environ), default_db_path())
            rows = [dict(r) for r in c.execute(
                "SELECT system, check_key, status, summary, detail,"
                " first_seen_at FROM health_checks"
                " WHERE resolved_at IS NULL AND status != 'ok'"
                " ORDER BY CASE status WHEN 'error' THEN 0"
                " WHEN 'warn' THEN 1 ELSE 2 END, system, check_key")]
            sync = c.execute(
                "SELECT finished_at, status FROM sync_runs"
                " WHERE source='jellyfin' ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            c.close()
        cards = []
        for r in rows:
            cls = {"error": "badge bad", "warn": "badge warn"}.get(
                r["status"], "badge good")
            cards.append(
                f"<div class='card'><div class='t'>"
                f"<span class='{cls}'>{html.escape(r['status'])}</span> "
                f"<b>{html.escape(r['system'])}</b> · "
                f"{html.escape(r['check_key'])}"
                f"<div style='margin-top:.4rem'>{html.escape(r['summary'] or '')}</div>"
                f"<div class='y'>since {html.escape(r['first_seen_at'] or '')}</div>"
                f"</div></div>")
        links = "".join(
            f"<a href='{url}' target='_blank' rel='noopener'>{name}</a> "
            for name, url in [x for x in (
                ("Jellyfin", os.environ.get("JELLYFIN_URL", "")),
                ("Seerr", os.environ.get("JELLYSEERR_URL", "")),
                ("Radarr", os.environ.get("RADARR_URL", "")),
                ("Sonarr", os.environ.get("SONARR_URL", "")),
                ) if x[1]])
        body = (f"<div class='bar'><a href='/health?refresh=1'>"
                f"<button type='button'>Refresh checks</button></a>"
                f"<button type='button' onclick='syncNow()'>Sync now</button>"
                f"<span id='syncstat' class='muted'>Last Jellyfin sync: "
                f"{html.escape(sync[0] if sync else 'never')} "
                f"(auto-sync every "
                f"{_sync_interval()} min; see Settings)</span></div>"
                f"<script>{JS_SYNC}</script>"
                f"<p>{links}</p>"
                f"<div class='health'>{''.join(cards) or '<p class=muted>No open checks. Refresh to collect.</p>'}</div>")
        return Response(_page("Health", "Health", body),
                        mimetype="text/html")


    @app.get("/overview")
    def overview_page():
        c = con()
        try:
            q = lambda sql: c.execute(sql).fetchone()[0]
            stats = [
                ("In Jellyfin", q("SELECT COUNT(*) FROM jellyfin_items WHERE missing_since IS NULL AND path_local NOT LIKE '/config/%'")),
                ("File only", q("SELECT COUNT(*) FROM titles WHERE metadata_source='filesystem'")),
                ("Titles", q("SELECT COUNT(*) FROM titles")),
                ("Discs", q("SELECT COUNT(*) FROM discs")),
                ("Rips", q("SELECT COUNT(*) FROM rips")),
                ("Transcode queued", q("SELECT COUNT(*) FROM transcode_jobs WHERE status='queued'")),
                ("Transcode done", q("SELECT COUNT(*) FROM transcode_jobs WHERE status='done'")),
                ("Health issues", q("SELECT COUNT(*) FROM health_checks WHERE resolved_at IS NULL AND status!='ok'")),
            ]
            recent = [dict(r) for r in c.execute(
                "SELECT title, year FROM titles ORDER BY id DESC LIMIT 12")]
            last_sync = c.execute(
                "SELECT MAX(finished_at) FROM sync_runs"
                " WHERE source='jellyfin' AND status='ok'").fetchone()[0]
            from .settings import get_int as _get_int
            stale_after = _get_int(c, "stale_after_minutes")
        finally:
            c.close()
        cards = "".join(
            f"<div class='card'><div class='t'><div class='big'>{v:,}</div>"
            f"<div class='muted'>{k}</div></div></div>" for k, v in stats)
        recent_html = "".join(
            f"<li>{html.escape(r['title'])} ({r.get('year') or ''})</li>"
            for r in recent)
        stale_banner = ""
        if last_sync:
            from datetime import datetime, timezone
            try:
                age_min = (datetime.now(timezone.utc)
                           - datetime.fromisoformat(last_sync)
                           ).total_seconds() / 60
                if age_min > stale_after:
                    stale_banner = (
                        f"<p><span class='badge warn'>Sync stale</span> "
                        f"Last Jellyfin sync {age_min:.0f} min ago "
                        f"(threshold {stale_after} min). "
                        f"<a href='/health'>Health</a></p>")
            except ValueError:
                pass
        else:
            stale_banner = ("<p><span class='badge warn'>Never synced</span>"
                            " <a href='/health'>Sync now</a></p>")
        body = (f"<p class='muted'>Library, ripping, transcoding and health at a glance. "
                f"Counts come from the canonical DB and auto-sync.</p>"
                f"{stale_banner}"
                f"<div class='health'>{cards}</div>"
                f"<h3>Recently added titles</h3><ul>{recent_html}</ul>")
        return Response(_page("Overview", "Overview", body),
                        mimetype="text/html")

    @app.get("/transcode")
    def transcode_page():
        body = """
        <div class='bar'>
          <button onclick="ctl('pause')">Pause queue</button>
          <button onclick="ctl('resume')">Resume queue</button>
          <button onclick="ctl('retry_failed')">Retry failed</button>
          <span id='stat' class='muted'>loading…</span>
        </div>
        <div id='tc'></div>
        <script>
        const fmt=b=>b==null?'—':(b/1e9).toFixed(1)+' GB';
        async function ctl(a){await fetch('/api/control',{method:'POST',
          headers:{'Content-Type':'application/json'},
          body:JSON.stringify({action:a})});load();}
        async function load(){
          const r=await fetch('/api/status');const d=await r.json();
          const w=d.worker;
          document.getElementById('stat').textContent=
            w.state+' · '+(w.temp_c??'—')+'°C · window '+
            (w.window.open?'open':'closed')+' '+w.window.start+'-'+w.window.end;
          let h="<div class='health'>";
          for(const [k,v] of Object.entries(d.counts))
            h+="<div class='card'><div class='t'><div class='big'>"+v+
               "</div><div class='muted'>"+k+"</div></div></div>";
          h+="</div>";
          if(d.current)h+="<h3>Now encoding</h3><p>"+d.current.title+
            " — "+d.current.progress.toFixed(1)+"% · "+
            (d.current.speed??'—')+"x · peak "+(d.current.peak_temp??'—')+"°C</p>";
          h+="<h3>Queue</h3><table><tr><th>Group</th><th>Files</th>"+
             "<th>Media hours</th><th>Wall hours</th><th>Size</th></tr>";
          for(const g of d.queue)h+="<tr><td>"+g.label+"</td><td>"+g.files+
            "</td><td>"+g.media_hours.toFixed(1)+"</td><td>"+
            g.wall_hours.toFixed(1)+"</td><td>"+fmt(g.bytes)+"</td></tr>";
          h+="</table><p class='muted'>Projected output "+
             fmt(d.eta.projected_out_bytes)+" · disk free "+
             fmt(d.eta.disk_free)+" · saved so far "+fmt(d.saved.saved)+"</p>";
          const rows=(title,items)=>{let t="<h3>"+title+"</h3><table>"+
            "<tr><th>Title</th><th>Status</th><th>Size</th><th>Out</th>"+
            "<th>Peak °C</th><th>Error</th></tr>";
            for(const j of items)t+="<tr><td>"+j.title+"</td><td>"+j.status+
              "</td><td>"+fmt(j.size)+"</td><td>"+fmt(j.out_size)+
              "</td><td>"+(j.peak_temp??'—')+"</td><td>"+(j.error||'')+
              "</td></tr>";return t+"</table>";};
          h+=rows('Recent',d.recent)+rows('Failed',d.failed);
          document.getElementById('tc').innerHTML=h;
        }
        load();setInterval(load,10000);
        </script>"""
        return Response(_page("Transcode", "Transcode", body),
                        mimetype="text/html")

    @app.get("/ripper")
    def ripper_page():
        import glob as _glob
        drives = sorted(_glob.glob("/dev/sr*") + _glob.glob("/dev/sg*"))
        c = con()
        try:
            q = lambda sql: c.execute(sql).fetchone()[0]
            stats = [
                ("Discs recorded", q("SELECT COUNT(*) FROM discs")),
                ("Rips recorded", q("SELECT COUNT(*) FROM rips")),
                ("Rips linked to title", q("SELECT COUNT(*) FROM rips WHERE title_id IS NOT NULL")),
                ("Owned discs", q("SELECT COUNT(*) FROM owned_discs")),
            ]
            recent = [dict(r) for r in c.execute(
                "SELECT r.id, r.status, r.started_at, r.raw_json, t.title, t.year"
                " FROM rips r LEFT JOIN titles t ON t.id=r.title_id"
                " ORDER BY r.id DESC LIMIT 15")]
        finally:
            c.close()
        cards = "".join(
            f"<div class='card'><div class='t'><div class='big'>{v:,}</div>"
            f"<div class='muted'>{k}</div></div></div>" for k, v in stats)
        drive_html = "".join(f"<span class='badge'>{d}</span>" for d in drives) or "<span class='muted'>No optical devices visible in this container (drive manager is Phase 4)</span>"
        def _label(r):
            if r['title']:
                return r['title']
            try:
                import json as _json
                meta = _json.loads(_json.loads(r['raw_json'] or '{}').get('metadata_json') or '{}')
                return meta.get('disc_label') or 'unknown disc'
            except Exception:
                return 'unknown disc'
        rows = "".join(
            f"<tr><td>{r['id']}</td><td>{html.escape(_label(r))}"
            f"{'' if r['title'] else (' <span class=badge>audio CD</span>' if _label(r)=='Audio CD' else ' <span class=badge>unlinked</span>')}</td>"
            f"<td>{r.get('year') or ''}</td><td>{html.escape(r['status'] or '')}</td>"
            f"<td>{html.escape(str(r['started_at'] or ''))}</td></tr>"
            for r in recent)
        body = f"""
        <div class='health'>{cards}</div>
        <h3>Optical devices</h3><p>{drive_html}</p>
        <h3>Rip workers</h3>
        <p class='muted'>Configured workers are always listed, running or
        not. A worker polls its drive and rips discs as they are inserted.
        <span id='ripstat'></span></p>
        <div id='ripworkers' class='health'></div>
        <h3>Recent rips</h3>
        <table><tr><th>#</th><th>Title</th><th>Year</th><th>Status</th><th>Started</th></tr>{rows}</table>
        <script>
        const esc=t=>String(t??'').replace(/[&<>"']/g,
          c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
        async function rip(action,worker,device){{
          if(!confirm(action+' '+worker+' ('+device+')?'))return;
          const r=await fetch('/api/ripping/'+action,{{method:'POST',
            headers:{{'Content-Type':'application/json'}},
            body:JSON.stringify({{worker:worker,device:device}})}});
          const d=await r.json().catch(()=>({{}}));
          if(!r.ok)alert(d.error||('Failed: HTTP '+r.status));
          load();
        }}
        async function load(){{
          const box=document.getElementById('ripworkers');
          try{{const r=await fetch('/api/ripping/status');const d=await r.json();
            document.getElementById('ripstat').textContent=
              d.offline?'Worker control is offline — showing configured workers.':
              (d.running??0)+' of '+(d.count??0)+' running.';
            const ws=d.workers||[];
            box.innerHTML=ws.length?ws.map(w=>{{
              const running=w.status==='running';
              const badge=running?"<span class='badge good'>running</span>":
                "<span class='badge'>stopped</span>";
              const present=w.device_present?
                "<span class='badge good'>drive present</span>":
                "<span class='badge warn'>drive not present</span>";
              const btn=(a,label,dis)=>"<button "+(dis?'disabled ':'')+
                "onclick=\"rip('"+a+"','"+esc(w.worker)+"','"+
                esc(w.device)+"')\">"+label+"</button>";
              return "<div class='card'><div class='t'><b>"+
                esc(w.worker)+"</b> "+badge+" "+present+
                "<div class='y'>"+esc(w.device)+
                (w.pid?' · pid '+esc(w.pid):'')+"</div>"+
                "<div class='bar' style='margin-top:.6rem'>"+
                btn('start','Start',running||d.offline)+
                btn('stop','Stop',!running)+
                btn('restart','Restart',d.offline)+
                "</div></div></div>";
            }}).join(''):
              "<p class='muted'>No workers configured. Set RIP_WORKERS.</p>";
          }}catch(e){{
            document.getElementById('ripstat').textContent=
              'Worker status unreachable.';
          }}
        }}
        load();setInterval(load,15000);
        </script>"""
        return Response(_page("Ripper", "Ripper", body),
                        mimetype="text/html")



    @app.get("/drives")
    def drives_page():
        body = """
        <h3>Drive manager</h3>
        <p class='muted'>Optical drives are discovered live; plug one in
        and it appears here mapped to the next free worker.
        <span id='dstat'></span></p>
        <div id='drives' class='health'></div>
        <script>
        const esc=t=>String(t??'').replace(/[&<>"]/g,
          c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
        async function act(url,payload){
          const r=await fetch(url,{method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify(payload)});
          const d=await r.json().catch(()=>({}));
          if(!r.ok)alert(d.error||('Failed: HTTP '+r.status));
          load();
        }
        async function mapDrive(identity,sel){
          await act('/api/drives/map',
            {identity:identity,worker:sel.value||null});
        }
        async function load(){
          const box=document.getElementById('drives');
          try{
            const r=await fetch('/api/drives');const d=await r.json();
            const ds=d.drives||[];
            document.getElementById('dstat').textContent=
              ds.filter(x=>x.status==='present').length+' present.';
            box.innerHTML=ds.length?ds.map(x=>{
              const present=x.status==='present';
              const badge=present?"<span class='badge good'>present</span>":
                "<span class='badge warn'>missing</span>";
              const opts=['','ripper-1','ripper-2','ripper-3','ripper-4']
                .map(w=>"<option value='"+w+"'"+
                  (x.mapped_worker===w?' selected':'')+">"+
                  (w||'unmapped')+"</option>").join('');
              return "<div class='card'><div class='t'><b>"+
                esc(x.label||x.identity)+"</b> "+badge+
                "<div class='y'>"+esc(x.device_path||'')+
                (x.sg_path?' · '+esc(x.sg_path):'')+"</div>"+
                "<div class='y muted'>"+esc(x.identity)+"</div>"+
                "<div class='bar' style='margin-top:.6rem'>"+
                "<select onchange=\"mapDrive('"+esc(x.identity)+
                "',this)\">"+opts+"</select> "+
                (present&&x.mapped_worker?
                  "<button onclick=\"act('/api/ripping/start',{worker:'"+
                  esc(x.mapped_worker)+"',device:'"+esc(x.device_path)+
                  "'})\">Start</button> "+
                  "<button onclick=\"act('/api/ripping/stop',{worker:'"+
                  esc(x.mapped_worker)+"'})\">Stop</button> ":"")+
                (present?
                  "<button onclick=\"act('/api/drives/eject',{device:'"+
                  esc(x.device_path)+"'})\">Eject</button>":"")+
                "</div></div></div>";
            }).join(''):
              "<p class='muted'>No drives discovered yet.</p>";
          }catch(e){
            document.getElementById('dstat').textContent=
              'Drive list unreachable.';
          }
        }
        load();setInterval(load,15000);
        </script>"""
        return Response(_page("Drives", "Drives", body),
                        mimetype="text/html")

    @app.get("/api/drives")
    def api_drives():
        from .db import default_db_path
        from .drives import export_registry, sync_registry
        c = con()
        try:
            drives = sync_registry(c)
            export_registry(c, default_db_path())
        finally:
            c.close()
        return jsonify({"drives": drives})

    @app.post("/api/drives/map")
    def api_drives_map():
        from .db import default_db_path
        from .drives import export_registry, map_drive
        data = request.get_json(silent=True) or {}
        c = con()
        try:
            drive = map_drive(c, data.get("identity", ""),
                              data.get("worker") or None,
                              data.get("label"))
            export_registry(c, default_db_path())
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            c.close()
        return jsonify({"drive": drive})


    @app.post("/api/sync-now")
    def sync_now():
        from .scheduler import run_sync_cycle
        c = con()
        try:
            report = run_sync_cycle(
                c, trigger_scan=bool(request.args.get("scan")))
        finally:
            c.close()
        return jsonify(report)

    @app.route("/settings", methods=["GET", "POST"])
    def settings_page():
        from .settings import DEFAULTS, all_settings, set_setting
        c = con()
        try:
            message = ""
            if request.method == "POST":
                for key in DEFAULTS:
                    value = request.form.get(key)
                    if value is not None and value.strip() != "":
                        set_setting(c, key, value.strip())
                c.commit()
                message = "Saved. Scheduler picks changes up next cycle."
            values = all_settings(c)
        finally:
            c.close()
        labels = {
            "sync_interval_minutes": "Auto-sync interval (minutes)",
            "stale_after_minutes": "Sync stale warning after (minutes)",
            "alerts_enabled": "Discord health alerts (true/false)",
            "alert_cooldown_minutes": "Alert repeat cooldown (minutes)",
            "scan_before_sync": "Trigger Jellyfin scan before sync (true/false)",
            "backup_interval_days": "Canonical DB backup every (days)",
            "alerts_muted": "Muted alerts (e.g. radarr:*,sonarr:*)",
        }
        fields = "".join(
            f"<p><label>{labels[key]}<br>"
            f"<input name='{key}' value='{html.escape(values[key])}'>"
            f"</label></p>" for key in labels)
        services = "".join(
            f"<tr><td>{name}</td><td>{'configured' if os.environ.get(key) else 'not set'}</td></tr>"
            for name, key in (("Jellyfin", "JELLYFIN_API_KEY"),
                              ("Seerr", "JELLYSEERR_API_KEY"),
                              ("Radarr", "RADARR_API_KEY"),
                              ("Sonarr", "SONARR_API_KEY"),
                              ("Discord alerts", "DISCORD_WEBHOOK_URL"),
                              ("TMDB", "TMDB_API_KEY")))
        body = (f"{'<p><span class=badge>' + html.escape(message) + '</span></p>' if message else ''}"
                f"<form method='post'>{fields}"
                f"<button>Save settings</button></form>"
                f"<h3>Connections (keys stay server-side)</h3>"
                f"<table><tr><th>Service</th><th>Status</th></tr>"
                f"{services}</table>")
        return Response(_page("Settings", "Settings", body),
                        mimetype="text/html")

    @app.get("/poster/title/<int:title_id>")
    def poster_title(title_id: int):
        c = con()
        try:
            row = c.execute(
                "SELECT ji.path_local, ji.jellyfin_id FROM jellyfin_items ji"
                " WHERE ji.title_id=? AND ji.missing_since IS NULL LIMIT 1",
                (title_id,)).fetchone()
            if row is None:
                row = c.execute(
                    "SELECT f.path, NULL FROM files f WHERE f.title_id=?"
                    " AND f.role='feature' LIMIT 1", (title_id,)).fetchone()
        finally:
            c.close()
        if row and row[0]:
            folder = Path(row[0]).parent
            for name in ("poster.jpg", "folder.jpg", "poster.png",
                         "folder.png", "cover.jpg"):
                candidate = folder / name
                try:
                    if candidate.is_file() and candidate.stat().st_size > 0:
                        return send_file(candidate, max_age=86400)
                except OSError:
                    pass
        if row and row[1]:
            return poster(row[1])
        return Response(PLACEHOLDER, mimetype="image/svg+xml")

    @app.get("/poster/<jellyfin_id>")
    def poster(jellyfin_id: str):
        from .jellyfin import JellyfinClient, cache_poster
        cache_dir = Path(os.environ.get(
            "POSTER_CACHE_DIR", "data/poster-cache"))
        cached = cache_dir / f"{jellyfin_id}.jpg"
        if not cached.exists():
            client = JellyfinClient(
                reachable_url(os.environ.get(
                    "JELLYFIN_URL", "http://127.0.0.1:8096")),
                os.environ.get("JELLYFIN_API_KEY", ""))
            try:
                cache_poster(client, jellyfin_id, cache_dir)
            except Exception:
                return Response(PLACEHOLDER, mimetype="image/svg+xml")
        return send_file(cached, mimetype="image/jpeg",
                         max_age=86400)
