#!/usr/bin/env bash
# fetokul — Debian 13 (trixie) kurulumu. Proje dizininden çalıştırın:
#     bash linux/KURULUM.sh [--yedek TAM_YEDEK.tar.gz] [--imajlar DIZIN] [--wheels DIZIN] [--evet]
#
#   --yedek    Daha önceki bir TAM yedekten (Yedekleme sayfası / yedekle_calistir --tam) veriyi ve dosyaları yükler.
#              Yoksa boş veritabanı kurulur ve bir yönetici kullanıcı oluşturulur.
#   --imajlar  podman imaj dosyaları (fetcl.tar, postgres.tar) olan dizin; yoksa internetten indirilir/derlenir.
#   --wheels   Python paketleri (pip download ile hazırlanmış) dizini; yoksa internetten kurulur.
#   --evet     Sorulara varsayılan yanıtı ver (sudo parolası yine istenir).
# Tekrar çalıştırmak güvenlidir: var olan db.env / .env değerleri, kapsayıcı ve veri korunur.
set -euo pipefail

KOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
YEDEK=""; IMAJLAR=""; WHEELS=""; EVET=0
while [ $# -gt 0 ]; do
  case "$1" in
    --yedek) YEDEK="$(readlink -f "$2")"; shift 2 ;;
    --imajlar) IMAJLAR="$(readlink -f "$2")"; shift 2 ;;
    --wheels) WHEELS="$(readlink -f "$2")"; shift 2 ;;
    --evet) EVET=1; shift ;;
    -h|--help) sed -n 2,12p "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1"; exit 1 ;;
  esac
done
adim() { echo; echo "[$1] $2"; }
sor() { # sor "soru" varsayılan(e|h)
  [ "$EVET" = 1 ] && { [ "$2" = e ]; return; }
  local c; read -r -p "$1 [$( [ "$2" = e ] && echo E/h || echo e/H )] " c
  [ -z "$c" ] && c="$2"; [[ "$c" =~ ^[eE]$ ]]
}
env_yaz() { # env_yaz ANAHTAR DEĞER  (.env'de varsa değiştirir)
  local a="$1" d="$2" f="$KOK/.env"; touch "$f"; chmod 600 "$f"
  grep -v "^$a=" "$f" > "$f.yeni" || true; echo "$a=$d" >> "$f.yeni"; mv "$f.yeni" "$f"; chmod 600 "$f"
}
env_oku() { grep "^$1=" "$KOK/.env" 2>/dev/null | head -1 | cut -d= -f2- || true; }

[ -f "$KOK/manage.py" ] || { echo "HATA: $KOK bir fetokul proje dizini değil."; exit 1; }
[ "$(id -u)" != 0 ] || { echo "HATA: root olarak çalıştırmayın (normal kullanıcıyla; sudo gerekince sorulur)."; exit 1; }
. /etc/os-release
[ "${ID:-}" = debian ] || echo "UYARI: Debian değil (${PRETTY_NAME:-?}); betik Debian 13 için yazıldı."
echo "============================================================"
echo " fetokul Debian kurulumu   proje: $KOK   kullanıcı: $USER"
echo "============================================================"

# 1) Sistem paketleri
adim 1/9 "Sistem paketleri"
PAKETLER=(python3 python3-venv python3-pip podman uidmap passt dbus-user-session rsync openssh-client git curl xdg-utils)
EKSIK=()
for p in "${PAKETLER[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || EKSIK+=("$p"); done
if [ ${#EKSIK[@]} -gt 0 ]; then
  echo "Kurulacak: ${EKSIK[*]}"
  sudo apt-get update -qq && sudo apt-get install -y "${EKSIK[@]}"
else echo "Hepsi kurulu."; fi
PY=python3
$PY -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' || { echo "HATA: Python 3.12+ gerekli."; exit 1; }
# rootless podman için alt kullanıcı kimlikleri
if ! grep -q "^$USER:" /etc/subuid 2>/dev/null; then
  echo "subuid/subgid tanımlanıyor (rootless podman için)..."; sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 "$USER"
  podman system migrate || true
fi
loginctl enable-linger "$USER" 2>/dev/null || sudo loginctl enable-linger "$USER"      # oturum kapalıyken de kapsayıcılar/zamanlayıcı çalışsın

# 2) Python ortamı
adim 2/9 "Python sanal ortamı ve paketler"
[ -x "$KOK/.venv/bin/python" ] || $PY -m venv "$KOK/.venv"
VPY="$KOK/.venv/bin/python"
if [ -n "$WHEELS" ] && "$VPY" -m pip install -q --no-index --find-links "$WHEELS" -r "$KOK/requirements.txt"; then
  echo "Paketler wheels dizininden kuruldu."
else
  [ -n "$WHEELS" ] && echo "wheels ile olmadı; internetten deneniyor..."
  "$VPY" -m pip install -q -r "$KOK/requirements.txt"
fi

# 3) Kapsayıcı imajları
adim 3/9 "Kapsayıcı imajları (PostgreSQL, fet-cl)"
IMAJ_FET="localhost/fetokul-fetcl:7.0.8"; IMAJ_PG="docker.io/library/postgres:18-alpine"
if [ -n "$IMAJLAR" ]; then
  for t in fetcl.tar postgres.tar; do [ -f "$IMAJLAR/$t" ] && { echo "yükleniyor: $t"; podman load -i "$IMAJLAR/$t" >/dev/null; }; done
fi
podman image exists "$IMAJ_PG" || { echo "PostgreSQL imajı indiriliyor (internet)..."; podman pull "$IMAJ_PG"; }
podman image exists "$IMAJ_FET" || { echo "fet-cl imajı derleniyor (internet)..."; podman build -t "$IMAJ_FET" -f "$KOK/container/Containerfile.fetcl" "$KOK/container/"; }
podman run --rm --network=none "$IMAJ_FET" --version 2>&1 | head -1 || true

# 4) PostgreSQL kapsayıcısı (Quadlet)
adim 4/9 "PostgreSQL (podman, 127.0.0.1:5433)"
mkdir -p "$HOME/.config/fetokul" "$HOME/.config/containers/systemd" "$HOME/.config/systemd/user"
if [ ! -f "$HOME/.config/fetokul/db.env" ]; then
  PAROLA="$($PY -c 'import secrets; print(secrets.token_urlsafe(24))')"
  printf 'POSTGRES_USER=fetokul\nPOSTGRES_DB=fetokul\nPOSTGRES_PASSWORD=%s\n' "$PAROLA" > "$HOME/.config/fetokul/db.env"
  chmod 600 "$HOME/.config/fetokul/db.env"; echo "Yeni veritabanı parolası üretildi: ~/.config/fetokul/db.env"
fi
DBPAROLA="$(grep '^POSTGRES_PASSWORD=' "$HOME/.config/fetokul/db.env" | cut -d= -f2-)"
cp "$KOK/container/fetokul-db.container" "$HOME/.config/containers/systemd/"
systemctl --user daemon-reload
systemctl --user start fetokul-db.service
echo -n "PostgreSQL bekleniyor"
for _ in $(seq 1 60); do
  podman exec fetokul-db pg_isready -U fetokul -d fetokul >/dev/null 2>&1 && break; echo -n .; sleep 2
done; echo
podman exec fetokul-db pg_isready -U fetokul -d fetokul >/dev/null || { echo "HATA: PostgreSQL açılmadı: journalctl --user -u fetokul-db"; exit 1; }

# 5) .env
adim 5/9 ".env ayarları"
[ -f "$KOK/.env" ] || { [ -f "$KOK/.env.example" ] && cp "$KOK/.env.example" "$KOK/.env" || touch "$KOK/.env"; chmod 600 "$KOK/.env"; }
env_yaz DB_MOTOR postgres
env_yaz DB_PAROLA "$DBPAROLA"
env_yaz FET_CL_PODMAN "$IMAJ_FET"
if [ -z "$(env_oku OKUL_YONETIM_URL)" ]; then
  if sor "Okul Yönetim sunucusu şimdi tanımlansın mı (yayın için)?" h; then
    read -r -p "  Adres (örn. http://sunucu-adresi): " u; [ -n "$u" ] && env_yaz OKUL_YONETIM_URL "${u%/}"
    read -r -p "  Yayın anahtarı (sunucudaki FET_YAYIN_ANAHTARI): " k; [ -n "$k" ] && env_yaz FET_YAYIN_ANAHTARI "$k"
  fi
fi
echo ".env hazır ($KOK/.env). Okul Yönetim ayarlarını sonra da bu dosyadan değiştirebilirsiniz."

# kurallar.json (okula özgü, depoda yok): yoksa örnekten
[ -f "$KOK/kurallar/kurallar.json" ] || { mkdir -p "$KOK/kurallar"; cp "$KOK/kurallar/kurallar.ornek.json" "$KOK/kurallar/kurallar.json"; echo "kurallar/kurallar.json örnekten oluşturuldu (okulunuza göre düzenleyin)."; }

# 6) Veri: yedekten ya da boş kurulum
adim 6/9 "Veritabanı"
cd "$KOK"
mkdir -p "$HOME/tmp/timetable_calismalar" "$HOME/tmp/db_yedek"
if [ -n "$YEDEK" ]; then
  [ -f "$YEDEK" ] || { echo "HATA: yedek dosyası yok: $YEDEK"; exit 1; }
  "$VPY" manage.py yedekle_geri_yukle "$YEDEK" --evet
  echo "Yedekten yüklendi. (.env yedekten alınmaz; yukarıdaki ayarlar bu makineye göre yazıldı.)"
fi
"$VPY" manage.py migrate --noinput | tail -2
"$VPY" manage.py check
if [ -z "$YEDEK" ]; then
  echo "Boş kurulum: yönetici kullanıcı oluşturulacak (giriş için)."
  "$VPY" manage.py createsuperuser
fi

# 7) Zamanlanmış yedek
adim 7/9 "Gece yedeği (02:30)"
bash "$KOK/linux/yedek_zamanlayici_kur.sh" kur | tail -3
echo "Yedeğin USB/başka bilgisayara kopyalanması için .env: YEDEK_KOPYA_DIZINI veya YEDEK_KOPYA_SSH (bkz. linux/KURULUM.md)."

# 8) Web servisi ve kısayol
adim 8/9 "Web arayüzü servisi ve uygulama menüsü kısayolu"
sed "s#@PROJE@#$KOK#g" "$KOK/linux/fetokul-web.service" > "$HOME/.config/systemd/user/fetokul-web.service"
systemctl --user daemon-reload
if sor "Bilgisayar açılınca web arayüzü kendiliğinden başlasın mı?" e; then
  systemctl --user enable --now fetokul-web.service
else
  echo "Elle başlatma: bash $KOK/linux/BASLAT.sh"
fi
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/fetokul.desktop" <<D
[Desktop Entry]
Type=Application
Name=fetokul
Comment=Haftalık ders programı
Exec=xdg-open http://127.0.0.1:8000/
Terminal=false
Icon=x-office-calendar
Categories=Office;Education;
D

# 9) E-Okul (isteğe bağlı) ve son denetim
adim 9/9 "Denetim"
if sor "E-Okul aktarımı için Chromium kurulsun mu (internet, ~150 MB; okul ağı engelleyebilir)?" h; then
  "$VPY" -m playwright install --with-deps chromium || echo "Chromium kurulamadı; E-Okul aktarımı kullanılamaz, diğer her şey çalışır."
fi
sleep 3
KOD="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/giris/ || true)"
echo "Web arayüzü (/giris/): HTTP ${KOD:-yok}   (200 beklenir; servis açık değilse: bash linux/BASLAT.sh)"
"$VPY" manage.py shell -c "from timetableprogram.baglam import fet_bilgisi; print('fet-cl:', fet_bilgisi())" 2>&1 | tail -1
echo "============================================================"
echo " Kurulum tamam.  Tarayıcıda: http://127.0.0.1:8000/"
echo " Yedek:    http://127.0.0.1:8000/yedekleme/   Ayrıntı: linux/KURULUM.md"
echo "============================================================"
