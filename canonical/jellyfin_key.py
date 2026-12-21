"""Dedicated Jellyfin API key for the ripper.

The Phase 3 key collector picked the newest existing key, which was
Seerr's; revoking that would break both. This creates a key named
"ripper" (needs an admin-capable current key), verifies it, and
rewrites JELLYFIN_API_KEY in the server .env atomically with a
backup. Key values are never printed or returned.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from datetime import datetime
from pathlib import Path

APP_NAME = "ripper"


def update_env_value(env_path: Path, key: str, value: str) -> Path:
    """Atomically set KEY=value in env_path; returns backup path."""
    env_path = Path(env_path)
    lines = (env_path.read_text(errors="replace").splitlines()
             if env_path.exists() else [])
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = env_path.with_name(env_path.name + f".bak-key-{stamp}")
    if env_path.exists():
        shutil.copy2(env_path, backup)
    out, replaced = [], False
    for line in lines:
        if line.strip().startswith(key + "="):
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    tmp = env_path.with_name(env_path.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(env_path)
    return backup


def ensure_dedicated_key(client_factory, env: dict, env_path: Path) -> dict:
    """client_factory(api_key) -> JellyfinClient-like object.

    Returns a report with no secret values. Raises RuntimeError with
    plain-English next steps when the current key cannot manage keys.
    """
    current_key = env.get("JELLYFIN_API_KEY") or ""
    if not current_key:
        raise RuntimeError("JELLYFIN_API_KEY is not set; run the Phase 3 "
                           "key collector first")
    client = client_factory(current_key)
    try:
        keys = client.list_api_keys()
    except Exception as exc:
        raise RuntimeError(
            "current Jellyfin key cannot list API keys "
            f"({type(exc).__name__}); create a key named 'ripper' in "
            "Jellyfin Dashboard > API Keys, put it in .env as "
            "JELLYFIN_API_KEY, then re-run") from exc
    existing = [k for k in keys
                if (k.get("AppName") or "").lower() == APP_NAME]
    created = False
    if not existing:
        try:
            client.create_api_key(APP_NAME)
        except Exception as exc:
            raise RuntimeError(
                "current Jellyfin key cannot create API keys "
                f"({type(exc).__name__}); create a key named 'ripper' "
                "in Jellyfin Dashboard > API Keys instead") from exc
        created = True
        keys = client.list_api_keys()
        existing = [k for k in keys
                    if (k.get("AppName") or "").lower() == APP_NAME]
    if not existing:
        raise RuntimeError("Jellyfin did not return a 'ripper' key after "
                           "creating one; check Dashboard > API Keys")
    # Newest ripper key wins (DateCreated sorts lexicographically).
    chosen = sorted(existing, key=lambda k: k.get("DateCreated") or "")[-1]
    new_key = chosen.get("AccessToken") or ""
    if not new_key:
        raise RuntimeError("Jellyfin 'ripper' key has no AccessToken in "
                           "the API response; set it manually in .env")
    if new_key == current_key:
        return {"status": "already_dedicated", "created": created,
                "app": APP_NAME}
    # Verify the new key works before writing it anywhere.
    probe = client_factory(new_key)
    probe.movies_library()
    backup = update_env_value(Path(env_path), "JELLYFIN_API_KEY", new_key)
    return {"status": "updated", "created": created, "app": APP_NAME,
            "key_sha256_prefix": hashlib.sha256(
                new_key.encode()).hexdigest()[:8],
            "env_backup": str(backup)}
