#!/usr/bin/env bash
# Henter nye commits fra GitHub og bygger/starter containeren på nytt hvis noe er endret.
# Kjøres fra cron, f.eks. hvert 5. minutt. Se README.
set -euo pipefail
cd "$(dirname "$0")/.."

# Ikke kjør to ganger samtidig.
exec 9>/tmp/meme-arkiv-update.lock
flock -n 9 || exit 0

git fetch --quiet origin
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse '@{u}')
[ "$LOCAL" = "$REMOTE" ] && exit 0

# Ikke avbryt en opplasting eller import som pågår; prøv igjen neste runde.
PORT=$(grep -E '^PORT=' .env 2>/dev/null | cut -d= -f2 || true)
if curl -fsS "http://127.0.0.1:${PORT:-8080}/api/status" 2>/dev/null | grep -qE '"(uploading|importing)"'; then
  echo "$(date -Is) Import pågår, venter med oppdatering"
  exit 0
fi

echo "$(date -Is) Oppdaterer ${LOCAL:0:7} -> ${REMOTE:0:7}"
git merge --ff-only --quiet '@{u}'
docker compose up -d --build
docker image prune -f >/dev/null
echo "$(date -Is) Ferdig"
