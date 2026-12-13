"""Küçük yardımcılar: Türkçe sıralama, proje kuralları yolu, kaynak .fet adayları."""

from __future__ import annotations

import json
import re
from pathlib import Path

from django.conf import settings

_TR = str.maketrans("ÇĞİÖŞÜçğıöşü", "CGIOSUcgiosu")


def ttk_aktif() -> bool:
    """TTK (ders okutma yetkisi) denetimi açık mı? settings.TIMETABLEKOPRU_TTK_AKTIF; varsayılan kapalı.
    Kapalıyken ders atamada her öğretmen her derse önerilir, 'TTK dışı' işaretleri ve ön kontrol uyarısı çıkmaz."""
    return bool(getattr(settings, "TIMETABLEKOPRU_TTK_AKTIF", False))


def tr_sira(s: str) -> str:
    return s.translate(_TR) + s


def proje_kurallari() -> Path:
    """Proje (kabul edilmiş) hazırlama kuralları: kurallar/kurallar.json."""
    return Path(getattr(settings, "TIMETABLE_KURALLAR", Path(settings.BASE_DIR) / "kurallar" / "kurallar.json"))


def kaynak_dizinleri() -> list[Path]:
    ev = Path.home()
    dizinler = [Path(p) for p in getattr(settings, "TIMETABLE_KAYNAK_DIZINLERI",
                                         [ev / "fet-results", ev / "Belgeler", ev / "Documents", ev / "İndirilenler",
                                          ev / "Downloads", Path(settings.BASE_DIR) / "kurallar"])]
    try:                                      # proje kurallarının kaynağının dizini önce
        yap = json.loads(proje_kurallari().read_text(encoding="utf-8"))
        dizinler.insert(0, Path(yap["kaynak"]).expanduser().parent)
    except (OSError, KeyError, ValueError):
        pass
    gorulen, sonuc = set(), []
    for d in dizinler:
        d = d.resolve()
        if d not in gorulen and d.is_dir():
            gorulen.add(d)
            sonuc.append(d)
    return sonuc


def kaynak_adaylari() -> list[str]:
    """Bilinen dizinlerdeki kaynak .fet dosyaları (hazırlanmış/çözüm/yedek dosyaları hariç), en yeni önce."""
    dosyalar = {}
    for d in kaynak_dizinleri():
        for p in d.glob("*.fet"):
            if re.search(r"_hazir|_data_and_timetable|_kullanilan|_yedek", p.stem):
                continue
            dosyalar[p.resolve()] = p.stat().st_mtime
    return [str(p) for p, _ in sorted(dosyalar.items(), key=lambda x: -x[1])]
