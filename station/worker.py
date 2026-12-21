"""The encoding worker: one job at a time, with a thermal guard and checks."""
import json
import os
import shlex
import signal
import subprocess
import threading
import time

from . import db, probe, thermal
from .util import in_window, mirror

EXPECTED_VCODEC = {"vaapi": "hevc", "libx265": "hevc", "libx264": "h264"}
INTERLACED = ("tt", "bb", "tb", "bt")
PAUSE_TEXT = {"thermal": "too hot, cooling down",
              "user": "paused from the dashboard",
              "window": "outside the nightly window"}


class Control:
    """State shared between the main loop and the monitor thread."""

    def __init__(self, cfg, ignore_window=False):
        self.cfg = cfg
        self.ignore_window = ignore_window
        self.proc = None
        self.job_id = None
        self.stopped = False
        self.hot = False
        self.temp = None
        self.reason = ""
        self.activity = "starting"
        self.detail = ""
        self.paused_seconds = 0.0
        self.quit = False
        self.lock = threading.Lock()


# ---------------------------------------------------------------- command


def audio_opts(prof, a, j):
    ch = a["channels"] or 2
    if prof.get("audio_codec"):  # forced re-encode, used for extras
        o = [f"-c:a:{j}", prof["audio_codec"], f"-b:a:{j}", prof["audio_bitrate"]]
        if prof.get("audio_channels"):
            o += [f"-ac:a:{j}", str(prof["audio_channels"])]
        return o
    if a["codec"] in prof["audio_copy_codecs"]:
        return [f"-c:a:{j}", "copy"]
    rate = prof["audio_surround_bitrate"] if ch >= 3 else prof["audio_stereo_bitrate"]
    o = [f"-c:a:{j}", "eac3", f"-b:a:{j}", rate]
    if ch > 6:
        o += [f"-ac:a:{j}", "6"]
    return o


def kept_audio(prof, info):
    audio = info["audio"]
    return audio if prof.get("keep_all_audio", True) else audio[:1]


def build_cmd(cfg, info, prof, src, part):
    enc = cfg["encoder"]
    backend = enc["backend"]
    interlaced = info.get("field_order") in INTERLACED
    # Hardware decode keeps frames on the GPU: measured 2026-12-20 on the
    # 2400G, peak 75.9C vs 86C for software decode (load ~3 vs ~8).
    # Interlaced sources stay on the CPU path so bwdif can run.
    hw_decode = (backend == "vaapi" and enc.get("hw_decode", True)
                 and not interlaced)
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    if backend == "vaapi":
        cmd += ["-vaapi_device", enc["vaapi_device"]]
    if hw_decode:
        cmd += ["-hwaccel", "vaapi", "-hwaccel_output_format", "vaapi"]
    cmd += ["-i", src, "-progress", "pipe:1", "-nostats",
            "-max_muxing_queue_size", "4096", "-map", "0:v:0"]
    vf = []
    if enc.get("deinterlace", True) and interlaced:
        vf.append("bwdif=mode=send_frame:parity=auto:deint=interlaced")
    max_h = int(prof.get("max_height") or 0)
    if max_h and info["height"] > max_h:
        if hw_decode:
            vf.append(f"scale_vaapi=w=-2:h={max_h}:format=nv12")
        else:
            vf.append(f"scale=-2:{max_h}:flags=lanczos")
    q = str(prof["qp"])
    if backend == "vaapi":
        if not hw_decode:
            vf += ["format=nv12", "hwupload"]
        vcodec = ["-c:v", "hevc_vaapi", "-qp", q]
    elif backend == "libx265":
        vcodec = ["-c:v", "libx265", "-preset", enc.get("x265_preset", "fast"),
                  "-crf", q, "-pix_fmt", "yuv420p"]
    else:
        vcodec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", q,
                  "-pix_fmt", "yuv420p"]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    cmd += vcodec
    keep = kept_audio(prof, info)
    for a in keep:
        cmd += ["-map", f"0:a:{a['idx']}"]
    for j, a in enumerate(keep):
        cmd += audio_opts(prof, a, j)
    if prof.get("keep_subtitles", True) and info["n_sub"]:
        cmd += ["-map", "0:s?", "-c:s", "copy"]
    cmd += ["-f", "matroska", part]
    return cmd


# ----------------------------------------------------------------- verify


def verify(cfg, info, prof, src, part):
    """Is the output a sane, audible copy of the source? Returns (ok, message)."""
    try:
        out = probe.summarize(part)
    except Exception as exc:
        return False, f"could not read the output file: {exc}"
    want = EXPECTED_VCODEC[cfg["encoder"]["backend"]]
    if out["vcodec"] != want:
        return False, f"output video is {out['vcodec']}, expected {want}"
    d0, d1 = info["duration"], out["duration"]
    if abs(d0 - d1) > max(3.0, 0.01 * d0):
        return False, f"output is {d1:.0f}s long but the source is {d0:.0f}s"
    keep = kept_audio(prof, info)
    if keep:
        if len(out["audio"]) != len(keep):
            return False, (f"output has {len(out['audio'])} audio track(s), "
                           f"expected {len(keep)}")
        # The test that catches silent audio: compare loudness against the source.
        span = min(15.0, d0 * 0.2)
        for frac in (0.3, 0.65):
            start = d0 * frac
            src_max = probe.max_volume(src, start, span, keep[0]["idx"])
            out_max = probe.max_volume(part, start, span, 0)
            if src_max is not None and src_max > -45 and (out_max is None or out_max < -60):
                return False, (f"audio is silent in the output near "
                               f"{int(start // 60)}:{int(start % 60):02d} "
                               "but not in the source")
    return True, "ok"


# ---------------------------------------------------------------- monitor


def monitor(ctl):
    cfg = ctl.cfg
    conn = db.connect(cfg)
    th = cfg["thermal"]
    sample = max(1.0, float(th["sample_seconds"]))
    pause_file = os.path.join(cfg["paths"]["data_dir"], "PAUSE")
    last, last_prune, warned = time.time(), 0.0, False
    while not ctl.quit:
        now = time.time()
        dt, last = now - last, now
        t = thermal.read_temp(th.get("temp_file") or None)
        ctl.temp = t
        if t is None:
            if not warned:
                print("warning: no temperature sensor found, thermal guard is off",
                      flush=True)
                warned = True
        elif t >= th["pause_above_c"]:
            ctl.hot = True
        elif t <= th["resume_below_c"]:
            ctl.hot = False
        user = os.path.exists(pause_file)
        sched = cfg["schedule"]
        outside = (sched["enforce"] and not ctl.ignore_window
                   and not sched["finish_current_outside_window"]
                   and not in_window(cfg))
        reason = "thermal" if ctl.hot else "user" if user else "window" if outside else ""
        with ctl.lock:
            p = ctl.proc
            if p is not None and p.poll() is None:
                try:
                    if reason and not ctl.stopped:
                        p.send_signal(signal.SIGSTOP)
                        ctl.stopped = True
                    elif not reason and ctl.stopped:
                        p.send_signal(signal.SIGCONT)
                        ctl.stopped = False
                except ProcessLookupError:
                    pass
                if ctl.stopped:
                    ctl.paused_seconds += dt
            ctl.reason = reason
            stopped = ctl.stopped
        if stopped:
            state, detail = "paused", PAUSE_TEXT.get(reason, "")
        else:
            state, detail = ctl.activity, ctl.detail
        try:
            db.set_meta(conn, state=state, detail=detail, heartbeat=time.time(),
                        temp_c="" if t is None else f"{t:.1f}", reason=reason)
            db.record_temp(conn, t, state)
            if ctl.job_id and t is not None:
                conn.execute("UPDATE jobs SET peak_temp=MAX(COALESCE(peak_temp, 0), ?) "
                             "WHERE id=?", (t, ctl.job_id))
            if now - last_prune > 3600:
                conn.execute("DELETE FROM temps WHERE ts < ?", (now - 3 * 86400,))
                last_prune = now
        except Exception as exc:  # never let logging kill the guard
            print(f"monitor: {exc}", flush=True)
        time.sleep(sample)


# ------------------------------------------------------------------- jobs


def _fail(conn, jid, message, status="failed", **extra):
    db.update(conn, jid, status=status, error=message, finished_at=time.time(),
              progress=0, speed=None, fps=None, **extra)
    print(f"  {status}: {message}", flush=True)


def process(cfg, conn, ctl, job):
    jid, src = job["id"], job["path"]
    info = json.loads(job["info"])
    prof = cfg["profiles"].get(f"{job['kind']}_{job['cls']}",
                                cfg["profiles"][job["kind"]])
    rel = os.path.relpath(src, cfg["paths"]["media_root"])
    print(f"[{time.strftime('%H:%M:%S')}] {job['kind']:7} {rel}", flush=True)
    if not os.path.exists(src):
        return _fail(conn, jid, "the source file is missing")
    if os.stat(src).st_size != job["size_bytes"]:
        return _fail(conn, jid, "the file changed since the scan; run the scan again")

    out = mirror(cfg, src, cfg["paths"]["output_root"])
    part = out + ".part"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    for stale in (part, out + ".failed"):
        if os.path.exists(stale):
            os.remove(stale)
    logdir = os.path.join(cfg["paths"]["data_dir"], "logs")
    os.makedirs(logdir, exist_ok=True)
    logfile = os.path.join(logdir, f"job-{jid}.log")
    cmd = build_cmd(cfg, info, prof, src, part)

    started = time.time()
    db.update(conn, jid, status="running", started_at=started, progress=0,
              speed=None, fps=None, peak_temp=None, error=None, out_path=out,
              attempts=(job["attempts"] or 0) + 1)
    ctl.job_id, ctl.paused_seconds = jid, 0.0
    ctl.activity, ctl.detail = "encoding", ""
    with open(logfile, "w") as log:
        log.write(" ".join(shlex.quote(c) for c in cmd) + "\n\n")
        log.flush()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log,
                                text=True, bufsize=1)
        with ctl.lock:
            ctl.proc, ctl.stopped = proc, False
        block, last_write = {}, 0.0
        duration = info["duration"]
        for line in proc.stdout:
            k, _, v = line.strip().partition("=")
            block[k] = v
            if k != "progress":
                continue
            try:
                t = int(block.get("out_time_us") or block.get("out_time_ms") or 0) / 1e6
            except ValueError:
                t = 0.0
            speed = block.get("speed", "").strip().rstrip("x")
            fps = block.get("fps", "")
            if time.time() - last_write > 1.5 or v == "end":
                db.update(conn, jid, progress=min(99.9, 100.0 * t / duration),
                          speed=float(speed) if speed.replace(".", "", 1).isdigit() else None,
                          fps=float(fps) if fps.replace(".", "", 1).isdigit() else None)
                last_write = time.time()
            block = {}
        rc = proc.wait()
    with ctl.lock:
        ctl.proc, ctl.stopped = None, False
    ctl.job_id = None
    active = max(1.0, time.time() - started - ctl.paused_seconds)

    if rc != 0:
        tail = open(logfile).read().strip().splitlines()[-3:]
        if os.path.exists(part):
            os.remove(part)
        return _fail(conn, jid, "ffmpeg failed: " + " | ".join(tail)[-400:])

    ctl.activity, ctl.detail = "verifying", "checking the result"
    ok, msg = verify(cfg, info, prof, src, part)
    if not ok:
        os.replace(part, out + ".failed")
        return _fail(conn, jid, "check failed: " + msg, active_seconds=active)

    out_size = os.path.getsize(part)
    if out_size > job["size_bytes"] * cfg["output"]["max_ratio"]:
        os.remove(part)
        return _fail(conn, jid,
                     f"output was {out_size / job['size_bytes']:.0%} of the original, "
                     "so the original was kept", status="no_gain",
                     out_size=out_size, active_seconds=active)
    os.replace(part, out)
    db.update(conn, jid, status="done", progress=100, out_size=out_size,
              finished_at=time.time(), active_seconds=active,
              avg_speed=info["duration"] / active, speed=None, fps=None, error=None)
    print(f"  done: {job['size_bytes'] / 1e9:.2f} GB -> {out_size / 1e9:.2f} GB "
          f"({info['duration'] / active:.1f}x)", flush=True)


def run(cfg, max_jobs=0, ignore_window=False):
    conn = db.connect(cfg)
    conn.execute("UPDATE jobs SET status='queued' WHERE status='running'")
    ctl = Control(cfg, ignore_window)
    threading.Thread(target=monitor, args=(ctl,), daemon=True).start()
    data_dir = cfg["paths"]["data_dir"]
    pause_file, stop_file = (os.path.join(data_dir, n) for n in ("PAUSE", "STOP"))
    sched = cfg["schedule"]
    handled = 0
    print("Worker started. Backend:", cfg["encoder"]["backend"], flush=True)
    while True:
        if os.path.exists(stop_file):
            print("STOP file found, exiting.", flush=True)
            break
        if max_jobs and handled >= max_jobs:
            break
        if os.path.exists(pause_file):
            ctl.activity, ctl.detail = "paused", PAUSE_TEXT["user"]
            time.sleep(5)
            continue
        if ctl.hot:
            ctl.activity, ctl.detail = "paused", PAUSE_TEXT["thermal"]
            time.sleep(10)
            continue
        if sched["enforce"] and not ignore_window and not in_window(cfg):
            ctl.activity = "waiting"
            ctl.detail = f"waiting for {int(sched['window_start']):02d}:00"
            time.sleep(30)
            continue
        job = conn.execute("SELECT * FROM jobs WHERE status='queued' "
                           "ORDER BY priority, path LIMIT 1").fetchone()
        if job is None:
            if max_jobs:
                break
            ctl.activity, ctl.detail = "idle", "the queue is empty"
            time.sleep(30)
            continue
        process(cfg, conn, ctl, job)
        handled += 1
    ctl.quit = True
    db.set_meta(conn, state="stopped", detail="", heartbeat=time.time())
    return 0
