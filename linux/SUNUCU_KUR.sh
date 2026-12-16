#!/usr/bin/env bash
# fetokul'u okul ağında SUNUCU olarak yayınlar: gunicorn (127.0.0.1:8000) + nginx (80. kapı).
# Önce linux/KURULUM.sh çalışmış olmalı. Proje dizininden çalıştırın:
#     bash linux/SUNUCU_KUR.sh [--adres "192.168.1.50 fetokul.okul.local"] [--wheels DIZIN]
#
#   --adres   Tarayıcıda yazılacak adres(ler), boşlukla. Yoksa makinenin IP adresleri ve adı kullanılır.
#   --wheels  gunicorn paketinin bulunduğu dizin (paket_hazirla.sh wheels/); yoksa internetten kurulur.
# Tekrar çalıştırmak güvenlidir. Geliştirme kipine dönmek: linux/SUNUCU_KUR.sh --geri-al
set -euo pipefail

KOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ADRES=""; WHEELS=""; GERI=0
while [ $# -gt 0 ]; do
  case "$1" in
    --adres) ADRES="$2"; shift 2 ;;
    --wheels) WHEELS="$(readlink -f "$2")"; shift 2 ;;
    --geri-al) GERI=1; shift ;;
    -h|--help) sed -n 2,9p "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1"; exit 1 ;;
  esac
done
adim() { echo; echo "[$1] $2"; }
env_yaz() { # env_yaz ANAHTAR DEĞER  (.env'de varsa değiştirir)
  local a="$1" d="$2" f="$KOK/.env"; touch "$f"; chmod 600 "$f"
  grep -v "^$a=" "$f" > "$f.yeni" || true; echo "$a=$d" >> "$f.yeni"; mv "$f.yeni" "$f"; chmod 600 "$f"
}
env_sil() { local f="$KOK/.env"; grep -v "^$1=" "$f" > "$f.yeni" || true; mv "$f.yeni" "$f"; chmod 600 "$f"; }

[ "$(id -u)" != 0 ] || { echo "HATA: root olarak çalıştırmayın (sudo gerekince sorulur)."; exit 1; }
VPY="$KOK/.venv/bin/python"
[ -x "$VPY" ] || { echo "HATA: önce linux/KURULUM.sh çalıştırılmalı."; exit 1; }
BIRIM="$HOME/.config/systemd/user/fetokul-web.service"

if [ "$GERI" = 1 ]; then
  echo "Geliştirme kipine dönülüyor (runserver 127.0.0.1:8000, nginx sitesi kaldırılır)."
  for a in DEBUG ALLOWED_HOSTS CSRF_TRUSTED_ORIGINS STATIC_ROOT; do env_sil "$a"; done
  sed "s#@PROJE@#$KOK#g" "$KOK/linux/fetokul-web.service" > "$BIRIM"
  systemctl --user daemon-reload; systemctl --user restart fetokul-web.service
  sudo rm -f /etc/nginx/sites-enabled/fetokul && sudo systemctl reload nginx 2>/dev/null || true
  echo "Tamam."; exit 0
fi

adim 1/5 "nginx"
dpkg -s nginx >/dev/null 2>&1 || { sudo apt-get update -qq && sudo apt-get install -y nginx; }

adim 2/5 "gunicorn"
if [ -n "$WHEELS" ] && "$VPY" -m pip install -q --no-index --find-links "$WHEELS" -r "$KOK/requirements.txt"; then
  echo "wheels dizininden kuruldu."
else
  "$VPY" -m pip install -q -r "$KOK/requirements.txt"
fi
"$KOK/.venv/bin/gunicorn" --version

adim 3/5 ".env (sunucu kipi) ve statik dosyalar"
[ -n "$ADRES" ] || ADRES="$(hostname -I) $(hostname) $(hostname).local"
HOSTS=""; ORIGINS=""
for a in $ADRES; do
  case "$a" in *:*) continue ;; esac              # IPv6 adresleri atlanır
  HOSTS="${HOSTS:+$HOSTS,}$a"; ORIGINS="${ORIGINS:+$ORIGINS,}http://$a"
done
STATIK=/srv/fetokul/static
env_yaz DEBUG 0
env_yaz ALLOWED_HOSTS "$HOSTS"
env_yaz CSRF_TRUSTED_ORIGINS "$ORIGINS"
env_yaz STATIC_ROOT "$STATIK"
sudo install -d -o "$USER" -g "$USER" -m 755 /srv/fetokul "$STATIK"
( cd "$KOK" && "$VPY" manage.py collectstatic --noinput | tail -1 && "$VPY" manage.py check --deploy 2>&1 | grep -c "WARN" | sed 's/^/check --deploy uyarı sayısı (HTTPS kaynaklı, beklenir): /' || true )

adim 4/5 "gunicorn servisi (fetokul-web)"
sed "s#@PROJE@#$KOK#g" "$KOK/linux/fetokul-web-sunucu.service" > "$BIRIM"
systemctl --user daemon-reload
systemctl --user enable fetokul-web.service >/dev/null 2>&1
systemctl --user restart fetokul-web.service
loginctl show-user "$USER" -p Linger | grep -q yes || sudo loginctl enable-linger "$USER"

adim 5/5 "nginx sitesi"
sed "s#@STATIC@#$STATIK#g" "$KOK/linux/nginx-fetokul.conf" | sudo tee /etc/nginx/sites-available/fetokul >/dev/null
sudo ln -sf /etc/nginx/sites-available/fetokul /etc/nginx/sites-enabled/fetokul
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl enable --now nginx >/dev/null 2>&1; sudo systemctl reload nginx

sleep 3
echo "============================================================"
for a in $(echo "$HOSTS" | tr , ' '); do
  KOD="$(curl -s -o /dev/null -w '%{http_code}' "http://$a/giris/" || true)"
  echo "http://$a/  →  /giris/ HTTP ${KOD:-yok}"
done
echo "Statik: $(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1/static/timetablekopru/ortak.css")  (200 beklenir)"
echo "Günlükler: journalctl --user -u fetokul-web ; /var/log/nginx/fetokul_*.log"
echo "Kod güncellenince: collectstatic + systemctl --user restart fetokul-web (gunicorn kodu kendiliğinden yeniden yüklemez)."
