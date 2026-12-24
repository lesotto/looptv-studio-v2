#!/usr/bin/env bash
# ./run.sh          studio and web app on http://localhost:8000
# ./run.sh doctor   render one test still, clip and voice line per ready engine
# ./run.sh worker   take render jobs from the main studio (set STUDIO_URL and WORKER_TOKEN in .env)
set -euo pipefail; cd "$(dirname "$0")"; [ -f .env ] && { set -a; . ./.env; set +a; }
PY="$PWD/.venv/bin/python"; [ -x "$PY" ] || PY=python3
case "${1:-studio}" in
  doctor) cd server; "$PY" -m studio.doctor --clip ;;
  worker) "$PY" worker/mac_worker.py ;;
  *) cd server; STUDIO_WEB=1 "$PY" app.py ;;
esac
