#!/usr/bin/env bash
# Runs on personal as root. The previous container stays available until healthy.
set -euo pipefail
cd /opt/termin-watch
install -d -m 700 -o 10001 -g 10001 data
test "$(stat -c '%a:%u' telegram.env)" = "600:10001"
name=termin-watch
previous=
if docker container inspect "$name" >/dev/null 2>&1; then
  previous="$name-previous"
  docker rename "$name" "$previous"
fi

# Invoked by the EXIT trap below.
# shellcheck disable=SC2329
rollback() {
  trap - EXIT
  docker rm -f "$name" >/dev/null 2>&1 || true
  if [[ -n "$previous" ]]; then
    docker rename "$previous" "$name"
    docker start "$name"
  fi
  echo "Release failed, previous deployment restored if present" >&2
  exit 1
}
trap rollback EXIT
if [[ -n "$previous" ]]; then docker stop -t 45 "$previous"; fi
docker run -d --init --name "$name" --restart unless-stopped --read-only \
  --mount "type=bind,src=$PWD/data,dst=/data" \
  --mount "type=bind,src=$PWD/telegram.env,dst=/run/termin.env,readonly" \
  --tmpfs /tmp:rw,noexec,nosuid,size=8m --memory 256m --cpus 0.5 \
  --log-opt max-size=3m --log-opt max-file=3 "termin-watch:$1"
for _ in {1..36}; do
  status=$(docker inspect --format '{{.State.Health.Status}}' "$name")
  if [[ "$status" == healthy ]]; then
    trap - EXIT
    if [[ -n "$previous" ]]; then docker rm "$previous"; fi
    docker ps --filter "name=^/${name}$" --format '{{.Image}} {{.Status}}'
    exit 0
  fi
  if [[ "$status" == unhealthy ]]; then break; fi
  sleep 5
done
exit 1
