"""Nöbet dağıtımı için ders yoğunluğu tahmini (FET simülasyonundan).

Bir üretim çalıştırmasının denemeleri (tam çözüm ya da en çok yerleşen, `-highest`) örnek kabul edilir.
Her öğretmen için gün başına ders saati ve (gün, saat) meşguliyet olasılığı çıkarılır. Nöbet dağıtımı bunu
kullanarak nöbet gününü öğretmenin doğal programında 3–4 ders olan güne ve her saatte yeterli boş nöbetçi
kalacak biçimde seçer.

En iyi kaynak "nöbet simülasyonu"dur (nöbet kuralları olmadan kısa FET üretimi): nöbetli bir üretimde
nöbet günü zaten 3–4 derse zorlandığı için örnek mevcut dağılıma doğru yanlıdır.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from timetableprogram.timetable.dogrulama import yerlesim_oku
from timetableprogram.timetable.veri import oku

from ..models import Calisma, UretimCalistirmasi
from . import uretim


@dataclass
class Yogunluk:
    kaynak: str
    ornek: int
    ders: dict[tuple[str, str], float] = field(default_factory=dict)          # (öğretmen, gün) -> ort. ders saati
    mesgul: dict[tuple[str, str, int], float] = field(default_factory=dict)   # (öğretmen, gün, saat no) -> olasılık
    saat_sayisi: int = 8

    def beklenen(self, ogretmen: str, gun: str) -> float:
        return self.ders.get((ogretmen, gun), 0.0)


EN_AZ_YERLESME = 0.9   # bundan az yerleşmiş deneme örnek sayılmaz (erken takılmış programlar yanıltır)


def _denemeler(r: UretimCalistirmasi) -> list[Path]:
    bilgi = (r.metrikler or {}).get("denemeler", {}) or {}
    adlar = list(bilgi) or sorted(p.name for p in Path(r.cikti_klasoru).glob("p*") if p.is_dir())
    out = []
    for ad in adlar:
        b = bilgi.get(ad) or {}
        if b.get("toplam") and (b.get("yerlesen") or 0) < EN_AZ_YERLESME * b["toplam"]:
            continue
        x = uretim.deneme_xml(r, ad)
        if x:
            out.append(x)
    return out


def yogunluk_hesapla(r: UretimCalistirmasi) -> Yogunluk | None:
    hazir = uretim.hazir_fet(r)
    xmller = _denemeler(r)
    if not hazir or not xmller:
        return None
    veri = oku(hazir)
    saat_no = {h: i for i, h in enumerate(veri.saatler, 1)}
    toplam_ders: dict[tuple[str, str], float] = defaultdict(float)
    toplam_mesgul: dict[tuple[str, str, int], float] = defaultdict(float)
    for xml in xmller:
        for aid, (gun, saat, _) in yerlesim_oku(xml).items():
            e = veri.etkinlik(aid)
            if not e or not gun or saat not in saat_no or not e.ogrenciler:
                continue
            for k in range(e.sure):
                no = saat_no[saat] + k
                for t in e.ogretmenler:
                    toplam_mesgul[(t, gun, no)] += 1
                    toplam_ders[(t, gun)] += 1
    n = len(xmller)
    tur = "simülasyon" if r.parametreler.get("nobetsiz") else "üretim"
    return Yogunluk(kaynak=f"run_{r.no} ({tur}, {n} deneme)", ornek=n,
                    ders={k: v / n for k, v in toplam_ders.items()},
                    mesgul={k: v / n for k, v in toplam_mesgul.items()}, saat_sayisi=len(veri.saatler))


def kaynaklar(calisma: Calisma) -> list[dict]:
    """Yoğunluk kaynağı olabilecek çalıştırmalar (en yenisi önce; simülasyonlar öne)."""
    out = []
    for r in calisma.calistirmalar.order_by("-no"):
        if r.durum in ("bekliyor", "suruyor"):
            continue
        n = len(_denemeler(r))
        if n:
            sim = bool(r.parametreler.get("nobetsiz"))
            out.append({"r": r, "deneme": n, "simulasyon": sim,
                        "etiket": f"run_{r.no} · {'nöbet simülasyonu' if sim else 'üretim'} · {n} deneme"})
    out.sort(key=lambda x: (not x["simulasyon"], -x["r"].no))
    return out


def uzaklik(x: float, mn: int, mx: int) -> float:
    return mn - x if x < mn else (x - mx if x > mx else 0.0)


def ceza_fonksiyonu(y: Yogunluk, gunler: list[str], min_ders: int, max_ders: int, en_az_bos: int,
                    saat_bazli: dict[int, int] | None = None):
    """Dağıtım için ek ceza: nöbet gününde beklenen dersin [min,max] dışına uzaklığı +
    her (gün, saat) için beklenen boş nöbetçinin gereken sayıya eksiği."""
    saat_bazli = saat_bazli or {}

    def ceza(atama: dict[str, str]) -> float:
        c = sum(uzaklik(y.beklenen(t, g), min_ders, max_ders) for t, g in atama.items())
        gunluk: dict[str, list[str]] = defaultdict(list)
        for t, g in atama.items():
            gunluk[g].append(t)
        for g, ts in gunluk.items():
            for i in range(1, y.saat_sayisi + 1):
                bos = sum(1.0 - y.mesgul.get((t, g, i), 0.0) for t in ts)
                c += max(0.0, saat_bazli.get(i, en_az_bos) - bos)
        return c
    return ceza


def ozet(y: Yogunluk, atama: dict[str, str], min_ders: int, max_ders: int, en_az_bos: int,
         saat_bazli: dict[int, int] | None = None) -> dict:
    """Dağılımın beklenen kalitesi: nöbet günü 3–4 derse uyan nöbetçi, ortalama ders, eksik boş nöbetçi saati."""
    saat_bazli = saat_bazli or {}
    uyan = sum(1 for t, g in atama.items() if uzaklik(y.beklenen(t, g), min_ders, max_ders) <= 0.5)
    ort = sum(y.beklenen(t, g) for t, g in atama.items()) / max(1, len(atama))
    gunluk: dict[str, list[str]] = defaultdict(list)
    for t, g in atama.items():
        gunluk[g].append(t)
    eksik = sum(1 for g, ts in gunluk.items() for i in range(1, y.saat_sayisi + 1)
                if sum(1.0 - y.mesgul.get((t, g, i), 0.0) for t in ts) < saat_bazli.get(i, en_az_bos) - 0.5)
    return {"uyan": uyan, "toplam": len(atama), "ortalama": round(ort, 1), "eksik_saat": eksik}
