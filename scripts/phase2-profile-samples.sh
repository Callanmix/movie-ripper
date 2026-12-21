#!/usr/bin/env bash
# Profile evidence: queue audit + 45s sample encodes at a qp ladder
# for representative DVD feature / Blu-ray feature / extras.
# Video-only samples; writes temp files under /data/profile-test.
set -u
docker exec ripper-service sh -c 'test -f /data/PAUSE && echo "worker PAUSED (good)" || echo "WARNING worker not paused"'
docker exec -i ripper-service python3 - <<'PY'
import json, os, re, sqlite3, subprocess
c = sqlite3.connect('/data/station.db')
c.row_factory = sqlite3.Row
def show(t, sql):
    print('==', t, '==')
    for r in c.execute(sql): print('  ', tuple(r))
show('field_order by kind/cls', """SELECT kind, cls, json_extract(info,'$.field_order'),
  COUNT(*) FROM jobs WHERE status='queued' GROUP BY 1,2,3 ORDER BY 1,2,4 DESC""")
show('features under 20 min (likely misclassified)', """SELECT cls, COUNT(*),
  ROUND(SUM(size_bytes)/1e9,1) FROM jobs WHERE status='queued'
  AND kind='feature' AND duration<1200 GROUP BY cls""")
show('feature duration buckets', """SELECT cls,
  SUM(duration<1200), SUM(duration BETWEEN 1200 AND 3600),
  SUM(duration>3600) FROM jobs WHERE status='queued'
  AND kind='feature' GROUP BY cls""")
# audio codec census from info json
from collections import Counter
ac = Counter(); subs = Counter()
for (info,) in c.execute("SELECT info FROM jobs WHERE status='queued' AND kind='feature'"):
    d = json.loads(info)
    for a in d['audio']: ac[(a['codec'], a['channels'])] += 1
    subs[d['n_sub'] > 0] += 1
print('== feature audio tracks ==', dict(ac.most_common()))
print('== features with subtitles ==', dict(subs))

def pick(sql):
    r = c.execute(sql).fetchone()
    return r['path'] if r else None
samples = [
 ('bluray-feature', pick("""SELECT path FROM jobs WHERE status='queued'
   AND kind='feature' AND cls='bluray' ORDER BY path LIMIT 1""")),
 ('dvd-feature', pick("""SELECT path FROM jobs WHERE status='queued'
   AND kind='feature' AND cls='dvd' AND duration BETWEEN 4800 AND 8400
   ORDER BY ABS(size_bytes-5e9) LIMIT 1""")),
 ('dvd-extra', pick("""SELECT path FROM jobs WHERE status='queued'
   AND kind='extra' AND cls='dvd' AND duration BETWEEN 180 AND 900
   ORDER BY ABS(size_bytes-2.5e8) LIMIT 1""")),
 ('bluray-extra', pick("""SELECT path FROM jobs WHERE status='queued'
   AND kind='extra' AND cls='bluray' AND duration BETWEEN 180 AND 900
   ORDER BY ABS(size_bytes-1e9) LIMIT 1""")),
]
os.makedirs('/data/profile-test', exist_ok=True)
for label, src in samples:
    if not src:
        print(label, 'NO SAMPLE'); continue
    row = c.execute("SELECT duration, size_bytes, info FROM jobs WHERE path=?", (src,)).fetchone()
    info = json.loads(row['info'])
    start = min(900, row['duration'] * 0.4)
    print(f"\n== {label}: {src}")
    print(f"   {info['width']}x{info['height']} {info['vcodec']} field={info['field_order']}"
          f" src {row['size_bytes']/1e9:.2f}GB {info['kbps']/1000:.1f}Mbps total")
    ladder = [(22,0),(24,0),(26,0),(28,0)] if 'feature' in label else \
             [(28,720),(30,720),(30,480),(32,480)]
    for qp, maxh in ladder:
        out = f"/data/profile-test/{label}-qp{qp}-h{maxh}.mkv"
        vf = []
        if info.get('field_order') in ('tt','bb','tb','bt'):
            vf.append('bwdif=mode=send_frame:parity=auto:deint=interlaced')
        if maxh and info['height'] > maxh:
            vf.append(f'scale=-2:{maxh}:flags=lanczos')
        vf += ['format=nv12','hwupload']
        cmd = ['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',
               '-vaapi_device','/dev/dri/renderD128','-ss',str(start),'-t','45',
               '-i',src,'-map','0:v:0','-vf',','.join(vf),
               '-c:v','hevc_vaapi','-qp',str(qp),'-an','-f','matroska',out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"   qp{qp} h{maxh}: FAILED {r.stderr.strip()[-200:]}"); continue
        kbps = os.path.getsize(out) * 8 / 45 / 1000
        # SSIM vs source segment (source scaled the same way, no deinterlace compare)
        scale = f"[0:v]scale=-2:{maxh}:flags=lanczos[a];[a][1:v]ssim" if maxh and info['height'] > maxh else '[0:v][1:v]ssim'
        s = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-ss',str(start),'-t','45',
                            '-i',src,'-i',out,'-lavfi',scale,'-f','null','-'],
                           capture_output=True, text=True)
        m = re.search(r'All:([0-9.]+)', s.stderr)
        print(f"   qp{qp} h{maxh or info['height']}: video {kbps/1000:.2f} Mbps"
              f"  SSIM {m.group(1) if m else '?'}"
              f"  est. full {kbps*1000*row['duration']/8/1e9:.2f} GB video-only")
print('\nSAMPLES_DONE')
PY
