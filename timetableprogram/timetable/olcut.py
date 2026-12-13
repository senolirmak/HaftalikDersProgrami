"""
Bir çözümün kalite ölçütleri (karşılaştırma ve iyileştirme öncesi/sonrası için).

  zorunlu      : dogrulama.denetle zorunlu kural ihlali sayısı (0 olmalı)
  pencere      : öğretmenlerin toplam penceresi (gün içi iki ders arası boş saat; kapalı saat sayılmaz)
  ogle         : öğle arasına bitişik pencere (öğle arası ayarlıysa)
  uzun_gun     : 7 ya da 8 saatlik öğretmen-gün sayısı
  dagilim_farki: öğretmen başına (en yoğun − en hafif çalışılan gün) ortalaması
  farkli_gun   : 'farklı günlerde' (bölünmüş dersler) ihlali
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from .dogrulama import denetle, yerlesim_oku
from .hazirla import _yol
from .nobet import nobet_oku
from .nobet_dagitim import pencere_kapalilari
from .ogle import cozum_kurallari, cozum_ogle_ayari, ogle_pencereleri
from .veri import TimetableVeri, oku


@dataclass
class Olcut:
    zorunlu: int
    pencere: int
    ogle: int | None
    uzun_gun: int
    dagilim_farki: float
    farkli_gun: int

    def sozluk(self) -> dict:
        return asdict(self)


ADLAR = {
    "zorunlu": "Zorunlu ihlal", "pencere": "Toplam pencere", "ogle": "Öğle penceresi",
    "uzun_gun": "7-8 saatlik gün", "dagilim_farki": "Günlük dağılım farkı (ort.)", "farkli_gun": "'Farklı günlerde' ihlali",
}


def nobet_parametreleri(yap: dict | None, kok: Path | None = None, nobet=None) -> tuple:
    """denetle / iyilestir için (nobet, min_ders, max_ders, en_az_bos, saat_bazli) demeti."""
    ny = (yap or {}).get("nobet") or {}
    if nobet is None:
        nobet = nobet_oku(_yol(ny["dosya"], kok)) if ny.get("dosya") and kok else []
    esik = {int(k): v for k, v in ny.get("en_az_bos_saat", {}).items() if not k.startswith("_")}
    # gün+saat istisnası: (gün, saat no) anahtarlı; saat anahtarlı eşiğin üstüne yazılır
    for g, saatler in (ny.get("en_az_bos_gun_saat") or {}).items():
        if not g.startswith("_"):
            esik.update({(g, int(s)): v for s, v in saatler.items()})
    return nobet, ny.get("min_ders", 3), ny.get("max_ders", 4), ny.get("en_az_bos", 4), esik


def olc(veri: TimetableVeri, yer: dict, nargs: tuple, ogle_sonra: int | None) -> Olcut:
    d = denetle(veri, yer, *nargs)
    na = pencere_kapalilari(veri)
    H = {h: i for i, h in enumerate(veri.saatler)}
    dolu: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for e in veri.aktif_etkinlikler:
        y = yer.get(e.id)
        if not y or not y[0] or y[1] not in H or not e.ogrenciler:
            continue
        for t in e.ogretmenler:
            for k in range(e.sure):
                dolu[t][y[0]].add(H[y[1]] + k)
    pencere, uzun, farklar = 0, 0, []
    for t, gunler in dolu.items():
        kapali = {(g, H[h]) for g, h in na.get(t, set()) if h in H}
        saatler = []
        for g, s in gunler.items():
            pencere += sum(1 for i in range(min(s), max(s) + 1) if i not in s and (g, i) not in kapali)
            uzun += len(s) >= 7
            saatler.append(len(s))
        if saatler:
            farklar.append(max(saatler) - min(saatler))
    ogle = sum(len(v) for v in ogle_pencereleri(veri, yer, ogle_sonra, na).values()) if ogle_sonra else None
    farkli = sum(1 for b in d.bilgiler if b.startswith("Aynı güne düşen")) + \
        sum(1 for h in d.hatalar if h.startswith("Aynı güne düşen"))
    return Olcut(zorunlu=len(d.hatalar), pencere=pencere, ogle=ogle, uzun_gun=uzun,
                 dagilim_farki=round(sum(farklar) / len(farklar), 2) if farklar else 0.0, farkli_gun=farkli)


def cozum_olcutu(c) -> Olcut | None:
    """Kayıtlı bir çözümün ölçütleri (çözümün kendi kuralları ve nöbet listesiyle; dosya değişmedikçe önbellekten)."""
    try:
        return _cozum_olcutu(c.kimlik, str(c.fet), str(c.xml), str(c.dizin), str(c.kok), c.xml.stat().st_mtime)
    except (OSError, ValueError, KeyError):
        return None


@lru_cache(maxsize=64)
def _cozum_olcutu(_kimlik: str, fet: str, xml: str, dizin: str, kok: str, _surum: float) -> Olcut:
    from .sonuclar import cozum_getir

    yap = cozum_kurallari(Path(dizin), Path(kok)) or {}
    c = cozum_getir(_kimlik)
    nd = c.nobet_dosyasi() if c else None
    nobet = nobet_oku(nd) if nd else []
    oa = cozum_ogle_ayari(Path(dizin), Path(kok))
    return olc(oku(fet), yerlesim_oku(xml), nobet_parametreleri(yap, nobet=nobet), oa["sonra"] if oa else None)
