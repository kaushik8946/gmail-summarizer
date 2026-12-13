#!/usr/bin/env bash
# Cron entry point. Example crontab line:
#   0 8 * * * /path/to/gmail-summarizer/cron-run.sh
# Extra arguments are passed to ./summary (e.g. --hours 12). Output goes to logs/cron.log.
set -uo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin
umask 077
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$DIR"
mkdir -p logs state
LOG="$DIR/logs/cron.log"

# Rotate at 1 MB, keeping one old file.
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 1048576 ]; then
  mv -f "$LOG" "$LOG.1"
fi

stamp() { date '+%Y-%m-%d %H:%M:%S'; }

# Skip if the previous run is still going (prevents duplicate digests).
exec 9>"$DIR/state/.lock"
if ! flock -n 9; then
  echo "$(stamp) previous run still active, skipping" >> "$LOG"
  exit 0
fi

echo "$(stamp) START $*" >> "$LOG"
"$DIR/summary" "$@" >> "$LOG" 2>&1
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "$(stamp) OK" >> "$LOG"
else
  echo "$(stamp) FAILED (exit $rc)" >> "$LOG"
fi
exit "$rc"
