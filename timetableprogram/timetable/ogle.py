"""
Öğle arası ve öğle arasına bitişik pencereler.

Öğle arası, ders saati ızgarasında ayrı bir saat değildir: `sonra`. ders ile bir sonraki ders arasındadır
(ör. 6. ile 7. ders arası). Öğretmenin bir gün içinde öğle arasından önce ve sonra dersi varken
`sonra`. ya da `sonra+1`. saati boşsa (pencere), öğle arası ile birleşir ve bekleme uzar: bu istenmez.

FET 7.0.8'de pencerenin hangi saate düşeceğini kısıtlayan bir kısıt yoktur (yalnız sayısı sınırlanır).
Bu yüzden kural FET dışında uygulanır: çözümlerde ölçülür ve iyilestir ile azaltılır; iyileştirilmiş
yerleşim FET'e kilitli verilerek tüm kurallara uyduğu yeniden doğrulanır (ogle_iyilestir).

kurallar.json: "genel": {"ogle_arasi": {"sonra": 6, "agirlik": 300}}
  sonra  : öğle arasından önceki son ders saati (1 tabanlı)
  agirlik: iyileştirmede her öğle penceresinin ceza puanı (zorunlu ihlal 10000, 'farklı günler' 200)
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

VARSAYILAN_AGIRLIK = 300


def ogle_ayari(yap: dict | None) -> dict | None:
    """kurallar.json'dan öğle arası ayarı; yoksa None."""
    oa = ((yap or {}).get("genel") or {}).get("ogle_arasi")
    if not oa or not oa.get("sonra"):
        return None
    return {"sonra": int(oa["sonra"]), "agirlik": int(oa.get("agirlik", VARSAYILAN_AGIRLIK))}


def pencere_saatleri(sonra: int) -> tuple[int, int]:
    """Öğle arasına bitişik iki ders saatinin 0 tabanlı sırası (ör. sonra=6 → 5 ve 6, yani 6. ve 7. ders)."""
    return sonra - 1, sonra


def gun_ogle_pencereleri(dolu: set[int], kapali: set[int], sonra: int) -> list[int]:
    """Bir günün öğle pencereleri (0 tabanlı saat sıraları). dolu: dersli saatler, kapali: müsait olmayan saatler
    (FET'te olduğu gibi kapalı saat pencere sayılmaz)."""
    if not dolu:
        return []
    ilk, son = min(dolu), max(dolu)
    return [i for i in pencere_saatleri(sonra) if ilk < i < son and i not in dolu and i not in kapali]


def ogle_pencereleri(veri, yer: dict, sonra: int, na: dict | None = None) -> dict[str, list[tuple[str, int]]]:
    """Öğretmen → [(gün, 0 tabanlı saat)] öğle pencereleri. yer: {id: (gün, saat adı, odalar)}."""
    from .nobet_dagitim import pencere_kapalilari

    na = na if na is not None else pencere_kapalilari(veri)
    H = {h: i for i, h in enumerate(veri.saatler)}
    dolu: dict[str, dict[str, set[int]]] = {}
    for e in veri.aktif_etkinlikler:
        y = yer.get(e.id)
        if not y or not y[0] or y[1] not in H:
            continue
        for t in e.ogretmenler:
            gunler = dolu.setdefault(t, {})
            for k in range(e.sure):
                gunler.setdefault(y[0], set()).add(H[y[1]] + k)
    sonuc: dict[str, list[tuple[str, int]]] = {}
    for t, gunler in dolu.items():
        for g, saatler in gunler.items():
            kapali = {H[h] for (gg, h) in na.get(t, set()) if gg == g and h in H}
            for i in gun_ogle_pencereleri(saatler, kapali, sonra):
                sonuc.setdefault(t, []).append((g, i))
    return sonuc


def cozum_kurallari(dizin: Path, kok: Path) -> dict | None:
    """Çözüm dizininden yukarı (kökün içinde) ilk kurallar.json; yoksa proje kuralları."""
    from django.conf import settings

    d = Path(dizin)
    while d != kok and kok in d.parents:
        p = d / "kurallar.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                return None
        d = d.parent
    p = Path(getattr(settings, "TIMETABLE_KURALLAR", settings.BASE_DIR / "kurallar" / "kurallar.json"))
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def proje_kurallari() -> dict | None:
    from django.conf import settings

    p = Path(getattr(settings, "TIMETABLE_KURALLAR", settings.BASE_DIR / "kurallar" / "kurallar.json"))
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cozum_ogle_ayari(dizin: Path, kok: Path) -> dict | None:
    """Çözümün kurallarındaki öğle arası; orada yoksa proje kurallarındaki (öğle arası okulun sabit düzenidir)."""
    return ogle_ayari(cozum_kurallari(dizin, kok)) or ogle_ayari(proje_kurallari())


def cozum_girdisi(dizin: Path, kok: Path) -> Path | None:
    """Çözümün FET'e verilen hazır girdisi: dizinden yukarı (kökün içinde) ilk *_hazir_kullanilan.fet / *_hazir.fet."""
    d = Path(dizin)
    while d != kok and kok in d.parents:
        for desen in ("*_hazir_kullanilan.fet", "*_hazir.fet"):
            aday = next(iter(sorted(d.glob(desen))), None)
            if aday:
                return aday
        d = d.parent
    return None


def cozum_ogle_sayisi(c, sonra: int) -> int | None:
    """Bir çözümdeki öğle penceresi sayısı (çözümün kendi .fet'i ve yerleşimiyle; dosya değişmedikçe önbellekten)."""
    try:
        return _ogle_sayisi(str(c.fet), str(c.xml), sonra, c.xml.stat().st_mtime)
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=64)
def _ogle_sayisi(fet: str, xml: str, sonra: int, _surum: float) -> int:
    from .dogrulama import yerlesim_oku
    from .veri import oku

    return sum(len(v) for v in ogle_pencereleri(oku(fet), yerlesim_oku(xml), sonra).values())
