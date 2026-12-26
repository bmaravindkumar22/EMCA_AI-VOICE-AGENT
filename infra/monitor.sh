#!/bin/sh
# Checks both servers every 30 seconds and reports when one goes down or comes back.
notify() {
  echo "$1"
  [ -n "$ALERT_WEBHOOK_URL" ] || return 0
  curl -fsS -m 10 -H 'Content-Type: application/json' -d "{\"text\":\"$1\"}" "$ALERT_WEBHOOK_URL" >/dev/null ||
    echo "ERROR: alert could not be sent" >&2
}
down_voice=0
down_dispatch=0
check() {
  if curl -fsS -m 10 "$2" >/dev/null 2>&1; then
    eval "[ \$down_$1 -ge 2 ]" && notify "$1 server is back"
    eval "down_$1=0"
  else
    eval "down_$1=\$((down_$1 + 1))"
    # Two misses in a row, so a single slow answer is not reported.
    eval "[ \$down_$1 -eq 2 ]" && notify "$1 server is DOWN"
  fi
}
while true; do
  check voice http://voice-orchestrator:8080/health
  check dispatch http://dispatch-api:8081/health
  sleep 30
done
