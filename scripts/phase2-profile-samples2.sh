#!/usr/bin/env bash
# Round 2: lower qp ladder, 3 segments per sample averaged,
# SSIM with normalized format/pts. Video-only, temp in /data/profile-test.
set -u
docker exec -i ripper-service python3 - <<'PY'
import json, os, re, sqlite3, subprocess
c = sqlite3.connect('/data/station.db'); c.row_factory = sqlite3.Row
def pick(sql):
    r = c.execute(sql).fetchone(); return r['path'] if r else None
samples = [
 ('bluray-feature', pick("SELECT path FROM jobs WHERE status='queued' AND kind='feature' AND cls='bluray' ORDER BY path LIMIT 1"), [16,18,20,22,24], 0),
 ('dvd-feature', pick("SELECT path FROM jobs WHERE status='queued' AND kind='feature' AND cls='dvd' AND duration BETWEEN 4800 AND 8400 ORDER BY ABS(size_bytes-5e9) LIMIT 1"), [16,18,20,22,24], 0),
 ('bluray-extra720', pick("SELECT path FROM jobs WHERE status='queued' AND kind='extra' AND cls='bluray' AND duration BETWEEN 180 AND 900 ORDER BY ABS(size_bytes-1e9) LIMIT 1"), [22,24,26,28], 720),
 ('dvd-extra', pick("SELECT path FROM jobs WHERE status='queued' AND kind='extra' AND cls='dvd' AND duration BETWEEN 180 AND 900 ORDER BY ABS(size_bytes-2.5e8) LIMIT 1"), [24,26,28,30], 480),
]
os.makedirs('/data/profile-test', exist_ok=True)
for label, src, ladder, maxh in samples:
    row = c.execute("SELECT duration, size_bytes, info FROM jobs WHERE path=?", (src,)).fetchone()
    info = json.loads(row['info']); dur = row['duration']
    print(f"\n== {label}: {src}")
    print(f"   {info['width']}x{info['height']} {info['vcodec']} field={info['field_order']} src {info['kbps']/1000:.1f}Mbps total")
    for qp in ladder:
        rates, ssims = [], []
        for frac in (0.25, 0.5, 0.75):
            start = dur * frac
            out = f"/data/profile-test/{label}-qp{qp}-{int(frac*100)}.mkv"
            vf = []
            if info.get('field_order') in ('tt','bb','tb','bt'):
                vf.append('bwdif=mode=send_frame:parity=auto:deint=interlaced')
            if maxh and info['height'] > maxh:
                vf.append(f'scale=-2:{maxh}:flags=lanczos')
            vf += ['format=nv12','hwupload']
            r = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',
                '-vaapi_device','/dev/dri/renderD128','-ss',str(start),'-t','30','-i',src,
                '-map','0:v:0','-vf',','.join(vf),'-c:v','hevc_vaapi','-qp',str(qp),
                '-an','-f','matroska',out], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"   qp{qp}: encode FAILED {r.stderr.strip()[-160:]}"); rates=[]; break
            rates.append(os.path.getsize(out)*8/30/1000)
            pre = []
            if info.get('field_order') in ('tt','bb','tb','bt'):
                pre.append('bwdif=mode=send_frame:parity=auto:deint=interlaced')
            if maxh and info['height'] > maxh:
                pre.append(f'scale=-2:{maxh}:flags=lanczos')
            chain = ','.join(pre + ['format=yuv420p','setpts=PTS-STARTPTS'])
            lavfi = f"[0:v]{chain}[a];[1:v]format=yuv420p,setpts=PTS-STARTPTS[b];[a][b]ssim"
            s = subprocess.run(['ffmpeg','-nostdin','-hide_banner','-ss',str(start),'-t','30',
                '-i',src,'-i',out,'-lavfi',lavfi,'-f','null','-'],
                capture_output=True, text=True)
            m = re.search(r'All:([0-9.]+)', s.stderr)
            if m: ssims.append(float(m.group(1)))
            elif frac == 0.25:
                print('   SSIM debug:', s.stderr.strip().splitlines()[-1][:200] if s.stderr.strip() else 'no stderr')
        if rates:
            avg = sum(rates)/len(rates)
            ss = f"{sum(ssims)/len(ssims):.4f}" if ssims else '?'
            print(f"   qp{qp}: video {avg/1000:.2f} Mbps avg  SSIM {ss}"
                  f"  est. full {avg*1000*dur/8/1e9:.2f} GB video-only")
print('\nSAMPLES2_DONE')
PY
