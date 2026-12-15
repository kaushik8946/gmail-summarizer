#!/usr/bin/env bash
# Manage this project's crontab entry. Run ./cron-ctl.sh help for usage.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TAG="# gmail-summarizer:$DIR"      # marks our line; other crontab lines are never touched
PAUSED="#PAUSED# "
DEFAULT_TIME="0800"            # HHMM, 24-hour, VM local time

command -v crontab >/dev/null || { echo "error: crontab not found (install cron)" >&2; exit 1; }

current() { crontab -l 2>/dev/null || true; }
ours()    { current | grep -F -- "$TAG" || true; }
others()  { current | grep -vF -- "$TAG" || true; }
# Install a new crontab from stdin. Stdin is read fully first, so we never read and rewrite concurrently.
write()   { local new; new="$(cat)"; printf '%s\n' "$new" | crontab - ; }

usage() {
  cat <<EOF
Usage: ./cron-ctl.sh <command>

  install [HHMM] [summary args]         Run daily at HHMM (24-hour, VM local time; default $DEFAULT_TIME).
                                        Replaces an existing entry for this folder.
                                        e.g. install 0830        install 1745 --hours 24
  install "M H D M W" [summary args]    Full 5-field cron schedule instead of a time.
                                        e.g. install "0 8,20 * * *" --hours 12
  status                                Show whether scheduled / paused, and if a run is active
  pause                                 Keep the entry but disable it (comment it out)
  resume                                Re-enable a paused entry
  remove                                Delete the entry (cancel the schedule)
  stop                                  Stop a run that is in progress right now
  cancel                                remove + stop (cancel everything)
  help                                  This text
EOF
}

running_pids() { pgrep -f -- "$DIR/.venv/bin/python -m src.main" || true; }

cmd_install() {
  local sched hhmm="$DEFAULT_TIME"
  if [ $# -gt 0 ] && [[ "$1" == *" "* ]]; then
    sched="$1"; shift
    [ "$(echo "$sched" | wc -w)" -eq 5 ] || { echo "error: schedule must have 5 fields, got: $sched" >&2; exit 1; }
  else
    if [ $# -gt 0 ] && [[ "$1" != -* ]]; then hhmm="$1"; shift; fi
    [[ "$hhmm" =~ ^[0-9]{4}$ ]] || { echo "error: time must be HHMM in 24-hour format, e.g. 0830 or 1745 (got: $hhmm)" >&2; exit 1; }
    local h=$((10#${hhmm:0:2})) m=$((10#${hhmm:2:2}))
    { [ "$h" -le 23 ] && [ "$m" -le 59 ]; } || { echo "error: invalid time $hhmm (HH 00-23, MM 00-59)" >&2; exit 1; }
    sched="$m $h * * *"
    echo "Daily at $(printf '%02d:%02d' "$h" "$m") (VM local time)"
  fi
  chmod +x "$DIR/cron-run.sh" "$DIR/summary" 2>/dev/null || true
  local line="$sched $DIR/cron-run.sh${*:+ $*} $TAG"
  { others; echo "$line"; } | write || exit 1
  echo "Scheduled: $line"
  echo "Keep LOOKBACK_HOURS (or --hours) at least as long as the interval; duplicates are skipped. Check time zone: timedatectl"
}

cmd_status() {
  local l; l="$(ours)"
  if [ -z "$l" ]; then echo "Schedule: not installed"
  elif [[ "$l" == "$PAUSED"* ]]; then echo "Schedule: PAUSED"; echo "  ${l#"$PAUSED"}"
  else echo "Schedule: active"; echo "  $l"; fi
  local p; p="$(running_pids)"
  if [ -n "$p" ]; then echo "Run in progress: pid $(echo $p)"; else echo "Run in progress: no"; fi
  [ -f "$DIR/logs/cron.log" ] && { echo "Last log lines:"; tail -n 3 "$DIR/logs/cron.log" | sed 's/^/  /'; }
  return 0
}

cmd_pause() {
  local l; l="$(ours)"
  [ -n "$l" ] || { echo "Nothing to pause: no entry installed."; exit 1; }
  [[ "$l" == "$PAUSED"* ]] && { echo "Already paused."; return 0; }
  { others; echo "$PAUSED$l"; } | write || exit 1
  echo "Paused. Resume with ./cron-ctl.sh resume"
}

cmd_resume() {
  local l; l="$(ours)"
  [ -n "$l" ] || { echo "Nothing to resume: no entry installed. Use install."; exit 1; }
  [[ "$l" == "$PAUSED"* ]] || { echo "Already active."; return 0; }
  { others; echo "${l#"$PAUSED"}"; } | write || exit 1
  echo "Resumed."
}

cmd_remove() {
  if [ -z "$(ours)" ]; then echo "No entry installed."; return 0; fi
  local rest; rest="$(others)"
  if [ -z "$rest" ]; then crontab -r; else printf '%s\n' "$rest" | write || exit 1; fi
  echo "Schedule removed. Nothing will run automatically."
}

cmd_stop() {
  local p; p="$(running_pids)"
  if [ -z "$p" ]; then echo "No run in progress."; return 0; fi
  # shellcheck disable=SC2086
  kill $p 2>/dev/null
  sleep 2
  p="$(running_pids)"
  # shellcheck disable=SC2086
  [ -n "$p" ] && kill -9 $p 2>/dev/null
  echo "Stopped the running summarizer. (A digest is only sent at the very end, so nothing partial is sent.)"
}

case "${1:-help}" in
  install) shift; cmd_install "$@" ;;
  status)  cmd_status ;;
  pause)   cmd_pause ;;
  resume)  cmd_resume ;;
  remove)  cmd_remove ;;
  stop)    cmd_stop ;;
  cancel)  cmd_remove; cmd_stop ;;
  help|-h|--help) usage ;;
  *) echo "error: unknown command '$1'" >&2; usage >&2; exit 1 ;;
esac
