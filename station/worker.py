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


def window_override_until(cfg):
    """Epoch time until which the nightly window is overridden
    (dashboard "Start now"), or None. The file holds the expiry;
    an expired or unreadable file means no override."""
    path = os.path.join(cfg["paths"]["data_dir"], "WINDOW_OVERRIDE")
    try:
        until = float(open(path).read().strip())
    except (OSError, ValueError):
        return None
    return until if until > time.time() else None


class Control:
    """State shared between the main loop and the monitor thread."""

    def __init__(self, cfg, ignore_window=False, ignore_pause=False):
        self.cfg = cfg
        self.ignore_window = ignore_window
        # One-file test mode: PAUSE must not freeze the test encode.
        # The entrypoint worker still honors it for the full queue.
        self.ignore_pause = ignore_pause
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


ENGLISH = {"eng", "en", "english"}
UNKNOWN_LANG = {"", "und", "unknown", "zxx"}


def _lang(a):
    return (a.get("lang") or "").lower()


def _title(a):
    return (a.get("title") or "").lower()


def _is_commentary(a):
    return "commentary" in _title(a)


def _is_descriptive(a):
    t = _title(a)
    return any(w in t for w in ("descriptive", "audio description",
                                "visually impaired", "description for the blind"))


def _is_score(a):
    t = _title(a)
    return "isolated score" in t or "music only" in t or "score only" in t


def _is_special(a):
    return _is_commentary(a) or _is_descriptive(a) or _is_score(a)


def pick_main(audio):
    """The track a viewer would call 'the' soundtrack.

    Prefer a non-commentary English/untagged track; among those the
    default-flagged one, then most channels, then highest bitrate.
    Older queued probe data may lack title/default/bitrate - the
    .get() defaults keep this working until the next rescan.
    """
    cand = [a for a in audio if not _is_special(a)] or list(audio)
    pref = [a for a in cand if _lang(a) in ENGLISH | UNKNOWN_LANG]
    if pref:
        cand = pref
    return max(cand, key=lambda a: (bool(a.get("default")),
                                    a.get("channels") or 0,
                                    a.get("bitrate") or 0,
                                    -(a.get("idx") or 0)))


def audio_plan(prof, info):
    """Output audio tracks as [{src, role}], in output order.

    Feature policy (2026-12-20 decision: best quality now, theater
    later): the main track is copied untouched - TrueHD/DTS-HD/Atmos
    and DVD AC3/DTS all survive - and when its codec is not one TVs
    and phones handle natively, an E-AC3 compatibility track of the
    same audio follows it. Commentary/descriptive tracks shrink to
    AAC stereo. Duplicate same-language mixes and foreign dubs drop;
    that track count, not the main track, was the audio bloat.
    Extras keep one track, re-encoded small.
    """
    audio = info.get("audio") or []
    if not audio:
        return []
    main = pick_main(audio)
    if prof.get("audio_codec") or not prof.get("keep_all_audio", True):
        return [{"src": main, "role": "extra" if prof.get("audio_codec") else "main"}]
    if prof.get("audio_policy") != "feature":
        return [{"src": a, "role": "legacy"} for a in audio]
    plan = [{"src": main, "role": "main"}]
    if main.get("codec") not in prof.get("compat_codecs",
                                         ["ac3", "eac3", "aac"]):
        plan.append({"src": main, "role": "compat"})
    keep_foreign = prof.get("keep_foreign_audio", False)
    for a in audio:
        if a is main:
            continue
        if _lang(a) not in ENGLISH | UNKNOWN_LANG and not keep_foreign:
            continue  # foreign dub / foreign commentary
        if _is_commentary(a):
            plan.append({"src": a, "role": "commentary"})
        elif _is_descriptive(a):
            plan.append({"src": a, "role": "descriptive"})
        elif _is_score(a):
            plan.append({"src": a, "role": "score"})
        # anything else is a duplicate mix of the main track: drop
    return plan


def audio_opts(prof, entry, j):
    a, role = entry["src"], entry["role"]
    ch = a.get("channels") or 2
    if role == "extra":  # forced re-encode, used for extras
        o = [f"-c:a:{j}", prof["audio_codec"], f"-b:a:{j}", prof["audio_bitrate"]]
        if prof.get("audio_channels"):
            o += [f"-ac:a:{j}", str(prof["audio_channels"])]
        return o
    if role in ("main", "score"):
        return [f"-c:a:{j}", "copy"]
    if role in ("commentary", "descriptive"):
        return [f"-c:a:{j}", "aac", f"-b:a:{j}",
                prof.get("commentary_bitrate", "128k"), f"-ac:a:{j}", "2"]
    if role == "compat":
        rate = (prof.get("audio_surround_bitrate", "640k") if ch >= 3
                else prof.get("audio_stereo_bitrate", "192k"))
        o = [f"-c:a:{j}", "eac3", f"-b:a:{j}", rate]
        if ch > 6:  # E-AC3 tops out at 5.1; main track keeps 7.1/Atmos
            o += [f"-ac:a:{j}", "6"]
        return o
    # legacy: copy friendly codecs, convert the rest to E-AC3
    if a.get("codec") in prof.get("audio_copy_codecs", []):
        return [f"-c:a:{j}", "copy"]
    rate = (prof.get("audio_surround_bitrate", "640k") if ch >= 3
            else prof.get("audio_stereo_bitrate", "192k"))
    o = [f"-c:a:{j}", "eac3", f"-b:a:{j}", rate]
    if ch > 6:
        o += [f"-ac:a:{j}", "6"]
    return o


def audio_meta_opts(entry, j):
    a, role = entry["src"], entry["role"]
    lang = _lang(a)
    if lang not in ENGLISH and len(lang) != 3:
        lang = "eng" if lang in UNKNOWN_LANG else lang
    title = a.get("title") or ""
    if role == "extra":
        # Downmixed to stereo AAC; the source title ("Surround 5.1")
        # would misdescribe the only track extras keep.
        title = "Stereo"
    elif role == "compat":
        title = "Compatibility (E-AC3)"
    elif role == "commentary" and not title:
        title = "Commentary"
    elif role == "descriptive" and not title:
        title = "Descriptive audio"
    o = [f"-metadata:s:a:{j}", f"language={lang}"]
    if title:
        o += [f"-metadata:s:a:{j}", f"title={title}"]
    o += [f"-disposition:a:{j}", "default" if j == 0 else "0"]
    return o


def build_cmd(cfg, info, prof, src, part, sw_decode=False):
    enc = cfg["encoder"]
    backend = enc["backend"]
    interlaced = info.get("field_order") in INTERLACED
    # Hardware decode keeps frames on the GPU: measured 2026-12-20 on the
    # 2400G, peak 75.9C vs 86C for software decode (load ~3 vs ~8).
    # Interlaced sources stay on the CPU path so bwdif can run.
    hw_decode = (backend == "vaapi" and enc.get("hw_decode", True)
                 and not interlaced and not sw_decode)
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
    plan = audio_plan(prof, info)
    for entry in plan:
        cmd += ["-map", f"0:a:{entry['src']['idx']}"]
    for j, entry in enumerate(plan):
        cmd += audio_opts(prof, entry, j)
        cmd += audio_meta_opts(entry, j)
    if prof.get("keep_subtitles", True) and info["n_sub"]:
        cmd += ["-map", "0:s?", "-c:s", "copy"]
    cmd += ["-f", "matroska", part]
    return cmd


def uses_hw_decode(cfg, info):
    enc = cfg["encoder"]
    return (enc["backend"] == "vaapi" and enc.get("hw_decode", True)
            and info.get("field_order") not in INTERLACED)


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
    plan = audio_plan(prof, info)
    if plan:
        if len(out["audio"]) != len(plan):
            return False, (f"output has {len(out['audio'])} audio track(s), "
                           f"expected {len(plan)}")
        # The test that catches silent audio: compare loudness against the source.
        span = min(15.0, d0 * 0.2)
        for frac in (0.3, 0.65):
            start = d0 * frac
            src_max = probe.max_volume(src, start, span, plan[0]["src"]["idx"])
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
        user = os.path.exists(pause_file) and not ctl.ignore_pause
        sched = cfg["schedule"]
        outside = (sched["enforce"] and not ctl.ignore_window
                   and not window_override_until(cfg)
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
    started = time.time()
    db.update(conn, jid, status="running", started_at=started, progress=0,
              speed=None, fps=None, peak_temp=None, error=None, out_path=out,
              attempts=(job["attempts"] or 0) + 1)
    ctl.job_id, ctl.paused_seconds = jid, 0.0
    ctl.activity, ctl.detail = "encoding", ""
    # Hardware decode is far cooler, but some sources break it
    # (VAAPI surface allocation, odd profiles). One software-decode
    # retry keeps a single bad file from failing the job; it runs
    # hotter, so it is the fallback, never the default.
    modes = [False, True] if uses_hw_decode(cfg, info) else [False]
    rc = 1
    for attempt, sw_decode in enumerate(modes):
        if attempt:
            print("  hw decode failed, retrying with software decode",
                  flush=True)
            ctl.activity, ctl.detail = "encoding", "software-decode retry"
            if os.path.exists(part):
                os.remove(part)
        cmd = build_cmd(cfg, info, prof, src, part, sw_decode=sw_decode)
        with open(logfile, "w" if attempt == 0 else "a") as log:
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
        if rc != 0 and os.path.exists(part):
            # VAAPI scale_vaapi downscale can report "Cannot allocate
            # memory" at end-of-stream flush after encoding every
            # frame (job 6622: complete 419.9s output, rc!=0).
            # Verification is the authority: duration, codec, track
            # count and loudness must all pass before a failed exit
            # is forgiven - and before a hot software retry runs.
            ok, _msg = verify(cfg, info, prof, src, part)
            if ok:
                print("  ffmpeg exited nonzero but output verified; "
                      "accepting", flush=True)
                rc = 0
        if rc == 0:
            break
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


def run(cfg, max_jobs=0, ignore_window=False, only_job_id=0):
    # only_job_id: encode exactly that job now, ignoring PAUSE and the
    # nightly window, then exit. This is the one-file test path: the
    # entrypoint worker stays paused on the full queue while a second
    # process tests a single file. It must not reset 'running' jobs -
    # that reset belongs to the main worker's startup only.
    conn = db.connect(cfg)
    if not only_job_id:
        conn.execute("UPDATE jobs SET status='queued' WHERE status='running'")
    ctl = Control(cfg, ignore_window, ignore_pause=bool(only_job_id))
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
        if os.path.exists(pause_file) and not only_job_id:
            ctl.activity, ctl.detail = "paused", PAUSE_TEXT["user"]
            time.sleep(5)
            continue
        if ctl.hot:
            ctl.activity, ctl.detail = "paused", PAUSE_TEXT["thermal"]
            time.sleep(10)
            continue
        if (sched["enforce"] and not ignore_window and not only_job_id
                and not window_override_until(cfg)
                and not in_window(cfg)):
            ctl.activity = "waiting"
            ctl.detail = f"waiting for {int(sched['window_start']):02d}:00"
            time.sleep(5)
            continue
        if only_job_id:
            job = conn.execute("SELECT * FROM jobs WHERE id=?",
                               (only_job_id,)).fetchone()
            if job is None:
                print(f"No job with id {only_job_id}.", flush=True)
                break
            if job["status"] not in ("queued", "failed", "no_gain", "running"):
                print(f"Job {only_job_id} is {job['status']}, not testable.",
                      flush=True)
                break
            conn.execute("UPDATE jobs SET status='queued' WHERE id=?",
                         (only_job_id,))
            job = conn.execute("SELECT * FROM jobs WHERE id=?",
                               (only_job_id,)).fetchone()
        else:
            job = conn.execute("SELECT * FROM jobs WHERE status='queued' "
                               "ORDER BY priority, path LIMIT 1").fetchone()
        if job is None:
            if max_jobs:
                break
            ctl.activity, ctl.detail = "idle", "the queue is empty"
            time.sleep(30)
            continue
        claimed = conn.execute(
            "UPDATE jobs SET status='running' WHERE id=? AND status='queued'",
            (job["id"],)).rowcount
        if not claimed:  # another worker took it first
            if only_job_id:
                break
            continue
        process(cfg, conn, ctl, job)
        handled += 1
        if only_job_id:
            break
    ctl.quit = True
    db.set_meta(conn, state="stopped", detail="", heartbeat=time.time())
    return 0
