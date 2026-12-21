#!/usr/bin/env bash
# Diagnose ripper-service crash loop after Phase 2 swap. Read-only,
# no env dump (secrets stay out of output files).
set -u
echo "== containers =="
docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}' | grep -E 'makemkv|whipper|review|ripper' || true
echo "== ripper-service state =="
docker inspect -f 'status={{.State.Status}} exit={{.State.ExitCode}} restarts={{.RestartCount}} started={{.State.StartedAt}} finished={{.State.FinishedAt}} error={{.State.Error}}' ripper-service 2>/dev/null || echo "inspect failed"
echo "== ripper-service logs (tail 200) =="
docker logs --tail 200 ripper-service 2>&1 || echo "logs failed"
echo "== app mounts/devices/groups =="
docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}} ({{.Mode}}){{println}}{{end}}devices={{.HostConfig.Devices}} group_add={{.HostConfig.GroupAdd}}' ripper-service 2>/dev/null || echo "inspect failed"
echo "APP_LOGS_DONE"
