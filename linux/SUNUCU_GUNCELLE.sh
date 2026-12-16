#!/usr/bin/env bash
# =============================================================================
# fetokul — Sunucu Güncelleme (sunucuda çalışır)
# =============================================================================
# GitHub'dan (git) güncelle — sunucuda:
#     bash ~/Projeler/fetokul/linux/SUNUCU_GUNCELLE.sh [--kuru] [--zorla] [--dal main]
#     ssh kullanici@sunucu "bash ~/Projeler/fetokul/linux/SUNUCU_GUNCELLE.sh"
# İlk çalıştırmada paketten (tar) kurulmuş dizin git deposuna çevrilir; veriler (.env, çözümler, kurallar,
# e-Okul kayıtları, .venv) git dışıdır, dokunulmaz.
#
# Geliştirme bilgisayarından itme (internet yoksa): linux/GUNCELLE.sh bu betiği --tar ile çağırır.
#
#   --kuru    Yalnız ne geleceğini göster (git fetch dışında hiçbir şeyi değiştirme)
#   --zorla   Süren üretim / iyileştirme / e-Okul işine, yerel değişikliğe ya da "zaten güncel"e rağmen sürdür
#   --dal     İzlenecek dal (varsayılan main)
#   --depo    Uzak depo adresi (varsayılan: .env GUNCELLEME_DEPO, yoksa aşağıdaki DEPO_VARSAYILAN)
# Akış: ön kontrol → kodu al/denetle → çalışan iş denetimi → veritabanı yedeği → kod → paketler (gerekirse)
#       → migrate → collectstatic (sunucu kipindeyse) → fetokul-web yeniden başlat → sağlık denetimi → özet
# =============================================================================
set -euo pipefail

DEPO_VARSAYILAN="https://github.com/senolirmak/HaftalikDersProgrami.git"
DAL="main"; ZORLA=0; KURU=0; DEPO=""; TAR=""; TAR_SURUM=""; WHEELS=""; DIZIN=""
while [ $# -gt 0 ]; do
  case "$1" in
    --kuru) KURU=1; shift ;;
    --zorla) ZORLA=1; shift ;;
    --dal) DAL="$2"; shift 2 ;;
    --depo) DEPO="$2"; shift 2 ;;
    --dizin) DIZIN="$2"; shift 2 ;;
    --tar) TAR="$2"; shift 2 ;;            # GUNCELLE.sh: git archive çıktısı
    --surum) TAR_SURUM="$2"; shift 2 ;;    # GUNCELLE.sh: gönderilen commit
    --wheels) WHEELS="$2"; shift 2 ;;      # GUNCELLE.sh: pip download dizini
    -h|--help) sed -n 2,19p "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1"; exit 1 ;;
  esac
done

KIRMIZI='\033[0;31m'; YESIL='\033[0;32m'; SARI='\033[1;33m'; MAVI='\033[0;34m'; SIFIRLA='\033[0m'
bilgi()  { echo -e "${MAVI}[BİLGİ]${SIFIRLA}  $*"; }
basari() { echo -e "${YESIL}[TAMAM]${SIFIRLA}  $*"; }
uyari()  { echo -e "${SARI}[UYARI]${SIFIRLA}  $*"; }
hata()   { echo -e "${KIRMIZI}[HATA]${SIFIRLA}   $*" >&2; exit 1; }

# Proje dizini: --dizin > betiğin bulunduğu proje > ~/Projeler/fetokul (stdin'den çalıştırılınca)
if [ -z "$DIZIN" ]; then
  if [ -f "${BASH_SOURCE[0]:-}" ]; then DIZIN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; else DIZIN="$HOME/Projeler/fetokul"; fi
fi
case "$DIZIN" in /*) ;; *) DIZIN="$HOME/$DIZIN" ;; esac
cd "$DIZIN" 2>/dev/null || hata "Proje dizini bulunamadı: $DIZIN"
VPY="$DIZIN/.venv/bin/python"
KIP="git"; [ -n "$TAR" ] && KIP="tar"

# ssh komut oturumunda kullanıcı systemd/D-Bus değişkenleri eksik olabilir (podman, systemctl --user için gerekli)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
[ -S "$XDG_RUNTIME_DIR/bus" ] && export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
# pip ve git sistem sertifika deposunu kullansın (MEB SSL denetim sertifikası orada)
[ -f /etc/ssl/certs/ca-certificates.crt ] && export PIP_CERT=/etc/ssl/certs/ca-certificates.crt

echo ""
echo -e "${MAVI}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "${MAVI}  fetokul — Sunucu Güncelleme ($KIP)  $(hostname)${SIFIRLA}"
echo -e "${MAVI}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo ""

KOD_DEGISTI=0; DB_YEDEK=""; GERI_KOMUT=""
geri_donus_notu() {
  [ "$1" != 0 ] && [ "$KOD_DEGISTI" = 1 ] || return 0
  echo -e "${SARI}Kod değişti ama güncelleme tamamlanmadı. Eski koda dönmek için:${SIFIRLA}"
  echo "  $GERI_KOMUT && systemctl --user restart fetokul-web"
  [ -n "$DB_YEDEK" ] && echo "  Veritabanı yedeği: $DB_YEDEK  (Yedekleme sayfasından geri yüklenebilir)"
}
trap 'geri_donus_notu $?' EXIT

# ── 1. Ön kontroller ─────────────────────────────────────────────
bilgi "Sunucu bileşenleri kontrol ediliyor..."
[ -f manage.py ] || hata "$DIZIN bir fetokul proje dizini değil."
[ -x "$VPY" ] || hata "Python sanal ortamı yok: $DIZIN/.venv (önce linux/KURULUM.sh)"
[ -f .env ] || hata ".env dosyası yok."
command -v podman >/dev/null || hata "podman bulunamadı."
[ "$KIP" = tar ] || command -v git >/dev/null || hata "git yok: sudo apt-get install -y git"
DB_KONTEYNER="$(grep '^DB_KONTEYNER=' .env | cut -d= -f2- || true)"; DB_KONTEYNER="${DB_KONTEYNER:-fetokul-db}"
podman exec "$DB_KONTEYNER" pg_isready -q 2>/dev/null || hata "PostgreSQL kapsayıcısı çalışmıyor: $DB_KONTEYNER (systemctl --user start fetokul-db)"
basari "Ön kontroller tamamlandı."

# ── 2. Gelecek kodu belirle ───────────────────────────────────────
# ESKI: sunucudaki sürüm (git deposuysa HEAD, paketten/itmeyle kurulduysa .surum)
ESKI="$(git rev-parse -q --verify HEAD 2>/dev/null || cat .surum 2>/dev/null || true)"   # yarım kalmış ilk geçişte HEAD yoktur
if [ "$KIP" = git ]; then
  [ -n "$DEPO" ] || DEPO="$(grep '^GUNCELLEME_DEPO=' .env | cut -d= -f2- || true)"; DEPO="${DEPO:-$DEPO_VARSAYILAN}"
  if [ ! -d .git ]; then
    bilgi "Proje dizini git deposuna çevriliyor (ilk kez): $DEPO"
    [ "$KURU" = 1 ] && { GIT_DIR_GECICI="$(mktemp -d)"; export GIT_DIR="$GIT_DIR_GECICI"; }
    git init -q -b "$DAL" && git remote add origin "$DEPO"
  fi
  git remote set-url origin "$DEPO"
  bilgi "GitHub'dan alınıyor: $DEPO ($DAL)..."
  git fetch -q origin "$DAL" || hata "git fetch başarısız (ağ / sertifika?): $DEPO"
  YENI="$(git rev-parse "origin/$DAL")"
  # Geri gitmeyi önle: sunucudaki sürüm gelen sürümün atası olmalı
  if [ -n "$ESKI" ]; then
    git cat-file -e "${ESKI}^{commit}" 2>/dev/null \
      || hata "Sunucudaki sürüm ($ESKI) $DEPO deposunda yok. Önce o kodu GitHub'a gönderin (ya da linux/GUNCELLE.sh ile itin)."
    if ! git merge-base --is-ancestor "$ESKI" "$YENI"; then
      [ "$ZORLA" = 1 ] || hata "GitHub'daki sürüm (${YENI:0:7}) sunucudakinin (${ESKI:0:7}) devamı değil (daha eski ya da ayrık). Önce GitHub'ı güncelleyin; bilerek dönmek için --zorla."
      uyari "--zorla: sunucu ${YENI:0:7} sürümüne GERİ/YANA alınıyor."
    fi
    if [ "$ESKI" = "$YENI" ] && [ "$ZORLA" != 1 ]; then
      basari "Sunucu zaten güncel: ${YENI:0:7} $(git log -1 --format=%s "$YENI")"; [ -n "${GIT_DIR_GECICI:-}" ] && rm -rf "$GIT_DIR_GECICI"; exit 0
    fi
    bilgi "Sunucudaki sürüm: ${ESKI:0:7} → gelecek: ${YENI:0:7}"
    git log --oneline "$ESKI..$YENI" | sed 's/^/        /'
    git diff --name-only --diff-filter=A "$ESKI" "$YENI" -- '*/migrations/*' | sed 's/^/        yeni migration: /'
    PAKET=0; git diff --quiet "$ESKI" "$YENI" -- requirements.txt || PAKET=1
  else
    [ "$ZORLA" = 1 ] || hata "Sunucudaki sürüm bilinmiyor (.surum yok); hangi koddan gelindiği denetlenemez. Bilerek sürdürmek için --zorla."
    uyari "--zorla: sunucudaki sürüm bilinmiyor; ${YENI:0:7} kurulacak."
    PAKET=1
  fi
  if [ -d .git ] && [ -z "${GIT_DIR:-}" ] && [ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]; then
    git status --short --untracked-files=no | sed 's/^/        /'
    [ "$ZORLA" = 1 ] || hata "Sunucuda yerel kod değişikliği var (yukarıda). Kaldırın ya da --zorla (değişiklikler SİLİNİR)."
  fi
  if [ "$KURU" = 1 ]; then
    [ -n "${GIT_DIR_GECICI:-}" ] && rm -rf "$GIT_DIR_GECICI"
    echo; basari "Kuru çalıştırma: kod, veritabanı ve servisler değiştirilmedi."; exit 0
  fi
else
  [ -f "$TAR" ] || hata "Kod arşivi yok: $TAR"
  [ -d .git ] && { [ "$ZORLA" = 1 ] || hata "Bu sunucu git ile güncelleniyor (SUNUCU_GUNCELLE.sh). İtme yerine kodu GitHub'a gönderip onu kullanın; ya da --zorla."; }
  YENI="$TAR_SURUM"
  bilgi "Sunucudaki sürüm: ${ESKI:-?} → gelecek: $YENI"
  PAKET=0; [ -n "$WHEELS" ] && PAKET=1
fi

# ── 3. Çalışan işler: süreç kodu başlangıçta yükler; dosyalar değişince geç yüklenen modüller karışabilir
ISLER="$(pgrep -af 'manage.py (timetablekopru_uret|timetable_iyilestir|eokul_gir)' || true)"
if [ -n "$ISLER" ]; then
  echo "$ISLER" | sed 's/^/        /'
  [ "$ZORLA" = 1 ] || hata "Sunucuda süren iş var (üretim / iyileştirme / e-Okul). Bitmesini bekleyin ya da --zorla verin."
  uyari "--zorla: süren işler eski kodla devam edecek."
fi

# ── 4. Veritabanı yedeği (proje yedekleme düzeni, YEDEK_SAKLA kuralıyla) ──
bilgi "Veritabanı yedeği alınıyor..."
DB_YEDEK="$("$VPY" manage.py yedekle_calistir | sed -n 's/^Yedek alındı: //p')"
[ -s "$DB_YEDEK" ] || hata "Veritabanı yedeği alınamadı."
basari "Veritabanı yedeği: $DB_YEDEK ($(du -h "$DB_YEDEK" | cut -f1))"

# ── 5. Kod ───────────────────────────────────────────────────────
bilgi "Kod güncelleniyor..."
if [ "$KIP" = git ]; then
  ESKI_DOSYALAR=""; [ -f .surum_dosyalari ] && ESKI_DOSYALAR="$(cat .surum_dosyalari)"
  if [ -n "$ESKI" ] && git cat-file -e "${ESKI}^{commit}" 2>/dev/null; then GERI_KOMUT="git -C '$DIZIN' reset -q --hard $ESKI"
  else GERI_KOMUT="(eski sürüm git'te yok: yedekten geri yükleyin)"; fi
  KOD_DEGISTI=1
  git reset -q --hard "$YENI"           # yalnız git'teki dosyalar değişir; .gitignore'daki veri dizinlerine dokunulmaz
  git branch -q --set-upstream-to="origin/$DAL" 2>/dev/null || true
  if [ -n "$ESKI_DOSYALAR" ]; then      # paketten/itmeyle gelmiş, artık depoda olmayan dosyaları kaldır
    SILINEN="$(comm -23 <(echo "$ESKI_DOSYALAR" | sed 's#^\./##' | sort) <(git ls-files | sort))"
    [ -n "$SILINEN" ] && { echo "$SILINEN" | sed 's/^/        silindi: /'; echo "$SILINEN" | xargs -r -d '\n' rm -f --; }
  fi
  rm -f .surum .surum_dosyalari
else
  ARSIV_DIZIN="$HOME/tmp/fetokul_onceki_kod"; mkdir -p "$ARSIV_DIZIN"
  ARSIV="$ARSIV_DIZIN/kod_${ESKI:-ilk}_$(date +%Y%m%d_%H%M%S).tar.gz"
  if [ -f .surum_dosyalari ]; then
    tar -czf "$ARSIV" --ignore-failed-read -T .surum_dosyalari .surum .surum_dosyalari 2>/dev/null || true
  else   # ilk güncelleme: depo dışı veriyi katmadan
    tar -czf "$ARSIV" --exclude=./.venv --exclude=./.git --exclude=./timetable_ciktilar --exclude=./kurallar \
        --exclude=./eokul_kayitlar --exclude=./staticfiles --exclude=./.env --exclude='__pycache__' .
  fi
  ls -t "$ARSIV_DIZIN"/kod_*.tar.gz 2>/dev/null | tail -n +6 | xargs -r rm -f      # son 5 arşiv kalsın
  bilgi "Eski kod arşivlendi: $ARSIV"
  GERI_KOMUT="tar -C '$DIZIN' -xzf '$ARSIV'"
  YENI_LISTE="$(mktemp)"; tar -tf "$TAR" | grep -v '/$' | sed 's#^#./#' | sort > "$YENI_LISTE"
  KOD_DEGISTI=1
  tar -C "$DIZIN" -xf "$TAR"
  if [ -f .surum_dosyalari ]; then       # depodan silinmiş dosyaları kaldır (yalnız önceki sürümün dosyaları)
    SILINEN="$(comm -23 <(sort .surum_dosyalari) "$YENI_LISTE")"
    [ -n "$SILINEN" ] && { echo "$SILINEN" | sed 's/^/        silindi: /'; echo "$SILINEN" | xargs -r -d '\n' rm -f --; }
  fi
  cp "$YENI_LISTE" .surum_dosyalari; rm -f "$YENI_LISTE"
  echo "$YENI" > .surum
fi
chmod +x linux/*.sh 2>/dev/null || true
basari "Kod güncellendi: ${YENI:0:7}"

# ── 6. Paketler ──────────────────────────────────────────────────
if [ "$PAKET" = 1 ]; then
  bilgi "Python paketleri güncelleniyor..."
  if [ -n "$WHEELS" ]; then "$VPY" -m pip install -q --no-index --find-links "$WHEELS" -r requirements.txt
  else "$VPY" -m pip install -q -r requirements.txt \
    || hata "pip internetten kuramadı. Geliştirme bilgisayarından paketlerle itin: bash linux/GUNCELLE.sh $(id -un)@<sunucu>"; fi
  basari "Paketler güncellendi."
else
  bilgi "requirements.txt değişmedi; paketler atlandı."
fi

# ── 7. Migration ve denetim ──────────────────────────────────────
bilgi "Migration çalıştırılıyor..."
"$VPY" manage.py migrate --noinput | tail -n +2 | sed 's/^/        /'
"$VPY" manage.py check | sed 's/^/        /'
basari "Migration tamamlandı."

# ── 8. Statik dosyalar (yalnız sunucu kipinde: .env'de STATIC_ROOT varsa; nginx oradan verir) ──
if grep -q '^STATIC_ROOT=' .env; then
  bilgi "Statik dosyalar toplanıyor..."
  "$VPY" manage.py collectstatic --noinput --clear -v 0
  basari "Statik dosyalar güncellendi ($(grep '^STATIC_ROOT=' .env | cut -d= -f2-))."
else
  bilgi "Geliştirme kipi (STATIC_ROOT yok): collectstatic atlandı."
fi

# ── 9. Servisi yeniden başlat (KillMode=process: arayüzden başlatılmış işler ölmez) ──
bilgi "fetokul-web yeniden başlatılıyor..."
systemctl --user restart fetokul-web.service
KOD=""
for _ in $(seq 1 15); do
  KOD="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/giris/ || true)"; [ "$KOD" = 200 ] && break; sleep 1
done
systemctl --user is-active --quiet fetokul-web.service && [ "$KOD" = 200 ] \
  || hata "Servis yanıt vermiyor (HTTP ${KOD:-yok}). Günlük: journalctl --user -u fetokul-web -n 40"
basari "Uygulama çalışıyor (127.0.0.1:8000/giris/ → 200)."
if systemctl is-active --quiet nginx 2>/dev/null; then
  N="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/giris/ || true)"
  S="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/static/timetablekopru/ortak.css || true)"
  if [ "$N" = 200 ] && [ "$S" = 200 ]; then basari "nginx: sayfa $N, statik $S."; else uyari "nginx: sayfa ${N:-yok}, statik ${S:-yok} (200 beklenir)."; fi
fi
KOD_DEGISTI=0

# ── 10. Özet ─────────────────────────────────────────────────────
echo ""
bilgi "Kayıt sayıları:"
"$VPY" manage.py shell -v 0 -c "
from timetablekopru import models as M
for ad, m in [('Çalışma', M.Calisma), ('Çalışma öğretmeni', M.CalismaOgretmen), ('Ders ataması', M.DersAtama),
              ('Kısıt', M.Kisit), ('Nöbet görevi', M.NobetGorevi), ('Üretim çalıştırması', M.UretimCalistirmasi),
              ('Uygulanan çalışma', M.UygulananCalisma), ('Program hücresi', M.ProgramHucresi)]:
    print(f'        {ad:<22}: {m.objects.count()}')
"
echo ""
echo -e "${YESIL}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "${YESIL}  Güncelleme tamamlandı: ${YENI:0:7}${SIFIRLA}"
echo -e "${YESIL}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${SIFIRLA}"
echo -e "  Veritabanı yedeği : ${SARI}$DB_YEDEK${SIFIRLA}"
echo -e "  Geri dönüş        : $GERI_KOMUT"
echo -e "  Servis durumu     : systemctl --user status fetokul-web"
echo -e "  Canlı günlük      : journalctl --user -u fetokul-web -f"
