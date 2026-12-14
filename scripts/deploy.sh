#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
tag=$(git rev-parse --short=12 HEAD)
git diff --quiet HEAD -- termin_watch scripts || { echo "Commit watcher changes before deploying" >&2; exit 1; }
remote=(ssh -T -o BatchMode=yes personal)
# uname must run on the remote host.
# shellcheck disable=SC2016
"${remote[@]}" 'sudo -n test -s /opt/termin-watch/telegram.env && test "$(uname -m)" = aarch64' || {
  echo "Missing Telegram configuration or arm64 host" >&2
  exit 1
}
git archive HEAD:termin_watch | "${remote[@]}" "sudo -n docker build --platform linux/arm64 -t termin-watch:$tag -"
"${remote[@]}" "sudo -n bash -s -- $tag" < scripts/release.sh
