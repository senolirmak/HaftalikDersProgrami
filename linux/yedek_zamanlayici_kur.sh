#!/usr/bin/env bash
# fetokul yedeğini her gece 02:30'da alan systemd KULLANICI zamanlayıcısını kurar (kök yetkisi gerekmez).
# Kullanım: linux/yedek_zamanlayici_kur.sh [kur|kaldir|durum]
set -euo pipefail
PROJE="$(cd "$(dirname "$0")/.." && pwd)"
HEDEF="$HOME/.config/systemd/user"
case "${1:-kur}" in
  kur)
    mkdir -p "$HEDEF"
    sed "s#@PROJE@#$PROJE#g" "$PROJE/linux/fetokul-yedek.service" > "$HEDEF/fetokul-yedek.service"
    cp "$PROJE/linux/fetokul-yedek.timer" "$HEDEF/fetokul-yedek.timer"
    systemctl --user daemon-reload
    systemctl --user enable --now fetokul-yedek.timer
    loginctl enable-linger "$USER" 2>/dev/null || true     # oturum kapalıyken de çalışsın
    systemctl --user list-timers fetokul-yedek.timer --no-pager ;;
  kaldir)
    systemctl --user disable --now fetokul-yedek.timer || true
    rm -f "$HEDEF/fetokul-yedek.service" "$HEDEF/fetokul-yedek.timer"
    systemctl --user daemon-reload ;;
  durum)
    systemctl --user list-timers fetokul-yedek.timer --no-pager
    systemctl --user status fetokul-yedek.service --no-pager || true ;;
  *) echo "kur | kaldir | durum"; exit 1 ;;
esac
