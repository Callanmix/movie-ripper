"""Dashboard pages: Overview, Library, Lookup, Add Video,
Transcode, Ripper, Health, Settings, plus a hidden /styleguide.

Registered into the existing station Flask app by dashboard.py.
Server-rendered, no build step, no external assets. Reads the
canonical DB; poster proxy keeps the Jellyfin API key server-side.
LAN-only assumption matches the existing dashboard.

Design system (Dec 21, 2026): a tiny local system borrowed in spirit
from Grafana/Cloudscape/Carbon -- tokens + named components, not a
framework. Rules that keep it coherent:
  * Every page: page-head (title, subtitle, actions), then sections.
  * A section is a header row (title + meta + actions) over a panel.
  * Status is a badge, never bare text. Key facts are label:value
    rows (.kv), never sentences. Explanations go in subtitles or
    <details>, not paragraphs.
  * No inline event handlers. Buttons carry data-action/data-* and
    one delegated listener per page wires them. (Inline handlers
    with nested quotes silently killed the old Drives page script.)
  * JS-rendered lists also server-render their initial state where
    the data is local, so a failed fetch degrades to stale data
    with an error note, not an empty page.
"""

from __future__ import annotations

import html
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from flask import Response, jsonify, redirect, request, send_file

from .db import open_canonical
from .env import load_env_file, reachable_url
from .queries import export_list, library, lookup

CSS = """
:root{
 --bg:#101418;--surface:#171d24;--surface2:#1c242e;--surface3:#26313e;
 --border:#262f3a;--border2:#33404f;--text:#e8edf2;--muted:#9fb4c8;
 --accent:#5ea8e8;--accent-text:#0b1520;
 --ok-bg:#173d2a;--ok:#9fe8c0;--warn-bg:#4a3a12;--warn:#ffd98a;
 --bad-bg:#4a1d1d;--bad:#ffb3b3;--info-bg:#1d3350;--info:#b9d7f5;
 --radius:.7rem;--radius-s:.5rem;--gap:1rem;
 --font:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
 --mono:ui-monospace,'Cascadia Mono',Consolas,monospace;
 color-scheme:dark}
html[data-theme='light']{
 --bg:#f4f6f8;--surface:#ffffff;--surface2:#eef2f6;--surface3:#e2e9f0;
 --border:#d7dfe7;--border2:#b9c6d3;--text:#16202a;--muted:#51657a;
 --accent:#1464b8;--accent-text:#ffffff;
 --ok-bg:#d9f2e2;--ok:#14663a;--warn-bg:#fbeecd;--warn:#7a5a08;
 --bad-bg:#fbdddd;--bad:#8f1d1d;--info-bg:#dcebfd;--info:#174a7c;
 color-scheme:light}
*{box-sizing:border-box}
body{margin:0;font-family:var(--font);background:var(--bg);
 color:var(--text);line-height:1.45}
a{color:var(--accent)}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
header{position:sticky;top:0;z-index:10;display:flex;gap:1rem;
 align-items:center;padding:.6rem 1.2rem;background:var(--surface);
 border-bottom:1px solid var(--border);flex-wrap:wrap}
header .brand{font-weight:700;font-size:1.05rem;color:var(--text);
 text-decoration:none}
nav{display:flex;gap:.25rem;flex-wrap:wrap;align-items:center}
nav a{color:var(--muted);text-decoration:none;padding:.35rem .7rem;
 border-radius:2rem}
nav a:hover{background:var(--surface2);color:var(--text)}
nav a.on{background:var(--surface3);color:var(--text);font-weight:600}
nav .sep{width:1px;height:1.2rem;background:var(--border2);margin:0 .35rem}
.header-status{margin-left:auto;display:flex;gap:.5rem;align-items:center}
main{padding:1.2rem;max-width:1400px;margin:0 auto}
footer{padding:1rem 1.2rem;color:var(--muted);font-size:.85rem;
 max-width:1400px;margin:0 auto}
.page-head{display:flex;gap:1rem;align-items:flex-end;flex-wrap:wrap;
 margin-bottom:1.1rem}
.page-head h1{font-size:1.55rem;margin:0;line-height:1.15}
.page-head .sub{color:var(--muted);margin-top:.2rem}
.page-head .actions{margin-left:auto;display:flex;gap:.5rem;
 flex-wrap:wrap;align-items:center}
section.panel{background:var(--surface);border:1px solid var(--border);
 border-radius:var(--radius);padding:1rem;margin-bottom:var(--gap)}
.section-head{display:flex;gap:.8rem;align-items:baseline;flex-wrap:wrap;
 margin-bottom:.8rem}
.section-head h2{font-size:1.05rem;margin:0}
.section-head .meta{color:var(--muted);font-size:.88rem}
.section-head .actions{margin-left:auto;display:flex;gap:.5rem;
 flex-wrap:wrap;align-items:center}
.bar{display:flex;gap:.6rem;flex-wrap:wrap;align-items:center}
.bar+.bar{margin-top:.6rem}
input,select,textarea{background:var(--surface2);color:var(--text);
 border:1px solid var(--border2);border-radius:var(--radius-s);
 padding:.55rem .8rem;font-size:1rem;font-family:inherit}
textarea{width:100%;min-height:8rem}
label.field{display:flex;flex-direction:column;gap:.3rem;
 font-size:.88rem;color:var(--muted)}
label.field input,label.field select{color:var(--text)}
.btn{display:inline-flex;align-items:center;gap:.4rem;cursor:pointer;
 background:var(--surface2);color:var(--text);text-decoration:none;
 border:1px solid var(--border2);border-radius:var(--radius-s);
 padding:.5rem .85rem;font-size:.95rem;font-family:inherit}
.btn:hover{background:var(--surface3)}
.btn.primary{background:var(--accent);border-color:var(--accent);
 color:var(--accent-text);font-weight:600}
.btn.primary:hover{filter:brightness(1.1)}
.btn.danger{color:var(--bad);border-color:var(--bad-bg)}
.btn.danger:hover{background:var(--bad-bg)}
.btn.ghost{background:transparent;border-color:transparent;
 color:var(--muted)}
.btn.ghost:hover{background:var(--surface2);color:var(--text)}
.btn.small{padding:.3rem .6rem;font-size:.88rem}
.btn:disabled,.btn[aria-disabled='true']{opacity:.45;cursor:not-allowed}
.badge{display:inline-flex;align-items:center;gap:.35rem;
 padding:.12rem .55rem;border-radius:1rem;font-size:.78rem;
 background:var(--surface3);color:var(--text);white-space:nowrap}
.badge.good{background:var(--ok-bg);color:var(--ok)}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.bad{background:var(--bad-bg);color:var(--bad)}
.badge.info{background:var(--info-bg);color:var(--info)}
.badge .dot{width:.5rem;height:.5rem;border-radius:50%;
 background:currentColor}
.stats{display:grid;gap:var(--gap);margin-bottom:var(--gap);
 grid-template-columns:repeat(auto-fill,minmax(170px,1fr))}
.stat{background:var(--surface);border:1px solid var(--border);
 border-radius:var(--radius);padding:1rem}
section.panel .stat{background:var(--surface2)}
.stat .value{font-size:1.9rem;font-weight:700;line-height:1.1}
.stat .label{color:var(--muted);font-size:.88rem;margin-top:.2rem}
.stat .sub{color:var(--muted);font-size:.82rem;margin-top:.3rem}
.stat.attn{border-color:var(--warn)}
.cards{display:grid;gap:var(--gap);
 grid-template-columns:repeat(auto-fill,minmax(280px,1fr))}
.cards.rows{grid-template-columns:1fr}
.cards.rows .kv{display:flex;flex-wrap:wrap;gap:.3rem 1.2rem}
.cards.rows .kv dt{flex:0 0 auto}
.cards.rows .kv dd{flex:1 1 12rem}
.card{background:var(--surface2);border:1px solid var(--border);
 border-radius:var(--radius);padding:1rem}
.card h3{margin:0;font-size:1rem}
.kv{display:grid;grid-template-columns:auto 1fr;gap:.3rem .9rem;
 margin:.7rem 0;font-size:.92rem}
.kv dt{color:var(--muted)}
.kv dd{margin:0;overflow-wrap:anywhere}
.mono{font-family:var(--mono);font-size:.85rem}
.muted{color:var(--muted)}
.banner{display:flex;gap:.7rem;align-items:center;flex-wrap:wrap;
 border:1px solid var(--border2);border-radius:var(--radius);
 padding:.8rem 1rem;margin-bottom:var(--gap);background:var(--surface)}
.banner.good{border-color:var(--ok);background:var(--ok-bg)}
.banner.warn{border-color:var(--warn);background:var(--warn-bg)}
.banner.bad{border-color:var(--bad);background:var(--bad-bg)}
.banner .grow{flex:1}
.empty{border:1px dashed var(--border2);border-radius:var(--radius);
 padding:1.4rem;text-align:center;color:var(--muted)}
.empty b{color:var(--text);display:block;margin-bottom:.25rem}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.94rem}
td,th{padding:.45rem .6rem;border-bottom:1px solid var(--border);
 text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:.85rem}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.progress{height:.7rem;background:var(--surface3);
 border-radius:1rem;overflow:hidden}
.progress>i{display:block;height:100%;background:var(--accent);
 border-radius:1rem;transition:width .4s}
.progress.warn>i{background:var(--warn)}
.progress.bad>i{background:var(--bad)}
.stack{display:flex;height:1rem;border-radius:.4rem;overflow:hidden;
 background:var(--surface3)}
.stack>i{display:block;height:100%}
.legend{display:flex;gap:1rem;flex-wrap:wrap;color:var(--muted);
 font-size:.88rem;margin-top:.5rem}
.legend .sw{display:inline-block;width:.7rem;height:.7rem;
 border-radius:.2rem;margin-right:.35rem}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));
 gap:1rem}
.poster{background:var(--surface2);border:1px solid var(--border);
 border-radius:var(--radius);overflow:hidden}
.poster img{width:100%;aspect-ratio:2/3;object-fit:cover;
 background:var(--surface3);display:block}
.poster .t{padding:.55rem .65rem;font-size:.92rem;line-height:1.3}
.poster .y{color:var(--muted);font-size:.85rem}
.segmented{display:inline-flex;background:var(--surface2);
 border:1px solid var(--border2);border-radius:var(--radius-s);
 padding:.2rem;gap:.2rem;flex-wrap:wrap}
.segmented a{color:var(--muted);text-decoration:none;
 padding:.35rem .7rem;border-radius:.35rem;font-size:.92rem}
.segmented a.on{background:var(--surface3);color:var(--text);
 font-weight:600}
details{margin-top:.6rem}
summary{cursor:pointer;color:var(--muted)}
details .detail-body{margin-top:.5rem;white-space:pre-wrap;
 overflow-wrap:anywhere;font-size:.92rem}
.switch{display:inline-flex;align-items:center;gap:.6rem;cursor:pointer}
.switch input{width:1.15rem;height:1.15rem;accent-color:var(--accent)}
.form-grid{display:grid;gap:1rem;
 grid-template-columns:repeat(auto-fill,minmax(260px,1fr))}
.chart{width:100%;height:auto;display:block}
.chart .grid-line{stroke:var(--border);stroke-width:1}
.chart .thresh{stroke:var(--bad);stroke-width:1;stroke-dasharray:5 4}
.chart .thresh.resume{stroke:var(--warn)}
.chart .area{fill:var(--accent);opacity:.16}
.chart .line{fill:none;stroke:var(--accent);stroke-width:2}
.chart.warn .line{stroke:var(--warn)}
.chart.warn .area{fill:var(--warn)}
.chart.bad .line{stroke:var(--bad)}
.chart.bad .area{fill:var(--bad)}
.chart text{fill:var(--muted);font-size:11px;font-family:var(--font)}
.swatch{display:flex;gap:.6rem;align-items:center}
.swatch i{width:1.6rem;height:1.6rem;border-radius:.4rem;
 border:1px solid var(--border2);display:block}
.skeleton{display:grid;gap:.6rem}
.skeleton i{display:block;height:1rem;border-radius:.4rem;
 background:linear-gradient(90deg,var(--surface2) 25%,
 var(--surface3) 50%,var(--surface2) 75%);
 background-size:200% 100%;animation:shimmer 1.2s infinite}
.skeleton i.w60{width:60%}.skeleton i.w40{width:40%}
.skeleton i.tall{height:7rem}
@keyframes shimmer{to{background-position:-200% 0}}
#nav-progress{position:fixed;top:0;left:0;height:3px;width:0;
 background:var(--accent);z-index:50;transition:width .3s;opacity:0}
#nav-progress.on{width:80%;opacity:1;transition:width 8s ease-out}
.av-grid{display:grid;gap:1rem;grid-template-columns:280px 1fr}
.av-grid img{width:100%;border-radius:var(--radius);display:block;
 background:var(--surface3)}
.av-fields{display:grid;gap:.8rem;
 grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.av-fields .wide{grid-column:1/-1}
.av-fields input,.av-fields select{width:100%}
.quality{display:flex;gap:.5rem;flex-wrap:wrap}
.quality label{display:inline-flex;gap:.45rem;align-items:center;
 cursor:pointer;background:var(--surface2);
 border:1px solid var(--border2);border-radius:var(--radius-s);
 padding:.5rem .8rem}
.quality label:has(input:checked){border-color:var(--accent);
 background:var(--surface3);font-weight:600}
@media (max-width:720px){.av-grid{grid-template-columns:1fr}}
@media (max-width:640px){
 main{padding:.8rem}header{padding:.6rem .8rem}
 .header-status{margin-left:0}
 .page-head .actions{margin-left:0}}
@media (prefers-reduced-motion:reduce){
 .progress>i{transition:none}.skeleton i{animation:none}}
"""

# Shared JS: escaping, formatting, temp chart, header status, theme,
# '/' shortcut. Page scripts add their own delegated listeners.
JS_COMMON = """
const esc=t=>String(t??'').replace(/[&<>"']/g,
 c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtBytes=b=>b==null?'—':(b/1e9).toFixed(1)+' GB';
const fmtDur=s=>{if(s==null||!isFinite(s))return '—';
 s=Math.round(s);const h=Math.floor(s/3600),m=Math.floor(s%3600/60);
 return h?h+'h '+m+'m':m?m+'m '+(s%60)+'s':s+'s';};
const badge=(text,kind)=>'<span class="badge '+(kind||'')+'">'+
 esc(text)+'</span>';
const emptyBox=(title,hint)=>'<div class="empty"><b>'+esc(title)+
 '</b>'+esc(hint||'')+'</div>';
async function fetchJson(url,opts){
 const ctl=new AbortController();
 const timer=setTimeout(()=>ctl.abort(),15000);
 try{const r=await fetch(url,{...(opts||{}),signal:ctl.signal});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
  return d;
 }catch(e){throw new Error(e.name==='AbortError'?
   'timed out after 15s — server or connection is slow':e.message);
 }finally{clearTimeout(timer);}}
let statusPromise=null,statusAt=0;
function fetchStatus(){
 if(!statusPromise||Date.now()-statusAt>4000){
  statusAt=Date.now();
  statusPromise=fetchJson('/api/status').catch(e=>{
   statusPromise=null;throw e;});}
 return statusPromise;}
function tempChart(temps,pause,resume,height){
 const pts=(temps||[]).filter(p=>p&&p[1]!=null);
 if(!pts.length)return emptyBox('No temperature samples',
   'Nothing recorded in the last 2 hours.');
 const W=640,H=height||180,pl=38,pr=64,pt=12,pb=22;
 const now=Date.now()/1000,t0=now-7200;
 const vals=pts.map(p=>p[1]);
 let lo=Math.min(...vals,(resume??80)-6),hi=Math.max(...vals,(pause??88)+3);
 if(hi-lo<10){hi+=5;lo-=5;}
 const x=t=>pl+(W-pl-pr)*Math.min(1,Math.max(0,(t-t0)/7200));
 const y=v=>pt+(H-pt-pb)*(1-(v-lo)/(hi-lo));
 const cur=vals[vals.length-1];
 const kind=pause!=null&&cur>=pause?'bad':
   resume!=null&&cur>=resume?'warn':'';
 const line=pts.map((p,i)=>(i?'L':'M')+x(p[0]).toFixed(1)+' '+
   y(p[1]).toFixed(1)).join(' ');
 const area=line+' L'+x(pts[pts.length-1][0]).toFixed(1)+' '+(H-pb)+
   ' L'+x(pts[0][0]).toFixed(1)+' '+(H-pb)+' Z';
 const thresh=(v,label,cls)=>v==null?'':'<line class="thresh '+cls+
   '" x1="'+pl+'" x2="'+(W-pr)+'" y1="'+y(v)+'" y2="'+y(v)+'"/>'+
   '<text x="'+(W-pr+5)+'" y="'+(y(v)+4)+'">'+label+' '+v+'°</text>';
 return '<svg class="chart '+kind+'" viewBox="0 0 '+W+' '+H+'" '+
  'role="img" aria-label="CPU temperature, last 2 hours, now '+
  cur.toFixed(0)+' degrees">'+
  '<line class="grid-line" x1="'+pl+'" x2="'+(W-pr)+'" y1="'+y(hi)+
  '" y2="'+y(hi)+'"/><line class="grid-line" x1="'+pl+'" x2="'+
  (W-pr)+'" y1="'+y(lo)+'" y2="'+y(lo)+'"/>'+
  '<text x="2" y="'+(y(hi)+4)+'">'+hi.toFixed(0)+'°</text>'+
  '<text x="2" y="'+(y(lo)+4)+'">'+lo.toFixed(0)+'°</text>'+
  thresh(pause,'pause','')+thresh(resume,'resume','resume')+
  '<path class="area" d="'+area+'"/><path class="line" d="'+line+'"/>'+
  '<circle cx="'+x(pts[pts.length-1][0])+'" cy="'+y(cur)+'" r="3.5" '+
  'fill="currentColor"/>'+
  '<text x="'+pl+'" y="'+(H-6)+'">-2h</text>'+
  '<text x="'+((pl+W-pr)/2)+'" y="'+(H-6)+'" text-anchor="middle">-1h</text>'+
  '<text x="'+(W-pr)+'" y="'+(H-6)+'" text-anchor="end">now</text>'+
  '</svg>';}
async function headerStatus(){
 const el=document.getElementById('header-status');
 if(!el)return;
 try{const d=await fetchStatus();const w=d.worker||{};
  const state=w.state||'offline';
  const kind=state==='running'||state==='encoding'?'good':
    state==='paused'||state==='thermal_pause'?'warn':'';
  el.innerHTML=badge(state,kind)+
   (w.temp_c!=null?badge(w.temp_c.toFixed(0)+'°C',
     w.pause_above!=null&&w.temp_c>=w.pause_above?'bad':
     w.resume_below!=null&&w.temp_c>=w.resume_below?'warn':''):'');
 }catch(e){el.innerHTML=badge('worker unreachable','bad');}}
headerStatus();setInterval(headerStatus,30000);
document.getElementById('theme-toggle')?.addEventListener('click',()=>{
 const next=document.documentElement.dataset.theme==='light'?
   'dark':'light';
 document.documentElement.dataset.theme=next;
 try{localStorage.setItem('ripper-theme',next);}catch(e){}});
document.addEventListener('click',e=>{
 const a=e.target.closest('a[href^="/"]');
 if(a&&!a.target){const bar=document.getElementById('nav-progress');
  if(bar)bar.classList.add('on');}});
document.addEventListener('keydown',e=>{
 if(e.key!=='/'||e.metaKey||e.ctrlKey||e.altKey)return;
 const t=e.target;
 if(t&&(t.tagName==='INPUT'||t.tagName==='TEXTAREA'||
        t.tagName==='SELECT'||t.isContentEditable))return;
 e.preventDefault();
 const q=document.querySelector('input[name=q]');
 if(q){q.focus();q.select();}else location.href='/lookup';});
"""

THEME_INIT = """
<script>try{const t=localStorage.getItem('ripper-theme')||
 (matchMedia('(prefers-color-scheme: light)').matches?'light':'dark');
 document.documentElement.dataset.theme=t;}catch(e){}</script>"""

NAV = (("Overview", "/overview"), ("Library", "/library"),
       ("Lookup", "/lookup"), None,
       ("Add Video", "/add-video"),
       ("Transcode", "/transcode"), ("Ripper", "/ripper"), None,
       ("Health", "/health"), ("Settings", "/settings"))


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _health_issue_count() -> int | None:
    try:
        c = open_canonical()
        try:
            return c.execute(
                "SELECT COUNT(*) FROM health_checks"
                " WHERE resolved_at IS NULL AND status!='ok'"
            ).fetchone()[0]
        finally:
            c.close()
    except Exception:
        return None


import hashlib as _hashlib
ASSET_VERSION = _hashlib.sha256(
    (CSS + JS_COMMON).encode()).hexdigest()[:12]


def _page(title: str, active: str, body: str) -> str:
    nav_parts = []
    for item in NAV:
        if item is None:
            nav_parts.append("<span class='sep' aria-hidden='true'></span>")
            continue
        name, href = item
        cls = " class='on' aria-current='page'" if name == active else ""
        nav_parts.append(f"<a href='{href}'{cls}>{name}</a>")
    issues = _health_issue_count()
    health_pill = ""
    if issues:
        health_pill = (f"<a href='/health' class='badge warn'>"
                       f"{issues} health issue{'s' if issues != 1 else ''}"
                       f"</a>")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_esc(title)} · Ripper</title>{THEME_INIT}"
        f"<link rel='stylesheet' "
        f"href='/assets/dashboard.css?v={ASSET_VERSION}'>"
        "</head><body><div id='nav-progress'></div>"
        "<header><a class='brand' href='/overview'>Ripper</a>"
        f"<nav>{''.join(nav_parts)}</nav>"
        "<div class='header-status'>"
        f"{health_pill}<span id='header-status' aria-live='polite'></span>"
        "<button class='btn ghost small' id='theme-toggle' "
        "type='button' title='Toggle light/dark'>Theme</button>"
        "</div></header>"
        f"<main>{body}</main>"
        "<footer>Press <kbd>/</kbd> to look up a title · "
        "<a href='/styleguide'>Styleguide</a></footer>"
        f"<script src='/assets/dashboard.js?v={ASSET_VERSION}'>"
        "</script></body></html>")


def _page_head(title: str, subtitle: str = "", actions: str = "") -> str:
    sub = f"<div class='sub'>{subtitle}</div>" if subtitle else ""
    act = f"<div class='actions'>{actions}</div>" if actions else ""
    return (f"<div class='page-head'><div><h1>{_esc(title)}</h1>{sub}"
            f"</div>{act}</div>")


def _section(title: str, body: str, meta: str = "", actions: str = "",
             section_id: str = "") -> str:
    meta_html = f"<span class='meta'>{meta}</span>" if meta else ""
    act = f"<div class='actions'>{actions}</div>" if actions else ""
    id_attr = f" id='{_esc(section_id)}'" if section_id else ""
    return (f"<section class='panel'{id_attr}>"
            f"<div class='section-head'><h2>{_esc(title)}</h2>"
            f"{meta_html}{act}</div>{body}</section>")


def _stat(label: str, value, sub: str = "", attn: bool = False) -> str:
    cls = "stat attn" if attn else "stat"
    sub_html = f"<div class='sub'>{sub}</div>" if sub else ""
    return (f"<div class='{cls}'><div class='value'>{value}</div>"
            f"<div class='label'>{_esc(label)}</div>{sub_html}</div>")


def _badge(text: str, kind: str = "") -> str:
    return f"<span class='badge {kind}'>{_esc(text)}</span>"


def _empty(title: str, hint: str = "") -> str:
    return (f"<div class='empty'><b>{_esc(title)}</b>{_esc(hint)}</div>")


def _skeleton(label: str = "Loading") -> str:
    return (f"<div class='skeleton' role='status' aria-busy='true' "
            f"aria-label='{_esc(label)}'>"
            "<i class='w40'></i><i class='tall'></i>"
            "<i class='w60'></i></div>"
            f"<p class='muted'>{_esc(label)}…</p>")


def _banner(kind: str, inner: str) -> str:
    return f"<div class='banner {kind}'>{inner}</div>"


def _rel_time(iso: str | None) -> str:
    """'3d ago' with the absolute time as a tooltip."""
    if not iso:
        return "<span class='muted'>never</span>"
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        secs = (datetime.now(timezone.utc) - when).total_seconds()
    except ValueError:
        return _esc(iso)
    if secs < 90:
        text = "just now"
    elif secs < 3600:
        text = f"{secs / 60:.0f}m ago"
    elif secs < 86400:
        text = f"{secs / 3600:.0f}h ago"
    elif secs < 86400 * 30:
        text = f"{secs / 86400:.0f}d ago"
    else:
        text = when.strftime("%Y-%m-%d")
    return f"<span title='{_esc(iso)}'>{text}</span>"


STATUS_KINDS = {
    "running": "good", "encoding": "good", "done": "good",
    "complete": "good", "present": "good", "ok": "good",
    "queued": "info", "transcoding": "info",
    "downloading": "info", "processing": "info",
    "cancelled": "warn",
    "paused": "warn", "thermal_pause": "warn", "warn": "warn",
    "missing": "warn", "unlinked": "warn", "no_gain": "warn",
    "failed": "bad", "error": "bad",
}


def _status_badge(status: str | None) -> str:
    text = (status or "unknown").replace("_", " ")
    return _badge(text, STATUS_KINDS.get(status or "", ""))


def _badge_class(badge: str) -> str:
    if badge in ("In Jellyfin", "Owned disc"):
        return "badge good"
    if badge in ("Missing from Jellyfin", "Not found"):
        return "badge bad"
    if "not in Jellyfin" in badge or badge in (
            "Pending review", "In sell pile", "Possible match"):
        return "badge warn"
    if badge in ("Transcoding", "Requested", "Monitored"):
        return "badge info"
    return "badge"


def _poster_url(row: dict) -> str | None:
    if row.get("id"):
        return f"/poster/title/{row['id']}"
    poster = row.get("poster_path") or ""
    if poster.startswith("jellyfin:"):
        return "/poster/" + poster.split(":")[1]
    return None


def _poster_card(row: dict, badges_html: str = "",
                 extra_html: str = "") -> str:
    poster = _poster_url(row)
    img = (f"<img loading='lazy' src='{_esc(poster)}' "
           f"alt='{_esc(row['title'])} poster'>" if poster
           else f"<img alt='No poster for {_esc(row['title'])}'>")
    return (f"<div class='poster'>{img}<div class='t'>"
            f"{_esc(row['title'])}"
            f"<div class='y'>{_esc(row.get('year') or '')}</div>"
            f"{badges_html}{extra_html}</div></div>")


PLACEHOLDER = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='300' height='450'>"
    "<rect width='300' height='450' fill='#232c37'/>"
    "<text x='150' y='225' fill='#9fb4c8' font-family='sans-serif'"
    " font-size='20' text-anchor='middle'>No poster</text></svg>")

JS_SYNC = """
document.querySelectorAll('[data-action=sync-now]').forEach(btn=>{
 btn.addEventListener('click',async()=>{
  const el=document.getElementById('syncstat');
  btn.disabled=true;if(el)el.textContent='Syncing…';
  try{const d=await fetchJson('/api/sync-now',{method:'POST'});
   if(el)el.textContent=d.skipped?d.skipped:
    'Sync done: '+(d.jellyfin&&d.jellyfin.fetched!=null?
      d.jellyfin.fetched+' Jellyfin movies':'see Health');
  }catch(e){if(el)el.textContent='Sync failed: '+e.message;}
  btn.disabled=false;});});
"""


def _sync_interval() -> str:
    try:
        from .settings import get_setting
        c = open_canonical()
        try:
            return get_setting(c, "sync_interval_minutes")
        finally:
            c.close()
    except Exception:
        return "15"


JS_COPY = """
document.querySelectorAll('[data-copy]').forEach(btn=>{
 btn.addEventListener('click',async()=>{
  const q=new URLSearchParams(location.search);
  q.set('format',btn.dataset.copy);
  const stat=document.getElementById('copystat');
  try{const r=await fetch('/api/library/export?'+q);
   const text=await r.text();
   const box=document.getElementById('copybox');
   box.hidden=false;box.value=text;box.select();
   try{await navigator.clipboard.writeText(text);
    stat.textContent='Copied '+text.split('\\n').length+' lines.';}
   catch(e){document.execCommand('copy');
    stat.textContent='Selected below — copy manually.';}
  }catch(e){stat.textContent='Export failed: '+e.message;}});});
"""

JS_OVERVIEW = """
async function loadPipeline(){
 const box=document.getElementById('pipeline');
 try{const d=await fetchStatus();const w=d.worker||{};
  const cur=d.current;
  let h='<div class="bar">'+badge(w.state||'offline',
    w.state==='encoding'||w.state==='running'?'good':
    w.state==='paused'||w.state==='thermal_pause'?'warn':'')+
   (w.temp_c!=null?badge(w.temp_c.toFixed(0)+'°C',
     w.pause_above!=null&&w.temp_c>=w.pause_above?'bad':
     w.resume_below!=null&&w.temp_c>=w.resume_below?'warn':''):'')+
   badge('window '+(w.window&&w.window.open?'open':'closed')+
     (w.window?' '+w.window.start+'–'+w.window.end:''))+
   '<span class="muted" id="rip-workers"></span></div>';
  if(cur){const pct=Math.min(100,Math.max(0,cur.progress||0));
   h+='<p style="margin:.8rem 0 .4rem"><b>'+esc(cur.title)+'</b> · '+
    pct.toFixed(1)+'% · '+(cur.speed??'—')+'x · ETA '+
    fmtDur(cur.eta_seconds)+'</p><div class="progress"><i style="width:'+
    pct+'%"></i></div>';}
  else{let why='Nothing encoding.';
   if(w.paused)why='Paused by you — Resume or Start now on Transcode.';
   else if(w.state==='waiting')why='Resumed, but waiting for the '+
    'nightly window ('+(w.window?w.window.start:'22')+':00). '+
    'Start now on Transcode overrides it.';
   else if(w.state==='paused')why='Paused: '+esc(w.detail||'');
   h+='<p class="muted" style="margin:.8rem 0 0">'+why+'</p>';
   if(d.up_next&&d.up_next.length)h+='<p style="margin:.4rem 0 0">'+
    '<span class="muted">Up next:</span> <b>'+
    esc(d.up_next[0].title)+'</b></p>';}
  h+='<div style="margin-top:1rem">'+
   tempChart(d.temps,w.pause_above,w.resume_below,120)+'</div>';
  box.innerHTML=h;
  try{const r=await fetchJson('/api/ripping/status');
   const el=document.getElementById('rip-workers');
   if(el)el.textContent=r.offline?'rip workers: control offline':
    'rip workers: '+(r.running??0)+' of '+(r.count??0)+' running';
  }catch(e){}
 }catch(e){box.innerHTML='<div class="banner bad"><b>Pipeline '+
   'unreachable.</b><span class="grow">'+esc(e.message)+'</span></div>';}}
loadPipeline();setInterval(loadPipeline,30000);
"""

JS_TRANSCODE = """
const COUNT_LABELS={queued:'Queued',running:'Running',done:'Done',
 failed:'Failed',no_gain:'No gain',skipped:'Skipped'};
const COUNT_ORDER=['running','queued','done','no_gain','failed','skipped'];
const GROUP_COLORS=['var(--accent)','var(--ok)','var(--warn)','var(--info)'];
function statusBadge(s){const kind={done:'good',running:'good',
 queued:'info',failed:'bad',no_gain:'warn'}[s]||'';
 return badge(String(s||'unknown').replace(/_/g,' '),kind);}
function jobTable(items,showError){
 if(!items||!items.length)return emptyBox('Nothing here yet','');
 let h='<div class="table-wrap"><table><tr><th>Title</th><th>Status</th>'+
  '<th class="num">Size</th><th class="num">Out</th>'+
  '<th class="num">Peak °C</th>'+(showError?'<th>Error</th>':'')+'</tr>';
 for(const j of items){const peak=j.peak_temp;
  h+='<tr><td>'+esc(j.title)+'</td><td>'+statusBadge(j.status)+
   '</td><td class="num">'+fmtBytes(j.size)+'</td><td class="num">'+
   fmtBytes(j.out_size)+'</td><td class="num">'+
   (peak==null?'—':badge(peak.toFixed(0)+'°',
     peak>=88?'bad':peak>=80?'warn':'good'))+'</td>'+
   (showError?'<td>'+esc(j.error||'')+'</td>':'')+'</tr>';}
 return h+'</table></div>';}
async function ctl(action){
 const note=document.getElementById('tc-note');
 if(action==='retry_failed'&&
    !confirm('Re-queue every failed job?'))return;
 if(action==='start_now'&&!confirm(
   'Start encoding now, outside the nightly window?\\n'+
   'Originals are untouched; output goes to the HEVC folder. '+
   'The override lasts 12 hours.'))return;
 document.querySelectorAll('[data-ctl]').forEach(b=>b.disabled=true);
 note.textContent='Sending…';
 try{const d=await fetchJson('/api/control',{method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({action})});
  note.textContent=d.message||'Done.';
  statusPromise=null;
 }catch(e){note.textContent='Failed: '+e.message;}
 setTimeout(load,1200);}
document.querySelectorAll('[data-ctl]').forEach(btn=>
 btn.addEventListener('click',()=>ctl(btn.dataset.ctl)));
let lastOk=null;
async function load(){
 const note=document.getElementById('tc-note');
 try{const d=await fetchStatus();lastOk=new Date();
  const w=d.worker||{};
  const busy=w.state==='encoding'||w.state==='verifying';
  const offline=!w.alive;
  document.querySelector('[data-ctl=pause]').disabled=
   !!w.paused||offline;
  document.querySelector('[data-ctl=resume]').disabled=
   busy||offline||(!w.paused&&!w.override_until);
  document.querySelector('[data-ctl=start_now]').disabled=
   busy||offline||!!w.override_until;
  let explain='';
  if(!w.alive)explain='<div class="banner bad"><b>Worker not '+
   'responding.</b><span class="grow">No heartbeat in the last '+
   'minute — check the container.</span></div>';
  else if(w.paused)explain='<div class="banner warn"><b>Paused by '+
   'you.</b><span class="grow">Start now encodes immediately; '+
   'Resume waits for the nightly window.</span></div>';
  else if(w.state==='waiting')explain='<div class="banner warn">'+
   '<b>Resumed, waiting for the window.</b><span class="grow">'+
   'Encoding starts at '+(w.window?w.window.start:'22')+':00 — or '+
   'press Start now to override tonight.</span></div>';
  else if(w.state==='paused')explain='<div class="banner warn">'+
   '<b>Paused: '+esc(w.detail||'thermal guard')+'.</b></div>';
  else if(w.override_until)explain='<div class="banner good">'+
   '<b>Window override active</b><span class="grow">until '+
   new Date(w.override_until*1000).toLocaleTimeString()+'.</span></div>';
  document.getElementById('tc-worker').innerHTML=explain+
   '<div class="bar">'+badge(w.state||'offline',
     w.state==='encoding'||w.state==='running'?'good':
     w.state==='paused'||w.state==='thermal_pause'?'warn':'')+
   (w.alive?badge('alive','good'):badge('no heartbeat','bad'))+
   badge('window '+(w.window&&w.window.open?'open':'closed')+
     (w.window?' '+w.window.start+'–'+w.window.end:''))+
   (w.backend?badge(w.backend):'')+
   (w.detail?'<span class="muted">'+esc(w.detail)+'</span>':'')+
   '</div><dl class="kv"><dt>CPU temp</dt><dd>'+
   (w.temp_c==null?'—':w.temp_c.toFixed(1)+'°C')+
   '</dd><dt>Thermal guard</dt><dd>pause at '+(w.pause_above??'—')+
   '°C · resume below '+(w.resume_below??'—')+'°C</dd></dl>'+
   tempChart(d.temps,w.pause_above,w.resume_below,190);
  const cur=d.current;
  document.getElementById('tc-current').innerHTML=cur?
   '<p style="margin:0 0 .5rem"><b>'+esc(cur.title)+'</b></p>'+
   '<div class="progress"><i style="width:'+
   Math.min(100,Math.max(0,cur.progress||0))+'%"></i></div>'+
   '<dl class="kv"><dt>Progress</dt><dd>'+
   (cur.progress||0).toFixed(1)+'%</dd><dt>Speed</dt><dd>'+
   (cur.speed??'—')+'x'+(cur.fps?' · '+cur.fps+' fps':'')+
   '</dd><dt>ETA</dt><dd>'+fmtDur(cur.eta_seconds)+
   '</dd><dt>Peak temp</dt><dd>'+
   (cur.peak_temp==null?'—':cur.peak_temp.toFixed(0)+'°C')+
   '</dd><dt>Source size</dt><dd>'+fmtBytes(cur.size)+'</dd></dl>'
   :emptyBox('Nothing encoding','The queue is paused or empty.');
  const up=d.up_next||[];
  document.getElementById('tc-upnext').innerHTML=up.length?
   '<div class="table-wrap"><table><tr><th class="num">#</th>'+
   '<th>Title</th><th>Type</th><th class="num">Length</th>'+
   '<th class="num">Size</th></tr>'+up.map((j,i)=>
    '<tr><td class="num">'+(i+1)+'</td><td>'+esc(j.title)+
    '</td><td>'+badge(j.kind)+' '+badge(j.cls)+
    '</td><td class="num">'+fmtDur(j.duration)+
    '</td><td class="num">'+fmtBytes(j.size)+'</td></tr>').join('')+
   '</table></div>'
   :emptyBox('Queue is empty','Nothing queued to encode.');
  const keys=[...COUNT_ORDER.filter(k=>k in d.counts),
   ...Object.keys(d.counts).filter(k=>!COUNT_ORDER.includes(k))];
  document.getElementById('tc-counts').innerHTML=
   '<div class="stats" style="margin:0">'+keys.map(k=>
    '<div class="stat"><div class="value">'+d.counts[k]+
    '</div><div class="label">'+esc(COUNT_LABELS[k]||k)+
    '</div></div>').join('')+'</div>';
  const totalWall=d.queue.reduce((a,g)=>a+g.wall_hours,0)||1;
  const stack=d.queue.map((g,i)=>'<i style="width:'+
   (100*g.wall_hours/totalWall)+'%;background:'+
   GROUP_COLORS[i%GROUP_COLORS.length]+'"></i>').join('');
  const legend=d.queue.map((g,i)=>'<span><span class="sw" '+
   'style="background:'+GROUP_COLORS[i%GROUP_COLORS.length]+
   '"></span>'+esc(g.label)+'</span>').join('');
  let q='<div class="stack">'+stack+'</div><div class="legend">'+
   legend+'</div><div class="table-wrap" style="margin-top:.8rem">'+
   '<table><tr><th>Group</th><th class="num">Files</th>'+
   '<th class="num">Media hours</th><th class="num">Wall hours</th>'+
   '<th class="num">Size</th></tr>';
  for(const g of d.queue)q+='<tr><td>'+esc(g.label)+
   '</td><td class="num">'+g.files+'</td><td class="num">'+
   g.media_hours.toFixed(1)+'</td><td class="num">'+
   g.wall_hours.toFixed(1)+'</td><td class="num">'+
   fmtBytes(g.bytes)+'</td></tr>';
  q+='</table></div>';
  const eta=d.eta||{},saved=d.saved||{};
  const fit=eta.disk_free&&eta.projected_out_bytes?
   Math.min(100,100*eta.projected_out_bytes/eta.disk_free):null;
  q+='<div class="stats" style="margin:1rem 0 0">'+
   '<div class="stat"><div class="value">'+fmtBytes(eta.projected_out_bytes)+
   '</div><div class="label">Projected output</div></div>'+
   '<div class="stat"><div class="value">'+fmtBytes(eta.disk_free)+
   '</div><div class="label">Disk free</div>'+
   (fit==null?'':'<div class="sub">Output would use '+fit.toFixed(0)+
    '% of free space</div><div class="progress '+
    (fit>90?'bad':fit>70?'warn':'')+'" style="margin-top:.5rem">'+
    '<i style="width:'+fit+'%"></i></div>')+'</div>'+
   '<div class="stat"><div class="value">'+fmtBytes(saved.saved)+
   '</div><div class="label">Saved so far</div><div class="sub">'+
   fmtBytes(saved.orig)+' → '+fmtBytes(saved.out)+'</div></div>'+
   '<div class="stat"><div class="value">'+
   (eta.wall_hours!=null?eta.wall_hours.toFixed(0)+'h':'—')+
   '</div><div class="label">Wall time left</div><div class="sub">'+
   (eta.calendar_days!=null?'~'+eta.calendar_days.toFixed(0)+
    ' days in window':'')+
   (eta.basis?' · '+esc(eta.basis)+' speeds':'')+'</div></div></div>';
  document.getElementById('tc-queue').innerHTML=q;
  document.getElementById('tc-recent').innerHTML=
   jobTable(d.recent,false);
  document.getElementById('tc-failed').innerHTML=
   jobTable(d.failed,true);
  note.textContent='Updated '+lastOk.toLocaleTimeString();
 }catch(e){note.textContent='Status unreachable: '+e.message+
   (lastOk?' · last good update '+lastOk.toLocaleTimeString():'');}}
load();setInterval(load,10000);
"""


JS_RIPPER = """
async function postJson(url,payload){
 return fetchJson(url,{method:'POST',
  headers:{'Content-Type':'application/json'},
  body:JSON.stringify(payload)});}
document.addEventListener('click',async e=>{
 const copyBtn=e.target.closest('[data-copy-text]');
 if(copyBtn){try{await navigator.clipboard.writeText(
   copyBtn.dataset.copyText);copyBtn.textContent='Copied';}
  catch(err){copyBtn.textContent='Copy failed';}return;}
 const ejectBtn=e.target.closest('[data-eject]');
 if(ejectBtn){
  if(!confirm('Eject '+ejectBtn.dataset.eject+'?'))return;
  ejectBtn.disabled=true;
  try{await postJson('/api/drives/eject',
    {device:ejectBtn.dataset.eject});}
  catch(err){alert('Eject failed: '+err.message);}
  ejectBtn.disabled=false;return;}
 const btn=e.target.closest('[data-rip]');
 if(!btn||btn.disabled)return;
 const action=btn.dataset.rip,worker=btn.dataset.worker;
 if(action!=='start'&&action!=='clear-guard'&&!confirm(
   action[0].toUpperCase()+action.slice(1)+' '+worker+'?'))return;
 btn.disabled=true;
 try{await postJson('/api/ripping/'+action,
   {worker:worker,device:btn.dataset.device||undefined});
  document.getElementById('ripstat').textContent=
   action==='clear-guard'?
    worker+': guard cleared - disc will be retried.':
    worker+' '+action+' sent.';
 }catch(err){alert('Failed: '+err.message);}
 btn.disabled=false;loadWorkers();});
document.addEventListener('change',async e=>{
 const sel=e.target.closest('[data-map]');
 if(!sel)return;
 sel.disabled=true;
 try{await postJson('/api/drives/map',
   {identity:sel.dataset.map,worker:sel.value||null});
  location.reload();
 }catch(err){alert('Remap failed: '+err.message);sel.disabled=false;}});
function activityHtml(w){
 if(!w)return '';
 const phase=w.phase||(w.status==='running'?'starting':'stopped');
 const kind=phase==='ripping'?'info':phase==='error'?'warn':
  phase==='complete'?'good':'';
 let h='<div class="bar" style="margin:.4rem 0">'+badge(phase,kind);
 if(w.disc_label)h+=badge(w.disc_label,'info');
 if(w.phase_since){const el=(Date.now()-Date.parse(w.phase_since))/1000;
  if(isFinite(el)&&el>=0)h+='<span class="muted">'+fmtDur(el)+
   ' in this phase</span>';}
 h+='</div>';
 if(w.detail)h+='<p style="margin:.2rem 0">'+esc(w.detail)+'</p>';
 if(typeof w.progress_percent==='number'&&
    (phase==='ripping'||phase==='inspecting'||phase==='copying')){
  const pct=Math.min(100,Math.max(0,w.progress_percent));
  h+='<div class="bar" style="margin:.4rem 0;flex-wrap:nowrap">'+
   '<div class="progress" style="flex:1"><i style="width:'+pct+
   '%"></i></div><span class="muted">'+pct.toFixed(1)+'%'+
   (w.progress_label?' · '+esc(w.progress_label):'')+'</span></div>';}
 else if(phase==='ripping'||phase==='inspecting'){
  h+='<p class="muted" style="margin:.2rem 0">Progress not '+
   'reported yet — see recent log below.</p>';}
 if(w.message&&w.message!==w.detail)
  h+='<p class="muted" style="margin:.2rem 0">'+esc(w.message)+'</p>';
 if(w.disc_guard)h+='<div class="bar" style="margin:.4rem 0">'+
  '<button class="btn primary" type="button" data-rip="clear-guard" '+
  'data-worker="'+esc(w.worker)+'">Retry disc</button></div>';
 if(w.last_log_line&&w.last_log_line!==w.detail)
  h+='<p class="muted mono" style="margin:.2rem 0;'+
   'overflow-wrap:anywhere">'+esc(w.last_log_line)+'</p>';
 if(w.log_tail&&w.log_tail.length>1)
  h+='<details><summary class="muted">Recent log</summary>'+
   '<pre class="mono" style="white-space:pre-wrap;'+
   'overflow-wrap:anywhere;font-size:.8em">'+
   esc(w.log_tail.join('\\n'))+'</pre></details>';
 return h;}
async function loadWorkers(){
 const note=document.getElementById('ripstat');
 try{const d=await fetchJson('/api/ripping/status');
  const workers=d.workers||[];
  note.textContent=d.offline?
   'Worker control is offline — drives above are from the registry.':
   (d.running??0)+' of '+(d.count??0)+' workers running.';
  const known=new Set();
  document.querySelectorAll('[data-drive-card]').forEach(card=>{
   const w=workers.find(x=>x.worker===card.dataset.worker);
   if(!card.dataset.worker)return;
   known.add(card.dataset.worker);
   const running=w&&w.status==='running';
   const slot=card.querySelector('[data-running-badge]');
   if(slot)slot.innerHTML=w?badge(running?'running':'stopped',
     running?'good':''):badge('not in control','warn');
   const act=card.querySelector('[data-worker-activity]');
   if(act)act.innerHTML=activityHtml(w);
   card.querySelectorAll('[data-rip=start]').forEach(b=>
     b.disabled=!!running||!!d.offline);
   card.querySelectorAll('[data-rip=stop]').forEach(b=>
     b.disabled=!running);
   card.querySelectorAll('[data-rip=restart]').forEach(b=>
     b.disabled=!!d.offline);});
  const extra=workers.filter(w=>!known.has(w.worker));
  document.getElementById('extra-workers').innerHTML=extra.length?
   '<h3 style="margin:1rem 0 .6rem">Workers without a drive card</h3>'+
   '<div class="cards rows">'+extra.map(w=>
    '<div class="card"><div class="bar"><h3>'+esc(w.worker)+'</h3>'+
    badge(w.status,w.status==='running'?'good':'')+
    badge(w.device_present?'drive present':'drive not present',
      w.device_present?'good':'warn')+'</div>'+
    '<dl class="kv"><dt>Device</dt><dd class="mono">'+
    esc(w.device||'—')+'</dd></dl>'+activityHtml(w)+
    '<div class="bar"><button class="btn primary" type="button" '+
    'data-rip="start" data-worker="'+esc(w.worker)+
    '" data-device="'+esc(w.device||'')+'"'+
    (w.status==='running'?' disabled':'')+'>Start</button>'+
    '<button class="btn danger" type="button" data-rip="stop" '+
    'data-worker="'+esc(w.worker)+'"'+
    (w.status==='running'?'':' disabled')+'>Stop</button></div></div>'
   ).join('')+'</div>':'';
 }catch(err){note.textContent='Worker status unreachable: '+
   err.message;}}
async function watchDrives(){
 try{const d=await fetchJson('/api/drives');
  const seen=new Set((d.drives||[]).map(x=>x.identity));
  const shown=new Set([...document.querySelectorAll(
   '[data-drive-card]')].map(c=>c.dataset.identity));
  if(seen.size!==shown.size||[...seen].some(x=>!shown.has(x)))
   location.reload();
 }catch(e){}}
loadWorkers();setInterval(loadWorkers,5000);
setInterval(watchDrives,60000);
"""

JS_ADD_VIDEO = r"""
let avPreview=null,avEpisodeDirty=false;
const avEl=id=>document.getElementById(id);
const fmtMB=b=>b==null?'size unknown':'~'+Math.round(b/1e6)+' MB';
async function fetchLong(url,payload,seconds){
 const ctl=new AbortController();
 const timer=setTimeout(()=>ctl.abort(),seconds*1000);
 try{const r=await fetch(url,{method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify(payload||{}),signal:ctl.signal});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
  return d;
 }catch(e){throw new Error(e.name==='AbortError'?
   'timed out after '+seconds+'s':e.message);
 }finally{clearTimeout(timer);}}
function avSanitize(s){return String(s||'')
 .replace(/[\\/:*?"<>|]/g,' ').replace(/\s+/g,' ')
 .trim().replace(/^\.+|\.+$/g,'')||'Untitled';}
function avPath(){
 const show=avSanitize(avEl('av-show').value||'Kids TV');
 const season=String(Math.max(0,parseInt(avEl('av-season').value)||0))
   .padStart(2,'0');
 const ep=String(Math.max(1,parseInt(avEl('av-episode').value)||1))
   .padStart(2,'0');
 const title=avSanitize(avEl('av-title').value);
 avEl('av-path').textContent='Kids TV/'+show+'/Season '+season+'/'+
   show+' - S'+season+'E'+ep+' - '+title+'.mp4';}
async function avNextEpisode(){
 if(avEpisodeDirty)return;
 try{const q=new URLSearchParams({show:avEl('av-show').value,
   season:avEl('av-season').value||'1'});
  const d=await fetchJson('/api/downloads/next-episode?'+q);
  avEl('av-episode').value=d.episode;avPath();
 }catch(e){}}
async function avFetch(){
 const url=avEl('av-url').value.trim();
 const note=avEl('av-note');
 if(!url){note.textContent='Paste a YouTube URL first.';return;}
 avEl('av-fetch').disabled=true;
 note.textContent='Fetching video info from YouTube...';
 try{const d=await fetchLong('/api/downloads/preview',{url:url},90);
  avPreview=d;avEpisodeDirty=false;
  avEl('av-preview').hidden=false;
  avEl('av-thumb').src=d.thumbnail||'';
  avEl('av-thumb').alt=d.title||'Video thumbnail';
  avEl('av-meta').innerHTML='<b>'+esc(d.title)+'</b><br>'+
   '<span class="muted">'+esc(d.channel)+' · '+fmtDur(d.duration)+
   ' · subtitles: '+esc(d.subtitles)+'</span>';
  avEl('av-show').value=d.show;
  avEl('av-season').value=d.season;
  avEl('av-episode').value=d.episode;
  avEl('av-title').value=d.episode_title;
  avEl('av-shows').innerHTML=(d.shows||[]).map(s=>
   '<option value="'+esc(s)+'"></option>').join('');
  avEl('av-quality').innerHTML=d.qualities.map(q=>
   '<label><input type="radio" name="av-quality" value="'+q.key+'"'+
   (q.key===d.default_quality?' checked':'')+'> '+esc(q.label)+
   ' <span class="muted">'+fmtMB(q.estimated_bytes)+
   '</span></label>').join('');
  const dup=avEl('av-duplicate');
  if(d.duplicate){dup.hidden=false;
   dup.innerHTML='<b>Already have this video</b>'+
    '<span class="grow">'+esc(d.duplicate.output_path||
      ('job #'+d.duplicate.job_id+' ('+d.duplicate.status+')'))+
    '</span>';avEl('av-download').disabled=true;}
  else{dup.hidden=true;avEl('av-download').disabled=false;}
  avPath();
  note.textContent='Check the name and quality, then Download.';
 }catch(e){note.textContent='Fetch failed: '+e.message;}
 avEl('av-fetch').disabled=false;}
async function avDownload(){
 if(!avPreview)return;
 const note=avEl('av-note');
 const quality=document.querySelector(
   'input[name=av-quality]:checked');
 avEl('av-download').disabled=true;
 note.textContent='Queueing download...';
 try{const d=await fetchLong('/api/downloads',{
   url:avPreview.url,video_id:avPreview.video_id,
   channel:avPreview.channel,show:avEl('av-show').value,
   season:avEl('av-season').value,episode:avEl('av-episode').value,
   title:avEl('av-title').value,
   quality:quality?quality.value:'720'},30);
  note.textContent='Downloading job #'+d.job.id+
   ' -- progress below. It lands in Kids TV when done.';
  avPreview=null;avEl('av-preview').hidden=true;
  avEl('av-url').value='';
  avLoadJobs();
 }catch(e){note.textContent='Could not queue: '+e.message;
  avEl('av-download').disabled=false;}}
function avJobRow(j){
 const kind={done:'good',downloading:'info',processing:'info',
   queued:'info',failed:'bad',cancelled:'warn'}[j.status]||'';
 let h='<tr><td><b>'+esc(j.show_name)+'</b> S'+
  String(j.season).padStart(2,'0')+'E'+
  String(j.episode).padStart(2,'0')+'<br>'+esc(j.title)+
  '<br><span class="muted">'+esc(j.quality)+'p'+
  (j.size_bytes?' · '+fmtMB(j.size_bytes):'')+'</span></td>'+
  '<td>'+badge(j.status,kind);
 if(j.status==='downloading'||j.status==='processing')
  h+='<div class="progress" style="margin-top:.4rem;min-width:9rem">'+
   '<i style="width:'+Math.min(100,j.progress||0)+'%"></i></div>'+
   '<span class="muted">'+(j.progress||0).toFixed(0)+'% '+
   esc(j.detail||'')+'</span>';
 else if(j.error)h+='<br><span class="muted">'+esc(j.error)+'</span>';
 else if(j.detail)h+='<br><span class="muted">'+esc(j.detail)+'</span>';
 h+='</td><td>';
 if(j.status==='queued'||j.status==='downloading'||
    j.status==='processing')
  h+='<button class="btn small danger" type="button" '+
   'data-av-cancel="'+j.id+'">Cancel</button>';
 if(j.status==='failed'||j.status==='cancelled')
  h+='<button class="btn small" type="button" '+
   'data-av-retry="'+j.id+'">Retry</button>';
 return h+'</td></tr>';}
async function avLoadJobs(){
 try{const d=await fetchJson('/api/downloads');
  avEl('av-version').textContent='yt-dlp '+d.ytdlp_version;
  const lib=avEl('av-library');
  if(d.library&&d.library.exists===false){
   lib.hidden=false;
   lib.innerHTML='<b>Kids TV library not in Jellyfin yet.</b>'+
    '<span class="grow">Downloads still land in the folder; '+
    'create the library so they show up.</span>'+
    '<button class="btn small primary" type="button" '+
    'data-av-library="1">Create Kids TV library</button>';
  }else if(d.library&&d.library.note){
   lib.hidden=false;
   lib.innerHTML='<span class="grow">'+esc(d.library.note)+'</span>';
  }else lib.hidden=true;
  avEl('av-jobs').innerHTML=d.jobs.length?
   '<div class="table-wrap"><table><tr><th>Episode</th>'+
   '<th>Status</th><th></th></tr>'+
   d.jobs.map(avJobRow).join('')+'</table></div>'
   :emptyBox('No downloads yet',
     'Paste a YouTube URL above -- PBS KIDS episodes land here.');
 }catch(e){avEl('av-jobs').innerHTML=
  '<div class="banner bad"><b>Downloads unreachable.</b>'+
  '<span class="grow">'+esc(e.message)+'</span></div>';}}
document.addEventListener('click',async e=>{
 if(e.target.closest('#av-fetch')){avFetch();return;}
 if(e.target.closest('#av-download')){avDownload();return;}
 const cancel=e.target.closest('[data-av-cancel]');
 if(cancel){cancel.disabled=true;
  try{await fetchLong('/api/downloads/'+cancel.dataset.avCancel+
    '/cancel',{},30);}catch(err){alert(err.message);}
  avLoadJobs();return;}
 const retry=e.target.closest('[data-av-retry]');
 if(retry){retry.disabled=true;
  try{await fetchLong('/api/downloads/'+retry.dataset.avRetry+
    '/retry',{},30);}catch(err){alert(err.message);}
  avLoadJobs();return;}
 if(e.target.closest('[data-av-library]')){
  const note=avEl('av-note');note.textContent=
   'Creating Kids TV library in Jellyfin...';
  try{const d=await fetchLong('/api/downloads/ensure-library',{},60);
   note.textContent=d.message||'Kids TV library ready.';
  }catch(err){note.textContent='Library create failed: '+err.message;}
  avLoadJobs();return;}
 if(e.target.closest('#av-update')){
  const btn=avEl('av-update'),note=avEl('av-note');
  btn.disabled=true;note.textContent='Updating yt-dlp...';
  try{const d=await fetchLong('/api/downloads/update-ytdlp',{},320);
   note.textContent=d.message;
  }catch(err){note.textContent='Update failed: '+err.message;}
  btn.disabled=false;avLoadJobs();}});
document.addEventListener('input',e=>{
 if(['av-show','av-season','av-episode','av-title']
     .includes(e.target.id)){
  if(e.target.id==='av-episode')avEpisodeDirty=true;
  avPath();}});
document.addEventListener('change',e=>{
 if(e.target.id==='av-show'||e.target.id==='av-season')
  avNextEpisode();});
document.addEventListener('keydown',e=>{
 if(e.key==='Enter'&&e.target.id==='av-url'){e.preventDefault();
  avFetch();}});
avLoadJobs();setInterval(avLoadJobs,4000);
"""



def register_canonical(app, cfg=None) -> None:
    load_env_file()

    def con():
        return open_canonical()

    @app.get("/assets/dashboard.css")
    def asset_css():
        resp = Response(CSS, mimetype="text/css")
        resp.headers["Cache-Control"] = (
            "public, max-age=86400, immutable")
        return resp

    @app.get("/assets/dashboard.js")
    def asset_js():
        resp = Response(JS_COMMON, mimetype="application/javascript")
        resp.headers["Cache-Control"] = (
            "public, max-age=86400, immutable")
        return resp

    # ---------------------------------------------------------- Library
    @app.get("/library")
    def library_page():
        query = request.args.get("q") or None
        scope = request.args.get("scope", "jellyfin")
        sort = request.args.get("sort", "title")
        view = request.args.get("view", "grid")
        try:
            limit = min(1000, max(60, int(
                request.args.get("limit", "240"))))
        except ValueError:
            limit = 240
        c = con()
        try:
            if scope == "file_only":
                rows = [dict(r) for r in c.execute(
                    "SELECT t.id,t.title,t.year,t.tmdb_id,t.poster_path,"
                    " NULL AS jellyfin_id, NULL AS missing_since,"
                    " 1 AS versions, NULL AS transcode_status"
                    " FROM titles t WHERE t.metadata_source='filesystem'"
                    " AND (? IS NULL OR lower(t.title) LIKE ?)"
                    " ORDER BY t.title LIMIT ?",
                    (query, f"%{query.lower()}%" if query else None,
                     limit))]
            else:
                rows = library(c, query=query, sort=sort,
                               missing=(scope == "missing"),
                               duplicates_only=(scope == "duplicates"),
                               limit=limit)
            stats = [
                ("In Jellyfin", c.execute(
                    "SELECT COUNT(*) FROM jellyfin_items"
                    " WHERE missing_since IS NULL"
                    " AND path_local NOT LIKE '/config/%'").fetchone()[0]),
                ("File only", c.execute(
                    "SELECT COUNT(*) FROM titles"
                    " WHERE metadata_source='filesystem'").fetchone()[0]),
                ("Titles", c.execute(
                    "SELECT COUNT(*) FROM titles").fetchone()[0]),
                ("Transcode queued", c.execute(
                    "SELECT COUNT(*) FROM transcode_jobs"
                    " WHERE status='queued'").fetchone()[0]),
            ]
        finally:
            c.close()

        def link(**over):
            args = {"scope": scope, "sort": sort, "view": view,
                    "limit": limit}
            if query:
                args["q"] = query
            args.update(over)
            return "/library?" + urlencode(args)

        scopes = "".join(
            f"<a href='{_esc(link(scope=v))}'"
            f"{' class=on aria-current=true' if scope == v else ''}>"
            f"{label}</a>"
            for v, label in (("jellyfin", "In Jellyfin"),
                             ("file_only", "File only"),
                             ("missing", "Missing"),
                             ("duplicates", "Duplicates")))
        views = "".join(
            f"<a href='{_esc(link(view=v))}'"
            f"{' class=on aria-current=true' if view == v else ''}>"
            f"{v.title()}</a>" for v in ("grid", "list"))
        sorts = "".join(
            f"<option value='{v}'{' selected' if sort == v else ''}>"
            f"{label}</option>"
            for v, label in (("title", "Title"), ("year", "Year"),
                             ("added", "Recently added")))
        toolbar = (
            "<form class='bar' method='get'>"
            f"<input type='hidden' name='scope' value='{_esc(scope)}'>"
            f"<input type='hidden' name='view' value='{_esc(view)}'>"
            "<label class='field'>Search"
            f"<input name='q' type='search' placeholder='Title…' "
            f"value='{_esc(query or '')}'></label>"
            f"<label class='field'>Sort<select name='sort'>{sorts}"
            "</select></label>"
            "<button class='btn primary' type='submit'>Apply</button>"
            f"<span class='muted'>{len(rows):,} shown</span></form>"
            f"<div class='bar'><span class='segmented'>{scopes}</span>"
            f"<span class='segmented'>{views}</span></div>"
            "<details id='export'><summary>Copy / export this list"
            "</summary><div class='bar' style='margin-top:.6rem'>"
            + "".join(
                f"<button class='btn small' type='button' "
                f"data-copy='{f}'>{f}</button>"
                for f in ("plain", "csv", "tsv", "json"))
            + "<span id='copystat' class='muted' aria-live='polite'>"
              "</span></div>"
              "<textarea id='copybox' readonly hidden "
              "placeholder='Copied list appears here'></textarea>"
              "</details>")
        if not rows:
            listing = _empty(
                "No titles match",
                "Try a different search or scope.")
        elif view == "list":
            items = "".join(
                "<tr>"
                f"<td>{_esc(r['title'])}</td>"
                f"<td class='num'>{_esc(r.get('year') or '')}</td>"
                f"<td>{_status_badge('missing' if r.get('missing_since') else 'in Jellyfin' if r.get('jellyfin_id') else 'file only')}</td>"
                f"<td>{_status_badge(r['transcode_status']) if r.get('transcode_status') else ''}</td>"
                "</tr>" for r in rows)
            listing = ("<div class='table-wrap'><table><tr><th>Title</th>"
                       "<th class='num'>Year</th><th>Status</th>"
                       f"<th>Transcode</th></tr>{items}</table></div>")
        else:
            cards = []
            for r in rows:
                # Only badge exceptions; the scope already says the rest.
                badge = ("Missing" if r.get("missing_since")
                         else None if r.get("jellyfin_id")
                         else "File only")
                badges = (f"<span class='{_badge_class(badge)}'>"
                          f"{badge}</span>") if badge else ""
                if (r.get("versions") or 0) > 1:
                    badges += _badge(f"{r['versions']} versions")
                cards.append(_poster_card(r, badges))
            listing = f"<div class='grid'>{''.join(cards)}</div>"
        body = (
            _page_head("Library", "What you have, and where it lives.")
            + "<div class='stats'>"
            + "".join(_stat(k, f"{v:,}") for k, v in stats) + "</div>"
            + _section("Titles", toolbar + "<div style='height:1rem'>"
                       "</div>" + listing
                       + (f"<div class='bar' style='margin-top:1rem'>"
                          f"<a class='btn' href='"
                          f"{_esc(link(limit=min(1000, limit + 240)))}'>"
                          f"Show more</a><span class='muted'>"
                          f"{len(rows):,} shown — posters load as you "
                          "scroll</span></div>"
                          if len(rows) >= limit and limit < 1000
                          else ""),
                       meta=f"{len(rows):,} shown")
            + f"<script>{JS_COPY}</script>")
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

    # ----------------------------------------------------------- Lookup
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
            results = result["results"]
            if not results:
                verdict = _banner(
                    "bad",
                    f"<b>Not found.</b><span class='grow'>No match for "
                    f"“{_esc(query)}” in Jellyfin, on disk, owned discs, "
                    "requests, or monitored lists.</span>")
                result_html = verdict
            else:
                all_badges = [b for r in results for b in r["badges"]]
                if "In Jellyfin" in all_badges:
                    verdict = _banner(
                        "good",
                        "<b>Yes — in Jellyfin.</b>"
                        "<span class='grow'>You already have it.</span>")
                elif "Owned disc" in all_badges:
                    verdict = _banner(
                        "warn",
                        "<b>You own the disc.</b>"
                        "<span class='grow'>Not in Jellyfin yet — "
                        "rip it before buying another copy.</span>")
                elif "File on disk, not in Jellyfin" in all_badges:
                    verdict = _banner(
                        "warn",
                        "<b>On disk, not in Jellyfin.</b>"
                        "<span class='grow'>The file exists; Jellyfin "
                        "isn't listing it.</span>")
                else:
                    verdict = _banner(
                        "warn",
                        "<b>Possible match.</b>"
                        "<span class='grow'>Check the badges below "
                        "before buying.</span>")
                cards = []
                for r in results:
                    badges = "".join(
                        f"<span class='{_badge_class(b)}'>{_esc(b)}</span> "
                        for b in r["badges"])
                    links = []
                    jf_url = os.environ.get("JELLYFIN_URL", "").rstrip("/")
                    if r.get("jellyfin_id") and jf_url:
                        links.append(
                            f"<a href='{_esc(jf_url)}/web/index.html"
                            f"#!/details?id="
                            f"{_esc(r['jellyfin_id'])}' target='_blank' "
                            "rel='noopener'>Jellyfin</a>")
                    seerr_url = os.environ.get(
                        "JELLYSEERR_URL", "").rstrip("/")
                    if r.get("tmdb_id") and seerr_url:
                        links.append(
                            f"<a href='{_esc(seerr_url)}/movie/"
                            f"{_esc(r['tmdb_id'])}' target='_blank' "
                            "rel='noopener'>Seerr</a>")
                    radarr_url = os.environ.get("RADARR_URL", "").rstrip("/")
                    if (r.get("external") or {}).get("radarr") and radarr_url:
                        links.append(
                            f"<a href='{_esc(radarr_url)}/movie/"
                            f"{_esc(r['external']['radarr'])}' "
                            "target='_blank' rel='noopener'>Radarr</a>")
                    link_html = ("<div class='y'>" + " · ".join(links)
                                 + "</div>") if links else ""
                    cards.append(_poster_card(r, badges, link_html))
                result_html = (
                    verdict
                    + _section("Matches",
                               f"<div class='grid'>{''.join(cards)}</div>",
                               meta=f"{len(results)} result"
                                    f"{'s' if len(results) != 1 else ''}"))
        body = (
            _page_head("Lookup",
                       "Do I already have this disc? Press / anywhere.")
            + _section(
                "Search",
                "<form class='bar' method='get'>"
                "<input name='q' autofocus type='search' "
                "placeholder='Title…' aria-label='Title to look up' "
                f"value='{_esc(query)}' style='flex:1;min-width:220px'>"
                "<button class='btn primary' type='submit'>Look up"
                "</button></form>")
            + result_html)
        return Response(_page("Lookup", "Lookup", body),
                        mimetype="text/html")

    @app.get("/api/lookup")
    def lookup_api():
        c = con()
        try:
            return jsonify(lookup(c, request.args.get("q", "")))
        finally:
            c.close()

    # ----------------------------------------------------------- Health
    @app.get("/health")
    def health_page():
        c = con()
        try:
            if request.args.get("refresh"):
                from .db import default_db_path
                from .integrations import collect_health
                collect_health(c, dict(os.environ), default_db_path())
            rows = [dict(r) for r in c.execute(
                "SELECT system, check_key, status, summary, detail,"
                " first_seen_at FROM health_checks"
                " WHERE resolved_at IS NULL AND status != 'ok'"
                " ORDER BY CASE status WHEN 'error' THEN 0"
                " WHEN 'warn' THEN 1 ELSE 2 END, system, check_key")]
            sync = c.execute(
                "SELECT finished_at, status FROM sync_runs"
                " WHERE source='jellyfin' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            c.close()
        errors = sum(1 for r in rows if r["status"] == "error")
        warns = sum(1 for r in rows if r["status"] == "warn")
        if rows:
            summary_banner = _banner(
                "bad" if errors else "warn",
                f"<b>{len(rows)} open check"
                f"{'s' if len(rows) != 1 else ''}</b>"
                f"<span class='grow'>{errors} error"
                f"{'s' if errors != 1 else ''} · {warns} warning"
                f"{'s' if warns != 1 else ''}</span>")
        else:
            summary_banner = _banner(
                "good", "<b>All checks passing.</b>"
                "<span class='grow'>Refresh to collect fresh checks."
                "</span>")
        by_system: dict[str, list[dict]] = {}
        for r in rows:
            by_system.setdefault(r["system"], []).append(r)
        sections = []
        for system, checks in by_system.items():
            cards = []
            for r in checks:
                detail = ""
                if r.get("detail"):
                    detail = ("<details><summary>Details</summary>"
                              "<div class='detail-body'>"
                              f"{_esc(r['detail'])}</div></details>")
                cards.append(
                    "<div class='card'>"
                    f"<div class='bar'>{_status_badge(r['status'])}"
                    f"<b>{_esc(r['check_key'])}</b></div>"
                    f"<p style='margin:.6rem 0 0'>"
                    f"{_esc(r['summary'] or '')}</p>"
                    "<dl class='kv'><dt>Since</dt>"
                    f"<dd>{_rel_time(r['first_seen_at'])}</dd></dl>"
                    f"{detail}</div>")
            sections.append(_section(
                system, f"<div class='cards'>{''.join(cards)}</div>",
                meta=f"{len(checks)} open"))
        if not sections:
            sections.append(_section(
                "Checks", _empty("No open checks",
                                 "Everything collected is passing.")))
        links = "".join(
            f"<a class='btn small' href='{_esc(url)}' target='_blank' "
            f"rel='noopener'>{name}</a>"
            for name, url in (("Jellyfin", os.environ.get("JELLYFIN_URL", "")),
                              ("Seerr", os.environ.get("JELLYSEERR_URL", "")),
                              ("Radarr", os.environ.get("RADARR_URL", "")),
                              ("Sonarr", os.environ.get("SONARR_URL", "")))
            if url)
        sync_section = _section(
            "Sync",
            "<dl class='kv'>"
            f"<dt>Last Jellyfin sync</dt>"
            f"<dd>{_rel_time(sync[0] if sync else None)}"
            f"{' · ' + _esc(sync[1]) if sync else ''}</dd>"
            f"<dt>Auto-sync</dt><dd>every {_esc(_sync_interval())} min "
            "(<a href='/settings'>Settings</a>)</dd></dl>"
            "<div class='bar'>"
            "<button class='btn primary' type='button' "
            "data-action='sync-now'>Sync now</button>"
            "<span id='syncstat' class='muted' aria-live='polite'></span>"
            "</div>",
            actions=links)
        body = (
            _page_head(
                "Health", "Open checks, grouped by system.",
                actions="<a class='btn' href='/health?refresh=1'>"
                        "Refresh checks</a>")
            + summary_banner + sync_section + "".join(sections)
            + f"<script>{JS_SYNC}</script>")
        return Response(_page("Health", "Health", body),
                        mimetype="text/html")


    # --------------------------------------------------------- Overview
    @app.get("/overview")
    def overview_page():
        c = con()
        try:
            q = lambda sql: c.execute(sql).fetchone()[0]
            in_jellyfin = q(
                "SELECT COUNT(*) FROM jellyfin_items"
                " WHERE missing_since IS NULL"
                " AND path_local NOT LIKE '/config/%'")
            file_only = q("SELECT COUNT(*) FROM titles"
                          " WHERE metadata_source='filesystem'")
            titles = q("SELECT COUNT(*) FROM titles")
            discs = q("SELECT COUNT(*) FROM discs")
            rips = q("SELECT COUNT(*) FROM rips")
            rips_linked = q("SELECT COUNT(*) FROM rips"
                            " WHERE title_id IS NOT NULL")
            queued = q("SELECT COUNT(*) FROM transcode_jobs"
                       " WHERE status='queued'")
            done = q("SELECT COUNT(*) FROM transcode_jobs"
                     " WHERE status='done'")
            health_issues = q(
                "SELECT COUNT(*) FROM health_checks"
                " WHERE resolved_at IS NULL AND status!='ok'")
            recent = [dict(r) for r in c.execute(
                "SELECT id, title, year, poster_path FROM titles"
                " ORDER BY id DESC LIMIT 12")]
            last_sync = c.execute(
                "SELECT MAX(finished_at) FROM sync_runs"
                " WHERE source='jellyfin' AND status='ok'").fetchone()[0]
            from .settings import get_int as _get_int
            stale_after = _get_int(c, "stale_after_minutes")
        finally:
            c.close()

        attention = []
        if health_issues:
            attention.append(
                f"<span class='grow'><b>{health_issues} health "
                f"issue{'s' if health_issues != 1 else ''}</b> open."
                "</span><a class='btn small' href='/health'>Review</a>")
        if last_sync:
            try:
                age_min = (datetime.now(timezone.utc)
                           - datetime.fromisoformat(
                               last_sync.replace("Z", "+00:00"))
                           ).total_seconds() / 60
                if age_min > stale_after:
                    attention.append(
                        "<span class='grow'><b>Sync stale.</b> Last "
                        f"Jellyfin sync {_rel_time(last_sync)} "
                        f"(threshold {stale_after} min).</span>"
                        "<a class='btn small' href='/health'>Sync</a>")
            except ValueError:
                pass
        else:
            attention.append(
                "<span class='grow'><b>Never synced</b> with Jellyfin."
                "</span><a class='btn small' href='/health'>Sync now</a>")
        attention_html = "".join(
            _banner("warn", item) for item in attention)

        linked_pct = (100 * rips_linked / rips) if rips else 0
        library_stats = (
            "<div class='stats' style='margin:0'>"
            + _stat("In Jellyfin", f"{in_jellyfin:,}")
            + _stat("File only", f"{file_only:,}",
                    sub="on disk, not listed")
            + _stat("Titles", f"{titles:,}")
            + _stat("Discs recorded", f"{discs:,}")
            + "</div>")
        pipeline_stats = (
            "<div class='stats' style='margin:0'>"
            + _stat("Transcode queued", f"{queued:,}")
            + _stat("Transcode done", f"{done:,}")
            + _stat("Rips", f"{rips:,}",
                    sub=f"{rips_linked:,} linked to a title")
            + "</div>"
            "<div style='margin-top:1rem'>"
            "<div class='bar'><span class='muted'>Rips linked</span>"
            f"<span>{linked_pct:.0f}%</span></div>"
            "<div class='progress' style='margin-top:.4rem'>"
            f"<i style='width:{linked_pct:.0f}%'></i></div></div>")
        recent_html = (
            f"<div class='grid'>{''.join(_poster_card(r) for r in recent)}"
            "</div>" if recent else
            _empty("No titles yet", "Sync with Jellyfin to populate."))
        body = (
            _page_head("Overview",
                       "Library, pipeline, and anything needing you.")
            + attention_html
            + _section("Pipeline now",
                       f"<div id='pipeline'>"
                       f"{_skeleton('Loading pipeline')}</div>",
                       actions="<a class='btn small' "
                               "href='/transcode'>Transcode</a>"
                               "<a class='btn small' "
                               "href='/ripper'>Ripper</a>")
            + _section("Library", library_stats,
                       actions="<a class='btn small' "
                               "href='/library'>Browse</a>")
            + _section("Backlog", pipeline_stats)
            + _section("Recently added", recent_html)
            + f"<script>{JS_OVERVIEW}</script>")
        return Response(_page("Overview", "Overview", body),
                        mimetype="text/html")

    # -------------------------------------------------------- Transcode
    @app.get("/transcode")
    def transcode_page():
        actions = (
            "<button class='btn primary' type='button' "
            "data-ctl='start_now'>Start now</button>"
            "<button class='btn' type='button' data-ctl='resume'>"
            "Resume in window</button>"
            "<button class='btn' type='button' data-ctl='pause'>"
            "Pause</button>"
            "<button class='btn danger' type='button' "
            "data-ctl='retry_failed'>Retry failed</button>")
        loading = _skeleton("Loading transcode status")
        body = (
            _page_head("Transcode",
                       "Start now overrides the nightly window for "
                       "12 hours. Resume waits for the window.",
                       actions=actions)
            + "<p class='muted' id='tc-note' aria-live='polite'></p>"
            + _section("Worker & temperature",
                       f"<div id='tc-worker'>{loading}</div>")
            + _section("Now encoding",
                       f"<div id='tc-current'>{loading}</div>")
            + _section("Up next",
                       f"<div id='tc-upnext'>{loading}</div>",
                       meta="in the order the worker claims them")
            + _section("Counts", f"<div id='tc-counts'>{loading}</div>")
            + _section("Queue & projections",
                       f"<div id='tc-queue'>{loading}</div>")
            + _section("Recent", f"<div id='tc-recent'>{loading}</div>")
            + _section("Failed", f"<div id='tc-failed'>{loading}</div>")
            + f"<script>{JS_TRANSCODE}</script>")
        return Response(_page("Transcode", "Transcode", body),
                        mimetype="text/html")

    # ----------------------------------------------------------- Ripper
    # Drives merged in here Dec 21, 2026 (was its own page; the two
    # overlapped). /drives redirects to /ripper#drives. Drive cards
    # server-render so Start/Stop exist even if a fetch fails -- the
    # old Drives page was JS-only and a script syntax error left it
    # silently empty.
    @app.get("/ripper")
    def ripper_page():
        rip_filter = request.args.get("filter", "all")
        c = con()
        drives: list[dict] = []
        drives_error = ""
        try:
            q = lambda sql: c.execute(sql).fetchone()[0]
            stats = [
                ("Discs recorded", q("SELECT COUNT(*) FROM discs")),
                ("Rips recorded", q("SELECT COUNT(*) FROM rips")),
                ("Rips linked", q(
                    "SELECT COUNT(*) FROM rips"
                    " WHERE title_id IS NOT NULL")),
                ("Owned discs", q("SELECT COUNT(*) FROM owned_discs")),
            ]
            recent = [dict(r) for r in c.execute(
                "SELECT r.id, r.status, r.started_at, r.raw_json,"
                " t.title, t.year FROM rips r"
                " LEFT JOIN titles t ON t.id=r.title_id"
                " ORDER BY r.id DESC LIMIT 60")]
            try:
                from .db import default_db_path
                from .drives import export_registry, sync_registry
                drives = sync_registry(c)
                export_registry(c, default_db_path())
            except Exception as exc:  # degrade to registry as stored
                drives_error = str(exc)
                try:
                    from .drives import list_drives
                    drives = list_drives(c)
                except Exception:
                    drives = []
        finally:
            c.close()

        def _label(r):
            if r["title"]:
                return r["title"]
            try:
                import json as _json
                meta = _json.loads(
                    _json.loads(r["raw_json"] or "{}")
                    .get("metadata_json") or "{}")
                return meta.get("disc_label") or "unknown disc"
            except Exception:
                return "unknown disc"

        def _kind(r):
            if r["title"]:
                return "linked"
            return "audio" if _label(r) == "Audio CD" else "unlinked"

        shown = [r for r in recent
                 if rip_filter == "all" or _kind(r) == rip_filter][:15]
        rows = "".join(
            "<tr>"
            f"<td class='num'>{r['id']}</td>"
            f"<td>{_esc(_label(r))} "
            + (_badge("audio CD", "info") if _kind(r) == "audio"
               else _badge("unlinked", "warn")
               if _kind(r) == "unlinked" else "")
            + "</td>"
            f"<td class='num'>{_esc(r.get('year') or '')}</td>"
            f"<td>{_status_badge(r['status'])}</td>"
            f"<td>{_rel_time(r['started_at'])}</td></tr>"
            for r in shown)
        filters = "".join(
            f"<a href='/ripper?filter={v}'"
            f"{' class=on aria-current=true' if rip_filter == v else ''}>"
            f"{label}</a>"
            for v, label in (("all", "All"), ("unlinked", "Unlinked"),
                             ("audio", "Audio CD"),
                             ("linked", "Linked")))
        recent_html = (
            f"<div class='bar' style='margin-bottom:.8rem'>"
            f"<span class='segmented'>{filters}</span></div>"
            + ("<div class='table-wrap'><table><tr>"
               "<th class='num'>#</th><th>Title</th>"
               "<th class='num'>Year</th><th>Status</th>"
               f"<th>Started</th></tr>{rows}</table></div>"
               if shown else
               _empty("No rips in this view",
                      "Try a different filter.")))

        drive_cards = []
        for d in drives:
            present = d["status"] == "present"
            worker = d.get("mapped_worker") or ""
            opts = "".join(
                f"<option value='{w}'"
                f"{' selected' if worker == w else ''}>"
                f"{w or 'unmapped'}</option>"
                for w in ("", "ripper-1", "ripper-2",
                          "ripper-3", "ripper-4"))
            start_disabled = "" if present and worker else " disabled"
            identity = d["identity"]
            short_identity = (identity if len(identity) <= 42
                              else identity[:39] + "…")
            badge_html = (_badge("present", "good") if present
                          else _badge("missing", "warn"))
            worker_badge = (
                f"<span data-worker-badge>{_badge(worker, 'info')}</span>"
                if worker else _badge("unmapped", "warn"))
            drive_cards.append(
                f"<div class='card' data-drive-card "
                f"data-identity='{_esc(identity)}' "
                f"data-worker='{_esc(worker)}'>"
                f"<div class='bar'><h3>"
                f"{_esc(d.get('label') or identity)}</h3>"
                f"{badge_html}{worker_badge}"
                "<span data-running-badge></span></div>"
                "<dl class='kv'>"
                f"<dt>Device</dt><dd class='mono'>"
                f"{_esc(d.get('device_path') or '—')}"
                f"{' · ' + _esc(d['sg_path']) if d.get('sg_path') else ''}"
                "</dd>"
                f"<dt>Last seen</dt><dd>{_rel_time(d.get('last_seen_at'))}"
                "</dd>"
                f"<dt>Identity</dt><dd class='mono' "
                f"title='{_esc(identity)}'>{_esc(short_identity)} "
                "<button class='btn ghost small' type='button' "
                f"data-copy-text='{_esc(identity)}'>Copy</button></dd>"
                "</dl>"
                "<div data-worker-activity></div>"
                "<div class='bar'>"
                "<label class='field'>Worker"
                f"<select data-map='{_esc(identity)}'>{opts}</select>"
                "</label></div>"
                "<div class='bar' style='margin-top:.7rem'>"
                "<button class='btn primary' type='button' "
                f"data-rip='start' data-worker='{_esc(worker)}' "
                f"data-device='{_esc(d.get('device_path') or '')}'"
                f"{start_disabled}>Start</button>"
                "<button class='btn danger' type='button' "
                f"data-rip='stop' data-worker='{_esc(worker)}'"
                f"{start_disabled}>Stop</button>"
                "<button class='btn' type='button' "
                f"data-rip='restart' data-worker='{_esc(worker)}' "
                f"data-device='{_esc(d.get('device_path') or '')}'"
                f"{start_disabled}>Restart</button>"
                + ("<button class='btn ghost' type='button' "
                   f"data-eject='{_esc(d.get('device_path') or '')}'>"
                   "Eject</button>" if present else "")
                + "</div></div>")
        present_count = sum(1 for d in drives if d["status"] == "present")
        if drive_cards:
            drives_html = (f"<div class='cards rows'>{''.join(drive_cards)}"
                           "</div>")
        else:
            drives_html = _empty(
                "No drives discovered",
                "Plug in an optical drive and it appears here, "
                "mapped to the next free worker.")
        if drives_error:
            drives_html = (
                _banner("warn",
                        "<b>Drive discovery failed.</b>"
                        f"<span class='grow'>{_esc(drives_error)} — "
                        "showing the stored registry.</span>")
                + drives_html)
        drives_html += (
            "<p class='muted' id='ripstat' aria-live='polite'></p>"
            "<div id='extra-workers'></div>")

        body = (
            _page_head("Ripper",
                       "Drives, workers, and recent rips.")
            + "<div class='stats'>"
            + "".join(_stat(k, f"{v:,}") for k, v in stats) + "</div>"
            + _section("Drives & workers", drives_html,
                       meta=f"{present_count} present",
                       section_id="drives")
            + _section("Recent rips", recent_html)
            + f"<script>{JS_RIPPER}</script>")
        return Response(_page("Ripper", "Ripper", body),
                        mimetype="text/html")

    @app.get("/drives")
    def drives_redirect():
        return redirect("/ripper#drives", code=302)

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


    # -------------------------------------------------------- Add Video
    # YouTube -> Kids TV (Dec 22, 2026). Backend in downloads.py;
    # the manager thread claims queued jobs immediately, outside
    # the transcode window.
    def _download_manager():
        from .downloads import get_manager

        def jellyfin_hook():
            key = os.environ.get("JELLYFIN_API_KEY", "")
            if not key:
                return ("in Kids TV folder (no Jellyfin API key set, "
                        "so no library/scan step)")
            from .jellyfin import JellyfinClient
            client = JellyfinClient(
                reachable_url(os.environ.get(
                    "JELLYFIN_URL", "http://127.0.0.1:8096")), key)
            state = client.ensure_kids_tv_library()
            client.trigger_library_scan()
            return ("in Kids TV -- Jellyfin library created, scan "
                    "triggered" if state.get("created") else
                    "in Kids TV -- Jellyfin scan triggered")

        def notify_hook(message):
            webhook = os.environ.get("DISCORD_WEBHOOK_URL", "")
            if not webhook:
                return
            from .alerts import send_discord
            from .settings import get_bool
            c = con()
            try:
                if not get_bool(c, "alerts_enabled"):
                    return
            finally:
                c.close()
            send_discord(webhook, message)

        return get_manager(cfg, jellyfin_hook=jellyfin_hook,
                           notify_hook=notify_hook)

    if os.environ.get("ENABLE_DOWNLOAD_WORKER", "true") \
            .strip().lower() not in ("0", "false", "no"):
        try:
            _mgr = _download_manager()
            # Only auto-start where the media root actually exists
            # (the server); tests and laptops start on first queue.
            if _mgr.root.parent.exists():
                _mgr.ensure_started()
        except Exception:
            pass  # Add Video degrades; the rest of the dashboard must not

    _library_cache = {"at": 0.0, "value": None}

    def _library_state():
        import time as _time
        if _library_cache["value"] is not None and \
                _time.time() - _library_cache["at"] < 60:
            return _library_cache["value"]
        key = os.environ.get("JELLYFIN_API_KEY", "")
        if not key:
            value = {"exists": None,
                     "note": "No Jellyfin API key set -- downloads "
                             "land in the Kids TV folder, but the "
                             "library/scan step is skipped."}
        else:
            try:
                from .jellyfin import JellyfinClient
                client = JellyfinClient(
                    reachable_url(os.environ.get(
                        "JELLYFIN_URL", "http://127.0.0.1:8096")),
                    key, timeout=5)
                folder = client.kids_tv_library()
                value = {"exists": bool(folder),
                         "name": (folder or {}).get("Name")}
            except Exception as exc:
                value = {"exists": None,
                         "note": "Could not ask Jellyfin about the "
                                 f"Kids TV library: {exc}"}
        _library_cache.update(at=_time.time(), value=value)
        return value

    @app.get("/add-video")
    def add_video_page():
        from .downloads import list_jobs
        manager = _download_manager()
        c = con()
        try:
            jobs = list_jobs(c)
        finally:
            c.close()
        if jobs:
            rows = "".join(
                "<tr><td><b>" + _esc(j["show_name"]) + "</b> S"
                + f"{j['season']:02d}E{j['episode']:02d}<br>"
                + _esc(j["title"]) + "</td><td>"
                + _status_badge(j["status"])
                + ("<br><span class='muted'>"
                   + _esc(j["error"] or j["detail"] or "")
                   + "</span>" if (j["error"] or j["detail"]) else "")
                + "</td><td></td></tr>"
                for j in jobs)
            jobs_html = ("<div class='table-wrap'><table>"
                         "<tr><th>Episode</th><th>Status</th><th></th>"
                         f"</tr>{rows}</table></div>")
        else:
            jobs_html = _empty(
                "No downloads yet",
                "Paste a YouTube URL above -- PBS KIDS episodes "
                "land here.")
        form = (
            "<div class='bar'>"
            "<input id='av-url' type='url' inputmode='url' "
            "placeholder='Paste a YouTube video URL' "
            "style='flex:1;min-width:16rem' autocomplete='off'>"
            "<button class='btn primary' type='button' id='av-fetch'>"
            "Fetch</button></div>"
            "<p class='muted' id='av-note' aria-live='polite'>"
            "Public videos only -- no YouTube login is stored on "
            "the server.</p>"
            "<div class='banner warn' id='av-library' hidden></div>"
            "<div id='av-preview' hidden>"
            "<div class='banner bad' id='av-duplicate' hidden></div>"
            "<div class='av-grid'>"
            "<div><img id='av-thumb' alt='Video thumbnail'>"
            "<p id='av-meta' style='margin:.6rem 0 0'></p></div>"
            "<div class='av-fields'>"
            "<label class='field'>Show"
            "<input id='av-show' list='av-shows'>"
            "<datalist id='av-shows'></datalist></label>"
            "<label class='field'>Season"
            "<input id='av-season' type='number' min='0' max='99'>"
            "</label>"
            "<label class='field'>Episode"
            "<input id='av-episode' type='number' min='1' max='999'>"
            "</label>"
            "<label class='field wide'>Episode title"
            "<input id='av-title'></label>"
            "<div class='field wide'><span>Quality</span>"
            "<div class='quality' id='av-quality'></div></div>"
            "<div class='field wide'><span>Will save as</span>"
            "<span class='mono' id='av-path'></span></div>"
            "<div class='wide bar'>"
            "<button class='btn primary' type='button' "
            "id='av-download'>Download to Kids TV</button>"
            "</div></div></div></div>")
        body = (
            _page_head(
                "Add Video",
                "YouTube into the Kids TV library. Downloads start "
                "right away, one at a time.",
                actions="<span class='badge' id='av-version'>"
                        f"yt-dlp {_esc(manager.version())}</span>"
                        "<button class='btn small' type='button' "
                        "id='av-update'>Update yt-dlp</button>")
            + _section("New video", form,
                       meta=f"folder: {_esc(manager.root)}")
            + _section("Downloads",
                       f"<div id='av-jobs'>{jobs_html}</div>",
                       meta="newest first")
            + f"<script>{JS_ADD_VIDEO}</script>")
        return Response(_page("Add Video", "Add Video", body),
                        mimetype="text/html")

    @app.post("/api/downloads/preview")
    def api_downloads_preview():
        from .downloads import (DownloadError, fetch_info,
                                preview_payload)
        manager = _download_manager()
        data = request.get_json(silent=True) or {}
        try:
            info = fetch_info(data.get("url") or "")
        except DownloadError as exc:
            return jsonify({"error": str(exc)}), 400
        c = con()
        try:
            return jsonify(preview_payload(info, manager.root, c))
        finally:
            c.close()

    @app.get("/api/downloads/next-episode")
    def api_downloads_next_episode():
        from .downloads import next_episode
        manager = _download_manager()
        try:
            season = int(request.args.get("season", "1"))
        except ValueError:
            season = 1
        c = con()
        try:
            return jsonify({"episode": next_episode(
                manager.root, c,
                request.args.get("show") or "Kids TV", season)})
        finally:
            c.close()

    @app.get("/api/downloads")
    def api_downloads():
        from .downloads import list_jobs
        manager = _download_manager()
        c = con()
        try:
            jobs = list_jobs(c)
        finally:
            c.close()
        return jsonify({
            "jobs": jobs,
            "ytdlp_version": manager.version(),
            "kids_tv_root": str(manager.root),
            "library": _library_state(),
        })

    @app.post("/api/downloads")
    def api_downloads_create():
        from .downloads import DownloadError, enqueue
        manager = _download_manager()
        data = request.get_json(silent=True) or {}
        c = con()
        try:
            job = enqueue(c, manager.root, data)
        except DownloadError as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            c.close()
        manager.ensure_started()
        return jsonify({"job": job}), 201

    @app.post("/api/downloads/<int:job_id>/cancel")
    def api_downloads_cancel(job_id):
        from .downloads import DownloadError
        try:
            job = _download_manager().cancel(job_id)
        except DownloadError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"job": job})

    @app.post("/api/downloads/<int:job_id>/retry")
    def api_downloads_retry(job_id):
        from .downloads import DownloadError
        try:
            job = _download_manager().retry(job_id)
        except DownloadError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"job": job})

    @app.post("/api/downloads/update-ytdlp")
    def api_downloads_update():
        from .downloads import DownloadError
        try:
            return jsonify(_download_manager().update_ytdlp())
        except DownloadError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/downloads/ensure-library")
    def api_downloads_ensure_library():
        manager = _download_manager()
        try:
            manager.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return jsonify({
                "error": f"Could not create {manager.root}: {exc}"}), 500
        key = os.environ.get("JELLYFIN_API_KEY", "")
        if not key:
            return jsonify({
                "error": "No Jellyfin API key set -- create the "
                         "Kids TV library in Jellyfin by hand "
                         "(type: Shows, folder: /media/Kids TV, "
                         "metadata downloaders off)."}), 400
        from .jellyfin import JellyfinClient
        client = JellyfinClient(
            reachable_url(os.environ.get(
                "JELLYFIN_URL", "http://127.0.0.1:8096")), key)
        try:
            state = client.ensure_kids_tv_library()
            client.trigger_library_scan()
        except Exception as exc:
            return jsonify({
                "error": f"Jellyfin library create failed: {exc}"}), 502
        _library_cache.update(at=0.0, value=None)
        return jsonify({
            "library": state,
            "message": ("Kids TV library created in Jellyfin "
                        "(Shows type, local metadata only); scan "
                        "triggered." if state.get("created") else
                        "Kids TV library already exists in Jellyfin; "
                        "scan triggered.")})

    # --------------------------------------------------------- Settings
    @app.route("/settings", methods=["GET", "POST"])
    def settings_page():
        from .settings import DEFAULTS, all_settings, set_setting
        bool_keys = ("alerts_enabled", "scan_before_sync")
        int_keys = ("sync_interval_minutes", "stale_after_minutes",
                    "alert_cooldown_minutes", "backup_interval_days")
        c = con()
        try:
            message = ""
            error = ""
            if request.method == "POST":
                for key in DEFAULTS:
                    if key in bool_keys:
                        if f"{key}__present" in request.form:
                            set_setting(
                                c, key,
                                "true" if request.form.get(key)
                                else "false")
                        continue
                    value = request.form.get(key)
                    if value is None:
                        continue
                    value = value.strip()
                    if key in int_keys:
                        try:
                            number = int(value)
                            if number < 1:
                                raise ValueError
                        except ValueError:
                            error = f"{key} must be a whole number ≥ 1."
                            continue
                        value = str(number)
                    # alerts_muted may be cleared to empty.
                    set_setting(c, key, value)
                c.commit()
                message = ("Saved. Scheduler picks changes up next cycle."
                           if not error else "Saved with one problem:")
            values = all_settings(c)
        finally:
            c.close()

        def number_field(key, label, unit):
            return (f"<label class='field'>{label}"
                    f"<span class='bar'><input type='number' min='1' "
                    f"name='{key}' value='{_esc(values[key])}' "
                    f"style='width:8rem'><span class='muted'>{unit}"
                    "</span></span></label>")

        def toggle_field(key, label):
            checked = (" checked" if values[key].strip().lower()
                       in ("1", "true", "yes", "on") else "")
            return (f"<input type='hidden' name='{key}__present' "
                    "value='1'>"
                    f"<label class='switch'><input type='checkbox' "
                    f"name='{key}'{checked}> {label}</label>")

        sync_fields = (
            "<div class='form-grid'>"
            + number_field("sync_interval_minutes",
                           "Auto-sync interval", "minutes")
            + number_field("stale_after_minutes",
                           "Stale-sync warning after", "minutes")
            + toggle_field("scan_before_sync",
                           "Trigger Jellyfin scan before sync")
            + "</div>")
        alert_fields = (
            "<div class='form-grid'>"
            + toggle_field("alerts_enabled", "Discord health alerts")
            + number_field("alert_cooldown_minutes",
                           "Alert repeat cooldown", "minutes")
            + "<label class='field'>Muted alerts"
              "<input name='alerts_muted' "
              f"value='{_esc(values['alerts_muted'])}' "
              "placeholder='radarr:*,sonarr:*'>"
              "<span class='muted'>Comma list, system:check or "
              "system:*</span></label>"
            + "</div>")
        backup_fields = (
            "<div class='form-grid'>"
            + number_field("backup_interval_days",
                           "Canonical DB backup every", "days")
            + "</div>")
        services = "".join(
            "<tr>"
            f"<td>{name}</td><td>"
            + (_badge("configured", "good") if os.environ.get(key)
               else _badge("not set", "warn"))
            + "</td></tr>"
            for name, key in (("Jellyfin", "JELLYFIN_API_KEY"),
                              ("Seerr", "JELLYSEERR_API_KEY"),
                              ("Radarr", "RADARR_API_KEY"),
                              ("Sonarr", "SONARR_API_KEY"),
                              ("Discord alerts", "DISCORD_WEBHOOK_URL"),
                              ("TMDB", "TMDB_API_KEY")))
        notice = ""
        if message:
            notice = _banner(
                "bad" if error else "good",
                f"<b>{_esc(message)}</b>"
                + (f"<span class='grow'>{_esc(error)}</span>"
                   if error else ""))
        body = (
            _page_head("Settings",
                       "Sync, alerts, and backups. Keys stay "
                       "server-side.")
            + notice
            + "<form method='post'>"
            + _section("Sync", sync_fields)
            + _section("Alerts", alert_fields)
            + _section("Backups", backup_fields)
            + "<div class='bar'><button class='btn primary' "
              "type='submit'>Save settings</button></div></form>"
            + "<div style='height:1rem'></div>"
            + _section(
                "Connections",
                "<div class='table-wrap'><table><tr><th>Service</th>"
                f"<th>Status</th></tr>{services}</table></div>",
                meta="API keys are never shown"))
        return Response(_page("Settings", "Settings", body),
                        mimetype="text/html")

    # ------------------------------------------------------- Styleguide
    @app.get("/styleguide")
    def styleguide_page():
        swatches = "".join(
            f"<div class='swatch'><i style='background:var(--{name})'>"
            f"</i><span class='mono'>--{name}</span></div>"
            for name in ("bg", "surface", "surface2", "surface3",
                         "border", "text", "muted", "accent"))
        components = (
            "<div class='bar'>"
            "<button class='btn primary' type='button'>Primary</button>"
            "<button class='btn' type='button'>Secondary</button>"
            "<button class='btn danger' type='button'>Danger</button>"
            "<button class='btn ghost' type='button'>Ghost</button>"
            "<button class='btn' type='button' disabled>Disabled"
            "</button></div>"
            "<div class='bar' style='margin-top:.8rem'>"
            + _badge("neutral") + _badge("good", "good")
            + _badge("warn", "warn") + _badge("bad", "bad")
            + _badge("info", "info") + "</div>"
            "<div class='progress' style='margin-top:1rem'>"
            "<i style='width:62%'></i></div>"
            "<dl class='kv'><dt>Label</dt><dd>Value</dd>"
            "<dt>Device</dt><dd class='mono'>/dev/sr1</dd></dl>")
        body = (
            _page_head("Styleguide",
                       "The local design system: tokens and components. "
                       "Borrowed patterns, no framework.")
            + _section("Tokens",
                       f"<div class='cards'>{swatches}</div>",
                       meta="CSS variables, light + dark")
            + _section("Components", components)
            + _section("Stats",
                       "<div class='stats' style='margin:0'>"
                       + _stat("In Jellyfin", "956")
                       + _stat("Health issues", "8", attn=True)
                       + "</div>")
            + _section("Banners & empty states",
                       _banner("good", "<b>Yes — in Jellyfin.</b>")
                       + _banner("warn", "<b>Sync stale.</b>")
                       + _empty("Nothing here yet",
                                "Empty states say what would fill them."))
            + _section(
                "Rules",
                "<ul>"
                "<li>Page head, then sections. No naked paragraphs."
                "</li>"
                "<li>Status is a badge; facts are label:value rows.</li>"
                "<li>Only badge exceptions (the scope says the rest)."
                "</li>"
                "<li>No inline event handlers — data-action + one "
                "delegated listener.</li>"
                "<li>Server-render first paint; JS enhances and polls."
                "</li>"
                "<li>Relative times, absolute on hover.</li>"
                "</ul>"))
        return Response(_page("Styleguide", "", body),
                        mimetype="text/html")

    # ---------------------------------------------------------- Posters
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
