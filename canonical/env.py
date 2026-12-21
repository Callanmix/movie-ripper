"""Load KEY=VALUE pairs from the server .env without printing values."""

from __future__ import annotations

import os
from pathlib import Path


def load_env_file(path: str | Path | None = None) -> dict[str, str]:
    """Return env dict: process env wins, .env file fills gaps.

    Default file: $RIPPER_ENV_FILE, else ./.env, else
    ~/services/ripper/.env. Missing file is fine (empty fill).
    """
    candidates = []
    if path:
        candidates.append(Path(path))
    elif os.environ.get("RIPPER_ENV_FILE"):
        candidates.append(Path(os.environ["RIPPER_ENV_FILE"]))
    else:
        candidates += [Path(".env"), Path.home() / "services/ripper/.env"]
    values: dict[str, str] = {}
    for candidate in candidates:
        if candidate.is_file():
            for line in candidate.read_text(errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
            break
    merged = dict(values)
    merged.update({k: v for k, v in os.environ.items() if v})
    return merged


def require(env: dict[str, str], *keys: str) -> None:
    missing = [k for k in keys if not env.get(k)]
    if missing:
        raise SystemExit(
            "missing required env keys (names only): " + ", ".join(missing)
        )
