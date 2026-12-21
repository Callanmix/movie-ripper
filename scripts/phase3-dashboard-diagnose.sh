#!/usr/bin/env bash
set +e
echo "== container logs =="
docker logs ripper-service --tail 60
echo "== canonical in image =="
docker exec ripper-service ls /app/canonical
echo "== registration in dashboard.py =="
docker exec ripper-service grep -n register_canonical /app/station/dashboard.py
echo "== import test =="
docker exec ripper-service python3 -c "import sys; sys.path.insert(0, '/app'); from canonical.web import register_canonical; print('IMPORT_OK')"
echo "== processes =="
docker exec ripper-service ps aux | head -20
echo "== routes =="
curl -s -o /dev/null -w 'root %{http_code}\n' http://127.0.0.1:8088/
curl -s -o /dev/null -w 'library %{http_code}\n' http://127.0.0.1:8088/library
