# Phase 4 — Drive manager (built 2026-12-21)

- Discovery: sysfs + /dev/disk/by-id; identity is the stable
  by-id name (serial) when present. Compose binds /dev and grants
  sr/sg/USB cgroup rules so hotplugged drives appear without a
  container recreate.
- Registry: canonical DB `drives` table; present/missing tracked,
  unmapped present drives auto-map to the next free ripper-N
  (max 4), manual remap on the Drives page steals the worker.
- Slots exported to data/drive-registry.json; worker control
  merges them when RIP_WORKERS is empty (compose default now).
- Drives page: present/missing, device+sg, map select,
  Start/Stop/Eject. Registry refreshes each sync cycle and on
  /api/drives.
- CLI: `python -m canonical drives`,
  `python -m canonical identify-missing [--scan --wait N]`.
- Jellyfin stale-mount fix: scripts/jellyfin-restart.sh
  (restart + mount/API verification; playback still eyeball it).

Home-gated acceptance: plug in the third drive, watch it appear
mapped on /drives, start its worker, rip a disc; eject from UI.
