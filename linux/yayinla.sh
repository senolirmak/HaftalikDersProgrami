#!/usr/bin/env bash
# Çalışma projesindeki COMMIT'Lİ kodu, kişisel veri taramasından geçirip GitHub'a giden temiz depoya aktarır.
#     bash linux/yayinla.sh [-m "commit iletisi"] [--evet] [--sadece-denetle]
#     bash linux/yayinla.sh --tara DİZİN            (yalnız bir dizini tara)
# Ortam: YAYIN_DIZINI (varsayılan ~/tmp/yayin/HaftalikDersProgrami; içinde git deposu ve `origin` uzak adresi olmalı).
# Akış: işlenmemiş değişiklik yok mu → git archive HEAD → TARAMA (öğretmen/okul adları canlı veritabanından, .env parolaları,
# IP, e-posta, anahtar, sertifika) → yayın klasörüne eşitle → testler → commit → onay → push. Tarama bir şey bulursa hiçbir şey gönderilmez.
# Bu betik kişisel veri içermez: taranacak adlar çalışma zamanında veritabanından okunur.
set -euo pipefail
KOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
YAYIN="${YAYIN_DIZINI:-$HOME/tmp/yayin/HaftalikDersProgrami}"
VPY="$KOK/.venv/bin/python"
MESAJ=""; EVET=0; SADECE=0; TARA=""
while [ $# -gt 0 ]; do
  case "$1" in
    -m) MESAJ="$2"; shift 2 ;;
    --evet) EVET=1; shift ;;
    --sadece-denetle) SADECE=1; shift ;;
    --tara) TARA="$(readlink -f "$2")"; shift 2 ;;
    -h|--help) sed -n 2,9p "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1"; exit 1 ;;
  esac
done

tara() { # tara DİZİN → bulgu varsa 1 döner
  local dizin="$1" liste; liste="$(mktemp)"; trap 'rm -f "$liste"' RETURN
  # taranacak değerler: veritabanındaki öğretmen/okul adları + .env'deki gizli değerler (dosyaya yalnız bu betik yazar, sonra silinir)
  ( cd "$KOK" && "$VPY" manage.py shell -c "
from timetablekopru.models import CalismaOgretmen, Okul
for a in set(CalismaOgretmen.objects.values_list('ad', flat=True)) | set(Okul.objects.values_list('ad', flat=True)):
    if a and len(a) > 5: print(a)
" 2>/dev/null | grep -v "^\s*$" | grep -v "objects imported" > "$liste" ) || true
  if [ -f "$KOK/.env" ]; then
    grep -E "^(DB_PAROLA|FET_YAYIN_ANAHTARI|SECRET_KEY|OKUL_BASLIK)=" "$KOK/.env" | cut -d= -f2- | awk 'length($0) >= 8' | tr '|' '\n' | awk 'length($0) >= 8' >> "$liste" || true
  fi
  DIZIN="$dizin" LISTE="$liste" HOME_YOLU="$HOME" python3 - <<'PY'
import os, re, sys
dizin, liste = os.environ["DIZIN"], os.environ["LISTE"]
degerler = [l.strip() for l in open(liste, encoding="utf-8") if l.strip()]
def kat(s): return s.replace("İ", "i").replace("I", "ı").lower()
sabit = [
    (r"192\.168\.\d+\.\d+", "özel ağ IP adresi"), (r"\b10\.\d+\.\d+\.\d+\b", "özel ağ IP adresi"),
    (r"[\w.+-]+@(gmail|hotmail|outlook|yahoo|meb\.k12)\.[\w.]+", "e-posta"), (r"django-insecure-[\w!*^%$#@()+=-]+", "Django gizli anahtarı"),
    (r"-----BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)-----", "anahtar/sertifika"), (r"AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}", "bulut/GitHub anahtarı"),
    (re.escape(os.environ["HOME_YOLU"]) + r"/", "ev dizini yolu"),
]
bulgu = 0
for kok, dizinler, dosyalar in os.walk(dizin):
    dizinler[:] = [d for d in dizinler if d not in (".git", "__pycache__")]
    for f in dosyalar:
        p = os.path.join(kok, f); goreli = os.path.relpath(p, dizin)
        if f.endswith((".crt", ".pem", ".key", ".xlsx", ".sqlite3", ".env")) or f == ".env":
            print(f"BULGU {goreli}: yasaklı dosya türü"); bulgu += 1; continue
        try: satirlar = open(p, encoding="utf-8").read().split("\n")
        except (UnicodeDecodeError, OSError):
            print(f"BULGU {goreli}: ikili/okunamayan dosya (elle bakın)"); bulgu += 1; continue
        for no, s in enumerate(satirlar, 1):
            if "&copy;" in s: continue                     # telif satırı bilinçli
            k = kat(s)
            for d in degerler:
                if kat(d) in k:
                    print(f"BULGU {goreli}:{no}: veritabanı/.env değeri geçiyor ({d[:3]}…)"); bulgu += 1
            for kalip, ad in sabit:
                if re.search(kalip, s):
                    print(f"BULGU {goreli}:{no}: {ad}"); bulgu += 1
print(f"{len(degerler)} değer + {len(sabit)} kalıp tarandı; bulgu: {bulgu}")
sys.exit(1 if bulgu else 0)
PY
}

if [ -n "$TARA" ]; then tara "$TARA"; exit $?; fi

[ -d "$YAYIN/.git" ] || { echo "HATA: $YAYIN bir git deposu değil."; exit 1; }
[ -x "$VPY" ] || { echo "HATA: $VPY yok."; exit 1; }
cd "$KOK"
[ -z "$(git status --porcelain)" ] || { echo "HATA: işlenmemiş değişiklik var; önce commit atın (yalnız commit'li kod yayınlanır)."; git status --short | head; exit 1; }

GECICI="$(mktemp -d)"; trap 'rm -rf "$GECICI"' EXIT
echo "[1/5] Kod dışa aktarılıyor (git archive HEAD)"
git archive HEAD | tar -x -C "$GECICI"
echo "[2/5] Kişisel veri taraması"
tara "$GECICI" || { echo "DURDUM: taramada bulgu var; hiçbir şey gönderilmedi. Bulguları temizleyip commit'leyin."; exit 2; }

echo "[3/5] Yayın klasörüne eşitleniyor"
rsync -a --delete --exclude=.git "$GECICI"/ "$YAYIN"/
cd "$YAYIN"
echo "[4/5] Testler (yayın kopyasında)"
if ! "$VPY" manage.py test yedekle timetablekopru 2>&1 | tail -4 | tee /dev/stderr | grep -q "^OK"; then
  rm -f .env db.sqlite3; echo "DURDUM: testler geçmedi."; exit 3
fi
rm -f .env db.sqlite3; find . -name __pycache__ -prune -not -path "./.git/*" -exec rm -rf {} + 2>/dev/null || true
git add -A
if git diff --cached --quiet; then echo "Yayınlanacak yeni değişiklik yok."; exit 0; fi
git diff --cached --stat | tail -15
[ "$SADECE" = 1 ] && { echo "(--sadece-denetle: commit ve push yapılmadı; yayın klasörüne değişiklikler eklendi)"; exit 0; }

[ -n "$MESAJ" ] || MESAJ="$(git -C "$KOK" log -1 --format=%s)"
echo "[5/5] Commit: $MESAJ"
if [ "$EVET" != 1 ]; then read -r -p "GitHub'a gönderilsin mi? [e/H] " c; [[ "$c" =~ ^[eE]$ ]] || { echo "Gönderilmedi (değişiklikler yayın klasöründe commit'lenmedi)."; exit 0; }; fi
git commit -q -m "$MESAJ"
git push origin HEAD
echo "Yayınlandı: $(git log -1 --format='%h %s')"
