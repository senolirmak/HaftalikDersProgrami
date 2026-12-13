#!/usr/bin/env bash
# PostgreSQL yedeği: ~/tmp/db_yedek/fetokul_<tarih>.sql.gz (kapsayıcı içinden pg_dump)
set -euo pipefail
HEDEF="${1:-$HOME/tmp/db_yedek}"
mkdir -p "$HEDEF"
DOSYA="$HEDEF/fetokul_$(date +%Y%m%d_%H%M%S).sql.gz"
podman exec fetokul-db pg_dump -U fetokul -d fetokul --no-owner | gzip > "$DOSYA"
echo "Yedek: $DOSYA ($(du -h "$DOSYA" | cut -f1))"
