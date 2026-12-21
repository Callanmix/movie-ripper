"""Configuration: built-in defaults, overridden by config.toml."""
import copy
import os
import tomllib

DEFAULTS = {
    "paths": {
        # Folders to scan. Add your TV folder here too if you want episodes encoded.
        "sources": ["/mnt/jellyfin/Media/Movies"],
        # Output and archive trees mirror the layout under media_root.
        "media_root": "/mnt/jellyfin/Media",
        "output_root": "/mnt/jellyfin/Media-hevc",
        "originals_root": "/mnt/jellyfin/Media-originals",
        "data_dir": "/data",
    },
    "encoder": {
        "backend": "vaapi",  # vaapi | libx265 | libx264
        "vaapi_device": "/dev/dri/renderD128",
        "x265_preset": "fast",
        "deinterlace": True,
        # VAAPI hardware decode for progressive sources: far less CPU
        # heat on the APU (see docs/TRANSCODE-PROFILES.md).
        "hw_decode": True,
    },
    "profiles": {
        # Per-class profiles selected as "{kind}_{cls}"; plain
        # feature/extra remain as fallbacks. QP values from the
        # 2026-12-20 sample encodes (VAAPI qp is not CRF).
        "feature_bluray": {
            "qp": 20,
            "max_height": 0,
            "keep_all_audio": True,
            "keep_subtitles": True,
            # Main track copied untouched; an E-AC3 compat track is
            # added when the main codec is not client-friendly
            # (TrueHD/DTS/FLAC/PCM...). Commentary shrinks to AAC;
            # duplicate same-language and foreign tracks drop.
            "audio_policy": "feature",
            "compat_codecs": ["ac3", "eac3", "aac"],
            "commentary_bitrate": "128k",
            "keep_foreign_audio": False,
            "audio_copy_codecs": ["ac3", "eac3", "aac"],
            "audio_stereo_bitrate": "192k",
            "audio_surround_bitrate": "640k",
        },
        "feature_dvd": {
            "qp": 18,
            "max_height": 0,
            "keep_all_audio": True,
            "keep_subtitles": True,
            # Main track copied untouched; an E-AC3 compat track is
            # added when the main codec is not client-friendly
            # (TrueHD/DTS/FLAC/PCM...). Commentary shrinks to AAC;
            # duplicate same-language and foreign tracks drop.
            "audio_policy": "feature",
            "compat_codecs": ["ac3", "eac3", "aac"],
            "commentary_bitrate": "128k",
            "keep_foreign_audio": False,
            "audio_copy_codecs": ["ac3", "eac3", "aac"],
            "audio_stereo_bitrate": "192k",
            "audio_surround_bitrate": "640k",
        },
        "extra_bluray": {
            "qp": 25,
            "max_height": 720,
            "keep_all_audio": False,
            "keep_subtitles": False,
            "audio_codec": "aac",
            "audio_bitrate": "96k",
            "audio_channels": 2,
        },
        "extra_dvd": {
            "qp": 27,
            "max_height": 480,
            "keep_all_audio": False,
            "keep_subtitles": False,
            "audio_codec": "aac",
            "audio_bitrate": "96k",
            "audio_channels": 2,
        },
        "feature": {
            "qp": 20,
            "max_height": 0,  # 0 = never scale
            "keep_all_audio": True,
            "keep_subtitles": True,
            # Main track copied untouched; an E-AC3 compat track is
            # added when the main codec is not client-friendly
            # (TrueHD/DTS/FLAC/PCM...). Commentary shrinks to AAC;
            # duplicate same-language and foreign tracks drop.
            "audio_policy": "feature",
            "compat_codecs": ["ac3", "eac3", "aac"],
            "commentary_bitrate": "128k",
            "keep_foreign_audio": False,
            "audio_copy_codecs": ["ac3", "eac3", "aac"],
            "audio_stereo_bitrate": "192k",
            "audio_surround_bitrate": "640k",
        },
        "extra": {
            "qp": 32,
            "max_height": 480,
            "keep_all_audio": False,
            "keep_subtitles": False,
            "audio_codec": "aac",
            "audio_bitrate": "96k",
            "audio_channels": 2,
        },
    },
    "classification": {
        # A non-extra-named file shorter than this is a fragment/extra
        # even when it is alone in its folder.
        "extra_below_seconds": 600,
        # Shorter than this AND much shorter than the longest sibling
        # in the same folder = extra (making-of, deleted scene...).
        # A lone short film keeps the feature profile.
        "short_below_seconds": 1200,
        "sibling_ratio": 0.5,
    },
    "extras": {
        "folder_names": [
            "extras", "extra", "trailers", "trailer", "featurettes",
            "behind the scenes", "deleted scenes", "interviews", "scenes",
            "shorts", "other", "bonus", "bonus features", "special features",
        ],
        "suffixes": [
            "-trailer", "-featurette", "-behindthescenes", "-deleted",
            "-interview", "-scene", "-short", "-other",
        ],
    },
    "schedule": {
        "enforce": True,
        "window_start": 22,  # hour of day, local time of the machine/container
        "window_end": 6,
        "finish_current_outside_window": True,
    },
    "thermal": {
        "temp_file": "",  # optional: a file holding millidegrees C; blank = autodetect
        # 2400G TjMax ~95C; hw-decode encodes peak ~76C, so this is
        # a backstop, not the primary control (was 80/72, which
        # froze encodes under normal load).
        "pause_above_c": 88,
        "resume_below_c": 80,
        "sample_seconds": 5,
    },
    "skip": {
        # Files already efficient are not re-encoded.
        "codecs": ["hevc", "av1"],
        "below_kbps_hd": 5000,
        "below_kbps_sd": 2000,
    },
    "output": {
        # If the result is not at least this much smaller, keep the original.
        "max_ratio": 0.9,
    },
    "eta": {
        # Used for estimates until real jobs have been measured (x realtime).
        "default_speed": {"bluray": 3.0, "dvd": 25.0},
        "default_ratio": {"bluray": 0.22, "dvd": 0.35, "extra": 0.12},
    },
    "dashboard": {"host": "0.0.0.0", "port": 8088},
    "video_extensions": [".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts"],
}


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path=None):
    path = path or os.environ.get("STATION_CONFIG") or "config.toml"
    cfg = copy.deepcopy(DEFAULTS)
    if os.path.exists(path):
        with open(path, "rb") as fh:
            _merge(cfg, tomllib.load(fh))
    return cfg
