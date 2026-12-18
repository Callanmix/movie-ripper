#!/usr/bin/env python3
import json
import sys
from pathlib import Path


DEFAULT_CONFIG = {
    'TRAILER_MAX_DURATION_SECONDS': 600,
    'MAIN_FEATURE_MIN_DURATION_SECONDS': 2400,
    'SERIES_DURATION_TOLERANCE_PCT': 15,
    'SERIES_SIZE_TOLERANCE_PCT': 12,
    'SERIES_MIN_EPISODE_COUNT': 2,
    'WATCH_ALL_SUM_TOLERANCE_PCT': 5,
}


def load_config(config_path: Path | None):
    cfg = dict(DEFAULT_CONFIG)
    if not config_path or not config_path.exists():
        return cfg

    for raw in config_path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if key in cfg:
            try:
                cfg[key] = int(value)
            except ValueError:
                pass
    return cfg


def parse_hms(value: str):
    value = str(value or "0:00:00").strip()
    parts = value.split(':')
    if len(parts) == 3:
        h, m, s = parts
    elif len(parts) == 2:
        h, m = parts
        s = '0'
    else:
        return 0
    try:
        return int(h) * 3600 + int(m) * 60 + int(s)
    except ValueError:
        return 0


def parse_size(value):
    if isinstance(value, (int, float)):
        return int(value)
    if not value:
        return 0
    text = str(value).strip()
    text = text.replace(',', '')
    digits = ''.join(ch for ch in text if ch.isdigit())
    if not digits:
        return 0
    return int(digits)


def size_score(title):
    raw = title.get('size_bytes')
    if isinstance(raw, int) and raw > 0:
        return raw
    return parse_size(title.get('size'))


def split_langs(value):
    if not value:
        return []
    return [x.strip() for x in str(value).split('|') if x.strip()]


def split_channels(value):
    if not value:
        return []
    return [x.strip() for x in str(value).split('|') if x.strip()]


def has_stereoish_audio(channels):
    joined = '|'.join(channels).lower()
    return 'stereo' in joined or 'mono' in joined or '2.0' in joined or '2ch' in joined


def main_candidate(titles, min_duration_seconds=0):
    def score(t):
        dur = parse_hms(t.get('duration'))
        chapters = int(t.get('chapters') or 0)
        size = size_score(t)
        idx = int(t.get('index') or 0)
        return (dur, chapters, size, -idx)

    eligible = [
        t for t in titles
        if parse_hms(t.get('duration')) >= int(min_duration_seconds or 0)
    ]
    pool = eligible if eligible else titles
    return max(pool, key=score)


def classify(manifest_path: Path, config: dict, write_manifest: bool = False):
    with manifest_path.open() as fh:
        manifest = json.load(fh)
    titles = manifest.get('titles', [])
    if not titles:
        return None

    trailer_max_duration = int(config.get('TRAILER_MAX_DURATION_SECONDS', 600))
    main_feature_min_duration = int(config.get('MAIN_FEATURE_MIN_DURATION_SECONDS', 2400))
    series_tol = float(config.get('SERIES_DURATION_TOLERANCE_PCT', 15)) / 100.0
    series_size_tol = float(config.get('SERIES_SIZE_TOLERANCE_PCT', 12)) / 100.0
    series_min = int(config.get('SERIES_MIN_EPISODE_COUNT', 2))
    watch_all_tol = float(config.get('WATCH_ALL_SUM_TOLERANCE_PCT', 5)) / 100.0

    best = main_candidate(titles, min_duration_seconds=main_feature_min_duration)
    main_idx = int(best.get('index') or 0)
    title_count = len(titles)
    trailer_candidates = []
    review_candidates = []
    reasons = {}

    for title in titles:
        idx = int(title.get('index') or 0)
        dur = parse_hms(title.get('duration'))
        channels = split_channels(title.get('audio_channels'))
        langs = split_langs(title.get('audio_languages'))
        audio_tracks = int(title.get('audio_tracks') or 0)

        if idx == main_idx:
            continue

        trailer_like = dur < trailer_max_duration and audio_tracks <= 2 and has_stereoish_audio(channels) and len(langs) <= 1
        if trailer_like:
            trailer_candidates.append(title)
            reasons[idx] = 'short duration + stereo/mono + single language'
            continue

        short_but_review = dur < trailer_max_duration and audio_tracks >= 2 and len(langs) > 1 and not has_stereoish_audio(channels)
        if short_but_review:
            review_candidates.append(title)
            reasons[idx] = 'short duration but multi-language and/or non-stereo audio'
            continue

    trailer_idx = {int(t.get('index') or 0) for t in trailer_candidates}
    review_idx = {int(t.get('index') or 0) for t in review_candidates}

    series_pool = [
        t for t in titles
        if int(t.get('index') or 0) not in trailer_idx
        and int(t.get('index') or 0) not in review_idx
        and parse_hms(t.get('duration')) >= trailer_max_duration
    ]

    if len(series_pool) >= 3:
        durs = [parse_hms(t.get('duration')) for t in series_pool]
        keep = [True] * len(series_pool)
        for i, dur_i in enumerate(durs):
            others = sum(d for j, d in enumerate(durs) if j != i)
            if others <= 0:
                continue
            if abs(dur_i - others) / others <= watch_all_tol:
                keep[i] = False
                break
        series_pool = [t for i, t in enumerate(series_pool) if keep[i]]

    best_cluster = []
    for seed in series_pool:
        seed_size = size_score(seed)
        if seed_size <= 0:
            continue
        cluster = []
        for title in series_pool:
            title_size = size_score(title)
            if title_size <= 0:
                continue
            if abs(title_size - seed_size) / max(seed_size, title_size, 1) <= series_size_tol:
                cluster.append(title)
        if len(cluster) > len(best_cluster):
            best_cluster = cluster

    episode_idx = {int(t.get('index') or 0) for t in best_cluster}
    series_candidates = best_cluster

    if len(series_candidates) >= series_min:
        similar = True
        base_dur = parse_hms(series_candidates[0].get('duration'))
        for title in series_candidates[1:]:
            dur = parse_hms(title.get('duration'))
            if abs(dur - base_dur) / max(base_dur, 1) > series_tol:
                similar = False
                break
        if similar:
            disc_class = 'series'
        else:
            disc_class = 'movie'
    else:
        disc_class = 'movie'

    if review_candidates:
        disc_class = 'review'

    per_title = []
    for title in titles:
        idx = int(title.get('index') or 0)
        suggested = 'extra'
        confidence = 'medium'
        reason = ''

        if disc_class == 'series' and idx in episode_idx:
            suggested = 'episode_candidate'
            confidence = 'high'
            reason = 'matched series episode size cluster'
        elif idx in trailer_idx:
            suggested = 'trailer'
            confidence = 'high'
            reason = reasons.get(idx, '')
        elif idx in review_idx:
            suggested = 'review'
            confidence = 'low'
            reason = reasons.get(idx, '')
        elif idx == main_idx:
            suggested = 'main_feature'
            confidence = 'high'
            reason = 'longest duration then highest chapter count, filesize, and lowest track index'

        per_title.append({
            'index': idx,
            'output_filename': title.get('output_filename', 'unknown'),
            'suggested': suggested,
            'confidence': confidence,
            'reason': reason,
        })

        if write_manifest:
            title['suggested'] = suggested
            title['confidence'] = confidence
            if reason:
                title['reason'] = reason
            title.setdefault('preview_clip', None)
            title.setdefault('contact_sheet', None)
            title.setdefault('final_name', None)

    result = {
        'disc_classification': disc_class,
        'title_count': title_count,
        'main_title_index': main_idx,
        'main_title': best.get('output_filename', 'unknown'),
        'titles': per_title,
    }

    if write_manifest:
        manifest['disc_classification'] = disc_class
        manifest['title_count'] = title_count
        manifest['main_title_index'] = main_idx
        manifest['titles'] = titles
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')

    return json.dumps(result, indent=2)


def main():
    if len(sys.argv) < 2:
        print('usage: classify-manifest.py <manifest.json> [--write-manifest] [--config path]', file=sys.stderr)
        return 2

    manifest_path = Path(sys.argv[1])
    config_path = None
    write_manifest = False

    for arg in sys.argv[2:]:
        if arg == '--write-manifest':
            write_manifest = True
        elif arg == '--config':
            config_path = Path(sys.argv[sys.argv.index(arg) + 1])
        elif arg.startswith('--config='):
            config_path = Path(arg.split('=', 1)[1])

    config = load_config(config_path)
    result = classify(manifest_path, config, write_manifest=write_manifest)
    if result is not None:
        print(result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
