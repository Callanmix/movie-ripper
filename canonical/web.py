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
from .env import load_env_file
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
        for name, href in (("Transcode", "/"), ("Library", "/library"),
                           ("Lookup", "/lookup"), ("Health", "/health")))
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
    poster = row.get("poster_path") or ""
    if poster.startswith("jellyfin:"):
        return "/poster/" + poster.split(":")[1]
    return None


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
                    cards.append(
                        f"<div class='card'>{img}<div class='t'>"
                        f"{html.escape(r['title'])}"
                        f"<div class='y'>{r.get('year') or ''} · {r['confidence']}</div>"
                        f"{badges}</div></div>")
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
            for name, url in (
                ("Jellyfin", os.environ.get("JELLYFIN_URL", "")),
                ("Seerr", os.environ.get("JELLYSEERR_URL", "")),
                ("Radarr", os.environ.get("RADARR_URL", "")),
                ("Sonarr", os.environ.get("SONARR_URL", "")),
                ("Review", "http://192.168.0.150:5005")))
        body = (f"<div class='bar'><a href='/health?refresh=1'>"
                f"<button type='button'>Refresh checks</button></a>"
                f"<span class='muted'>Last Jellyfin sync: "
                f"{html.escape(sync[0] if sync else 'never')}</span></div>"
                f"<p>{links}</p>"
                f"<div class='health'>{''.join(cards) or '<p class=muted>No open checks. Refresh to collect.</p>'}</div>")
        return Response(_page("Health", "Health", body),
                        mimetype="text/html")

    @app.get("/poster/<jellyfin_id>")
    def poster(jellyfin_id: str):
        from .jellyfin import JellyfinClient, cache_poster
        cache_dir = Path(os.environ.get(
            "POSTER_CACHE_DIR", "data/poster-cache"))
        cached = cache_dir / f"{jellyfin_id}.jpg"
        if not cached.exists():
            client = JellyfinClient(
                os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096"),
                os.environ.get("JELLYFIN_API_KEY", ""))
            try:
                cache_poster(client, jellyfin_id, cache_dir)
            except Exception:
                return Response("", status=404)
        return send_file(cached, mimetype="image/jpeg",
                         max_age=86400)
