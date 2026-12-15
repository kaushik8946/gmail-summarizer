#!/usr/bin/env bash
# One-time (idempotent) bootstrap for a fresh clone, e.g. on a remote VM: ./setup.sh
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$DIR"

command -v python3 >/dev/null || { echo "error: python3 not found (need 3.10+)" >&2; exit 1; }
python3 - <<'PY' || { echo "error: Python 3.10+ is required" >&2; exit 1; }
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY

if [ ! -x .venv/bin/python ]; then
  echo "Creating virtualenv..."
  python3 -m venv .venv || { echo "error: venv failed. On Debian/Ubuntu: sudo apt install python3-venv" >&2; exit 1; }
fi
echo "Installing dependencies..."
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

for pair in ".env:.env.example" "secrets.yaml:secrets.example.yaml"; do
  target="${pair%%:*}"; example="${pair##*:}"
  if [ ! -f "$target" ]; then
    cp "$example" "$target"
    echo "Created $target from $example (fill it in)"
  fi
  chmod 600 "$target"
done
mkdir -p logs state
chmod +x summary cron-run.sh cron-ctl.sh 2>/dev/null || true

cat <<EOF

Setup done. Next:
  1. Edit $DIR/.env          (Gmail address + App Password, extra accounts as *_2, *_3, LLM key; LOOKBACK_HOURS >= your cron interval)
  2. Optional: edit $DIR/secrets.yaml (protected attachments)
  3. $DIR/summary --check
  4. $DIR/summary --dry-run
  5. $DIR/cron-ctl.sh install 0800   (daily start time, HHMM 24-hour; see ./cron-ctl.sh help)
EOF
