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
# Sunucudaki adımlar linux/SUNUCU_GUNCELLE.sh'tadır (--tar kipi). Sunucu GitHub'a erişebiliyorsa onu doğrudan sunucuda çalıştırın.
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
ESKI="$("${SSH[@]}" "cd '$DIZIN' && { git rev-parse -q --short --verify HEAD 2>/dev/null || cat .surum 2>/dev/null; }" || true)"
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

# ── 2–10. Sunucuda: linux/SUNUCU_GUNCELLE.sh (gönderilen sürümdeki hâli) --tar kipiyle ──
UZAK_ARG=(--dizin "$DIZIN" --tar "~/$GEC/kod.tar" --surum "$SURUM")
[ "$PAKET" = 1 ] && UZAK_ARG+=(--wheels "~/$GEC/wheels")
[ "$ZORLA" = 1 ] && UZAK_ARG+=(--zorla)
DURUM=0
git show HEAD:linux/SUNUCU_GUNCELLE.sh | "${SSH[@]}" "cat > ~/$GEC/SUNUCU_GUNCELLE.sh"   # dosyadan çalışsın: stdin'e komutlar karışmasın
"${SSH[@]}" bash "~/$GEC/SUNUCU_GUNCELLE.sh" "${UZAK_ARG[@]}" || DURUM=$?
"${SSH[@]}" "rm -rf ~/$GEC" || true
exit "$DURUM"
