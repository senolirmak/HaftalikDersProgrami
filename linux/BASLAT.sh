#!/usr/bin/env bash
# fetokul'u başlatır; bu terminal açık kaldıkça uygulama çalışır (Ctrl+C ile kapanır).
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." || exit 1
[ -x .venv/bin/python ] || { echo "Önce linux/KURULUM.sh çalıştırılmalı (bkz. linux/KURULUM.md)."; read -r; exit 1; }
echo "fetokul: http://127.0.0.1:8000/"
( sleep 3; xdg-open http://127.0.0.1:8000/ >/dev/null 2>&1 ) &
exec .venv/bin/python manage.py runserver 127.0.0.1:8000
