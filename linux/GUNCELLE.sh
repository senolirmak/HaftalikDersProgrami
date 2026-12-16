#!/usr/bin/env bash
# =============================================================================
# fetokul — Sunucu Güncelleme (geliştirme bilgisayarından çalıştırılır)
# =============================================================================
#     bash linux/GUNCELLE.sh okul@192.168.122.113 [--dizin Projeler/fetokul] [--zorla] [--kuru]
#     FETOKUL_SUNUCU=okul@192.168.122.113 bash linux/GUNCELLE.sh
#
# Sunucudaki kod bir git deposu değildir (KURULUM paketinden açılır) ve okul ağı dış servislere çıkamaz; bu yüzden
# güncelleme buradan İTİLİR: commit'li kod (git archive HEAD) ssh ile gönderilir, kalan işler sunucuda yürür:
#   ön kontrol → çalışan iş denetimi → veritabanı yedeği + eski kod arşivi → kod → paketler (gerekirse)
#   → migrate → collectstatic (sunucu kipindeyse) → fetokul-web yeniden başlat → sağlık denetimi → özet
#
#   --dizin   Sunucudaki proje dizini (ev dizinine göre ya da mutlak). Varsayılan: Projeler/fetokul
#   --zorla   Sunucuda üretim / iyileştirme / e-Okul işi sürüyorsa bile güncelle (çalışan iş eski kodla sürer)
#   --kuru    Yalnız ne değişeceğini göster; sunucuda hiçbir şeyi değiştirme
# Gereken: sunucuya parolasız ssh (ssh-copy-id), sunucuda linux/KURULUM.sh (ve isteğe bağlı SUNUCU_KUR.sh) yapılmış olmalı.
# =============================================================================
set -euo pipefail

KOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HEDEF="${FETOKUL_SUNUCU:-}"; DIZIN="Projeler/fetokul"; ZORLA=0; KURU=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dizin) DIZIN="$2"; shift 2 ;;
    --zorla) ZORLA=1; shift ;;
    --kuru) KURU=1; shift ;;
    -h|--help) sed -n 2,19p "$0"; exit 0 ;;
    -*) echo "Bilinmeyen seçenek: $1"; exit 1 ;;
    *) HEDEF="$1"; shift ;;
  esac
done

KIRMIZI='\033[0;31m'; YESIL='\033[0;32m'; SARI='\033[1;33m'; MAVI='\033[0;34m'; SIFIRLA='\033[0m'
bilgi()  { echo -e "${MAVI}[BİLGİ]${SIFIRLA}  $*"; }
basari() { echo -e "${YESIL}[TAMAM]${SIFIRLA}  $*"; }
uyari()  { echo -e "${SARI}[UYARI]${SIFIRLA}  $*"; }
hata()   { echo -e "${KIRMIZI}[HATA]${SIFIRLA}   $*" >&2; exit 1; }

[ -n "$HEDEF" ] || hata "Sunucu verilmedi: bash linux/GUNCELLE.sh kullanici@sunucu  (ya da FETOKUL_SUNUCU=...)"
cd "$KOK"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 "$HEDEF")
GEC=".fetokul_guncelleme"                      # sunucuda ev dizinine göre geçici dizin

echo ""
echo -e "${MAVI}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "${MAVI}  fetokul — Sunucu Güncelleme  →  $HEDEF${SIFIRLA}"
echo -e "${MAVI}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo ""

# ── 0. Yerel denetim ve sunucudaki sürüm ─────────────────────────
git diff --quiet && git diff --cached --quiet \
  || uyari "İşlenmemiş değişiklikler var; sunucuya yalnız commit'li kod (HEAD) gider."
SURUM="$(git rev-parse --short HEAD)"
"${SSH[@]}" true 2>/dev/null || hata "Sunucuya ssh ile bağlanılamadı: $HEDEF (parolasız ssh gerekli: ssh-copy-id $HEDEF)"
ESKI="$("${SSH[@]}" "cat '$DIZIN/.surum' 2>/dev/null" || true)"
if [ -n "$ESKI" ]; then
  [ "$ESKI" = "$SURUM" ] && uyari "Sunucu zaten $SURUM sürümünde; yine de adımlar yeniden çalıştırılacak."
  if git cat-file -e "$ESKI^{commit}" 2>/dev/null; then
    bilgi "Sunucudaki sürüm: $ESKI → gönderilecek: $SURUM"
    git log --oneline "$ESKI..HEAD" | sed 's/^/        /'
    git diff --name-only --diff-filter=A "$ESKI" HEAD -- '*/migrations/*' | sed 's/^/        yeni migration: /'
  else
    uyari "Sunucudaki sürüm ($ESKI) bu depoda bulunamadı; değişiklik listesi gösterilemiyor."
  fi
else
  bilgi "Sunucuda sürüm kaydı yok (ilk güncelleme). Gönderilecek: $SURUM"
fi

YEREL_REQ="$(sha256sum requirements.txt | cut -d' ' -f1)"
UZAK_REQ="$("${SSH[@]}" "sha256sum '$DIZIN/requirements.txt' 2>/dev/null | cut -d' ' -f1" || true)"
PAKET=0; [ "$YEREL_REQ" = "$UZAK_REQ" ] || PAKET=1
[ "$PAKET" = 1 ] && bilgi "requirements.txt değişmiş: Python paketleri de gönderilecek."

if [ "$KURU" = 1 ]; then echo; basari "Kuru çalıştırma: sunucuda hiçbir şey değiştirilmedi."; exit 0; fi

# ── 1. Gönder: kod (ve gerekirse paketler) ───────────────────────
bilgi "Kod gönderiliyor ($SURUM)..."
"${SSH[@]}" "rm -rf ~/$GEC && mkdir -p ~/$GEC"
git archive --format=tar HEAD | "${SSH[@]}" "cat > ~/$GEC/kod.tar"
if [ "$PAKET" = 1 ]; then
  WHL="$HOME/tmp/kurulum_paketi/wheels"; mkdir -p "$WHL"
  .venv/bin/python -m pip download -q -r requirements.txt -d "$WHL"
  tar -C "$WHL" -cf - . | "${SSH[@]}" "mkdir -p ~/$GEC/wheels && tar -C ~/$GEC/wheels -xf -"
fi
basari "Gönderildi."

# ── 2–10. Sunucuda ───────────────────────────────────────────────
"${SSH[@]}" bash -s -- "$DIZIN" "$SURUM" "$ZORLA" "$PAKET" "$GEC" <<'UZAK'
set -euo pipefail
DIZIN="$1"; SURUM="$2"; ZORLA="$3"; PAKET="$4"; GEC="$HOME/$5"
case "$DIZIN" in /*) ;; *) DIZIN="$HOME/$DIZIN" ;; esac
KIRMIZI='\033[0;31m'; YESIL='\033[0;32m'; SARI='\033[1;33m'; MAVI='\033[0;34m'; SIFIRLA='\033[0m'
bilgi()  { echo -e "${MAVI}[BİLGİ]${SIFIRLA}  $*"; }
basari() { echo -e "${YESIL}[TAMAM]${SIFIRLA}  $*"; }
uyari()  { echo -e "${SARI}[UYARI]${SIFIRLA}  $*"; }
hata()   { echo -e "${KIRMIZI}[HATA]${SIFIRLA}   $*" >&2; exit 1; }
# ssh komut oturumunda kullanıcı systemd/D-Bus değişkenleri eksik olabilir (podman, systemctl --user için gerekli)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
[ -S "$XDG_RUNTIME_DIR/bus" ] && export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"

KOD_DEGISTI=0; DB_YEDEK=""; ARSIV=""
geri_donus_notu() {
  [ "$1" != 0 ] && [ "$KOD_DEGISTI" = 1 ] || return 0
  echo -e "${SARI}Kod değişti ama güncelleme tamamlanmadı. Eski koda dönmek için:${SIFIRLA}"
  echo "  tar -C '$DIZIN' -xzf '$ARSIV' && systemctl --user restart fetokul-web"
  echo "  Veritabanı yedeği: $DB_YEDEK  (Yedekleme sayfasından geri yüklenebilir)"
}
trap 'geri_donus_notu $?' EXIT

cd "$DIZIN" 2>/dev/null || hata "Proje dizini bulunamadı: $DIZIN"
VPY="$DIZIN/.venv/bin/python"

# 2. Ön kontroller
bilgi "Sunucu bileşenleri kontrol ediliyor..."
[ -f manage.py ] || hata "$DIZIN bir fetokul proje dizini değil."
[ -x "$VPY" ] || hata "Python sanal ortamı yok: $DIZIN/.venv (önce linux/KURULUM.sh)"
[ -f .env ] || hata ".env dosyası yok."
command -v podman >/dev/null || hata "podman bulunamadı."
DB_KONTEYNER="$(grep '^DB_KONTEYNER=' .env | cut -d= -f2- || true)"; DB_KONTEYNER="${DB_KONTEYNER:-fetokul-db}"
podman exec "$DB_KONTEYNER" pg_isready -q 2>/dev/null || hata "PostgreSQL kapsayıcısı çalışmıyor: $DB_KONTEYNER (systemctl --user start fetokul-db)"
basari "Ön kontroller tamamlandı."

# 3. Çalışan işler: süreç Python kodunu başlangıçta yükler; dosyalar değişince geç yüklenen modüller karışabilir
ISLER="$(pgrep -af 'manage.py (timetablekopru_uret|timetable_iyilestir|eokul_gir)' || true)"
if [ -n "$ISLER" ]; then
  echo "$ISLER" | sed 's/^/        /'
  [ "$ZORLA" = 1 ] || hata "Sunucuda süren iş var (üretim / iyileştirme / e-Okul). Bitmesini bekleyin ya da --zorla verin."
  uyari "--zorla: süren işler eski kodla devam edecek."
fi

# 4. Yedek: veritabanı (proje yedekleme düzeni, YEDEK_SAKLA kuralıyla) + eski kodun arşivi
bilgi "Veritabanı yedeği alınıyor..."
DB_YEDEK="$("$VPY" manage.py yedekle_calistir | sed -n 's/^Yedek alındı: //p')"
[ -s "$DB_YEDEK" ] || hata "Veritabanı yedeği alınamadı."
basari "Veritabanı yedeği: $DB_YEDEK ($(du -h "$DB_YEDEK" | cut -f1))"

ARSIV_DIZIN="$HOME/tmp/fetokul_onceki_kod"; mkdir -p "$ARSIV_DIZIN"
ARSIV="$ARSIV_DIZIN/kod_$(cat .surum 2>/dev/null || echo ilk)_$(date +%Y%m%d_%H%M%S).tar.gz"
if [ -f .surum_dosyalari ]; then
  tar -czf "$ARSIV" --ignore-failed-read -T .surum_dosyalari .surum .surum_dosyalari 2>/dev/null || true
else   # ilk güncelleme: depo dışı veriyi (ortam, çözümler, kurallar, e-Okul kayıtları, .env) katmadan
  tar -czf "$ARSIV" --exclude=./.venv --exclude=./timetable_ciktilar --exclude=./kurallar --exclude=./eokul_kayitlar \
      --exclude=./staticfiles --exclude=./.env --exclude='__pycache__' .
fi
ls -t "$ARSIV_DIZIN"/kod_*.tar.gz 2>/dev/null | tail -n +6 | xargs -r rm -f      # son 5 arşiv kalsın
basari "Eski kod arşivlendi: $ARSIV"

# 5. Kod
bilgi "Kod güncelleniyor ($(cat .surum 2>/dev/null || echo '?') → $SURUM)..."
tar -tf "$GEC/kod.tar" | grep -v '/$' | sed 's#^#./#' | sort > "$GEC/yeni_dosyalar"
KOD_DEGISTI=1
tar -C "$DIZIN" -xf "$GEC/kod.tar"
if [ -f .surum_dosyalari ]; then       # depodan silinmiş dosyaları sunucudan da kaldır (yalnız önceki sürümün dosyaları)
  SILINEN="$(comm -23 <(sort .surum_dosyalari) "$GEC/yeni_dosyalar")"
  if [ -n "$SILINEN" ]; then
    echo "$SILINEN" | sed 's/^/        silindi: /'
    echo "$SILINEN" | xargs -r -d '\n' rm -f --
  fi
fi
cp "$GEC/yeni_dosyalar" .surum_dosyalari
echo "$SURUM" > .surum
chmod +x linux/*.sh 2>/dev/null || true
basari "Kod güncellendi."

# 6. Paketler
if [ "$PAKET" = 1 ]; then
  bilgi "Python paketleri güncelleniyor..."
  "$VPY" -m pip install -q --no-index --find-links "$GEC/wheels" -r requirements.txt
  basari "Paketler güncellendi."
else
  bilgi "requirements.txt değişmedi; paketler atlandı."
fi

# 7. Migration ve denetim
bilgi "Migration çalıştırılıyor..."
"$VPY" manage.py migrate --noinput | tail -n +2 | sed 's/^/        /'
"$VPY" manage.py check | sed 's/^/        /'
basari "Migration tamamlandı."

# 8. Statik dosyalar (yalnız sunucu kipinde: .env'de STATIC_ROOT varsa; nginx oradan verir)
if grep -q '^STATIC_ROOT=' .env; then
  bilgi "Statik dosyalar toplanıyor..."
  "$VPY" manage.py collectstatic --noinput --clear -v 0
  basari "Statik dosyalar güncellendi ($(grep '^STATIC_ROOT=' .env | cut -d= -f2-))."
else
  bilgi "Geliştirme kipi (STATIC_ROOT yok): collectstatic atlandı."
fi

# 9. Servisi yeniden başlat (KillMode=process: arayüzden başlatılmış işler ölmez)
bilgi "fetokul-web yeniden başlatılıyor..."
systemctl --user restart fetokul-web.service
for _ in $(seq 1 15); do
  KOD="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/giris/ || true)"; [ "$KOD" = 200 ] && break; sleep 1
done
systemctl --user is-active --quiet fetokul-web.service && [ "$KOD" = 200 ] \
  || hata "Servis yanıt vermiyor (HTTP ${KOD:-yok}). Günlük: journalctl --user -u fetokul-web -n 40"
basari "Uygulama çalışıyor (127.0.0.1:8000/giris/ → 200)."
if systemctl is-active --quiet nginx 2>/dev/null; then
  N="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/giris/ || true)"
  S="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/static/timetablekopru/ortak.css || true)"
  [ "$N" = 200 ] && [ "$S" = 200 ] && basari "nginx: sayfa $N, statik $S." || uyari "nginx: sayfa ${N:-yok}, statik ${S:-yok} (200 beklenir)."
fi
KOD_DEGISTI=0

# 10. Özet ve temizlik
echo ""
bilgi "Kayıt sayıları:"
"$VPY" manage.py shell -v 0 -c "
from timetablekopru import models as M
for ad, m in [('Çalışma', M.Calisma), ('Çalışma öğretmeni', M.CalismaOgretmen), ('Ders ataması', M.DersAtama),
              ('Kısıt', M.Kisit), ('Nöbet görevi', M.NobetGorevi), ('Üretim çalıştırması', M.UretimCalistirmasi),
              ('Uygulanan çalışma', M.UygulananCalisma), ('Program hücresi', M.ProgramHucresi)]:
    print(f'        {ad:<22}: {m.objects.count()}')
"
rm -rf "$GEC"
echo ""
echo -e "${YESIL}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "${YESIL}  Güncelleme tamamlandı: $SURUM${SIFIRLA}"
echo -e "${YESIL}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "  Veritabanı yedeği : ${SARI}$DB_YEDEK${SIFIRLA}"
echo -e "  Eski kod arşivi   : ${SARI}$ARSIV${SIFIRLA}"
echo -e "  Servis durumu     : systemctl --user status fetokul-web"
echo -e "  Canlı günlük      : journalctl --user -u fetokul-web -f"
UZAK
