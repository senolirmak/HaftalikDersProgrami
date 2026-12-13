#!/usr/bin/env bash
# Okul bilgisayarına taşınacak KURULUM PAKETİNİ (USB'ye kopyalanacak klasör) hazırlar. Kaynak makinede (internet var) çalıştırın:
#     bash linux/paket_hazirla.sh [ÇIKTI_DİZİNİ]        (varsayılan: ~/tmp/kurulum_paketi)
# İçerik: fetokul-proje.tar.gz (git'e işlenmiş kod), wheels/ (Python paketleri), imajlar/ (podman: fetcl.tar, postgres.tar),
#         yedek/ (güncel TAM yedek: veritabanı + çözümler + kurallar + .env), KURULUM.md, SHA256SUMS
# UYARI: tam yedek .env'i (parolalar, yayın anahtarı) içerir; paketi güvenli saklayın.
set -euo pipefail
KOK="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CIKTI="$(readlink -m "${1:-$HOME/tmp/kurulum_paketi}")"
cd "$KOK"
git diff --quiet && git diff --cached --quiet || echo "UYARI: işlenmemiş değişiklikler var; pakete yalnız commit'li kod girer."
mkdir -p "$CIKTI"/{wheels,imajlar,yedek}

echo "[1/5] Kod (git archive HEAD)"
git archive --format=tar.gz --prefix=fetokul/ -o "$CIKTI/fetokul-proje.tar.gz" HEAD

echo "[2/5] Python paketleri (wheels)"
.venv/bin/python -m pip download -q -r requirements.txt -d "$CIKTI/wheels"

echo "[3/5] podman imajları"
podman save -o "$CIKTI/imajlar/fetcl.tar" localhost/fetokul-fetcl:7.0.8
podman save -o "$CIKTI/imajlar/postgres.tar" docker.io/library/postgres:18-alpine

echo "[4/5] Tam yedek"
.venv/bin/python manage.py yedekle_calistir --tam | tail -1
SON="$(ls -t "$HOME/tmp/db_yedek"/fetokul_tam_*.tar.gz | head -1)"
rm -f "$CIKTI"/yedek/*.tar.gz; cp "$SON" "$CIKTI/yedek/"; chmod 600 "$CIKTI"/yedek/*

echo "[5/5] Yönerge ve sağlama toplamları"
cp linux/KURULUM.md "$CIKTI/"
( cd "$CIKTI" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
echo; du -sh "$CIKTI"; echo "Hazır: $CIKTI  — USB'ye kopyalayın; okuldaki bilgisayarda KURULUM.md'yi izleyin."
