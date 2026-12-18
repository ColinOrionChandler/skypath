#!/usr/bin/env bash
# Run SkyView on this host and publish it through a Cloudflare quick tunnel.
#
# No root, no account, no firewall change: cloudflared makes an outbound
# connection and Cloudflare hands back a public https://<random>.trycloudflare.com
# address. That address changes every time the tunnel restarts; the current one
# is always in $STATE/public_url.
#
#   deploy/run_public.sh start    # start the supervisor (idempotent)
#   deploy/run_public.sh status   # is it up, and at what URL
#   deploy/run_public.sh stop     # stop the supervisor, server and tunnel
#
# The supervisor checks every 30 s and restarts whichever half has died. It
# does not survive a restart of the host container itself (there is no cron or
# systemd here): after one, run `start` again.
set -uo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${SKYVIEW_PORT:-8070}"
STATE="${SKYVIEW_STATE:-$HOME/.skyview}"
PYTHON="${SKYVIEW_PYTHON:-$APP_DIR/.venv/bin/python}"
CLOUDFLARED="${CLOUDFLARED:-$HOME/bin/cloudflared}"
mkdir -p "$STATE"

say() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*" >> "$STATE/supervisor.log"; }
alive() { [[ -f "$1" ]] && kill -0 "$(cat "$1")" 2>/dev/null; }

start_server() {
  say "starting uvicorn on 127.0.0.1:$PORT"
  (cd "$APP_DIR" && exec "$PYTHON" -m uvicorn skypath.web.app:app \
      --host 127.0.0.1 --port "$PORT" --workers 2 \
      --proxy-headers --forwarded-allow-ips='127.0.0.1') >> "$STATE/server.log" 2>&1 &
  echo $! > "$STATE/server.pid"
}

start_tunnel() {
  say "starting cloudflared quick tunnel"
  : > "$STATE/tunnel.log"
  "$CLOUDFLARED" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" \
      >> "$STATE/tunnel.log" 2>&1 &
  echo $! > "$STATE/tunnel.pid"
  for _ in $(seq 30); do
    url=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$STATE/tunnel.log" | head -1)
    if [[ -n "$url" ]]; then
      echo "$url" > "$STATE/public_url"
      say "public URL: $url"
      return
    fi
    sleep 1
  done
  say "tunnel started but no URL after 30 s; see $STATE/tunnel.log"
}

supervise() {
  exec 9>"$STATE/supervisor.lock"
  flock -n 9 || { echo "already running"; exit 0; }
  echo $$ > "$STATE/supervisor.pid"
  trap 'kill $(cat "$STATE/server.pid" "$STATE/tunnel.pid" 2>/dev/null) 2>/dev/null; rm -f "$STATE/public_url"; say "stopped"; exit 0' TERM INT
  say "supervisor up (pid $$)"
  while true; do
    if ! curl -fsS --max-time 10 -o /dev/null "http://127.0.0.1:$PORT/healthz"; then
      alive "$STATE/server.pid" && kill "$(cat "$STATE/server.pid")" 2>/dev/null
      start_server
      for _ in $(seq 30); do
        curl -fsS --max-time 2 -o /dev/null "http://127.0.0.1:$PORT/healthz" && break
        sleep 1
      done
    fi
    alive "$STATE/tunnel.pid" || start_tunnel
    sleep 30 & wait $!
  done
}

case "${1:-status}" in
  start)
    if alive "$STATE/supervisor.pid"; then echo "already running: $(cat "$STATE/public_url" 2>/dev/null)"; exit 0; fi
    nohup setsid "$0" _supervise > /dev/null 2>&1 &
    for _ in $(seq 45); do [[ -s "$STATE/public_url" ]] && break; sleep 1; done
    "$0" status
    ;;
  _supervise) supervise ;;
  stop)
    alive "$STATE/supervisor.pid" && kill "$(cat "$STATE/supervisor.pid")"
    echo "stopped"
    ;;
  status)
    if alive "$STATE/supervisor.pid"; then echo "supervisor: running"; else echo "supervisor: stopped"; fi
    if curl -fsS --max-time 5 -o /dev/null "http://127.0.0.1:$PORT/healthz"; then echo "server: up on 127.0.0.1:$PORT"; else echo "server: down"; fi
    url=$(cat "$STATE/public_url" 2>/dev/null)
    if [[ -n "$url" ]] && curl -fsS --max-time 15 -o /dev/null "$url/healthz"; then
      echo "public: $url"
    else
      echo "public: not reachable${url:+ ($url)}"
    fi
    ;;
  *) echo "usage: $0 start|status|stop"; exit 2 ;;
esac
