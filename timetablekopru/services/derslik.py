"""Branş dersliklerine otomatik dağıtım.

Müzik öğretmenleri MZ-N, Görsel Sanatlar öğretmenleri GS-N dersliklerinden birinde ders yapar. Dersliği FET seçer:
etkinliğe öğretmen başına bir gerçek derslik kümesi düşen sanal derslik verilir (ör. GSM = [GS-1, GS-2] + [MZ-1, MZ-2]).
Öğretmenin "sabit dersliği" varsa (ör. AYŞE ÖRNEK → MZ-1) küme yalnız o dersliktir.
Yer tutucu (öğrencisiz) ve şubesiz atamalara derslik verilmez; branş dersliği olmayan öğretmen (ör. Beden) küme eklemez.
"""

from __future__ import annotations

import re

from ..models import Calisma, CalismaOgretmen, Derslik

# Branş (büyük harf) -> derslik ad ön eki. Derslik adı "<önek>-<n>" ya da "<önek><n>" olmalı.
BRANS_ONEKLERI = {"MÜZİK": "MZ", "GÖRSEL SANATLAR": "GS"}


def _buyuk(s: str) -> str:
    return (s or "").replace("i", "İ").replace("ı", "I").upper().strip()


def brans_derslikleri(calisma: Calisma) -> dict[str, list[str]]:
    """{branş (büyük harf): [gerçek derslik adları]} — yalnız çalışmada bulunan derslikler."""
    gercek = [r.ad for r in calisma.derslikler.all() if not r.sanal]
    sonuc = {}
    for brans, onek in BRANS_ONEKLERI.items():
        odalar = sorted(a for a in gercek if re.fullmatch(rf"{onek}-?\d+", a, re.I))
        if odalar:
            sonuc[brans] = odalar
    return sonuc


def ogretmen_kumesi(o: CalismaOgretmen, harita: dict[str, list[str]]) -> list[str]:
    """Öğretmenin kullanabileceği derslikler; boş liste = branş dersliği yok."""
    if o.derslik_id:
        return [o.derslik.ad]
    return list(harita.get(_buyuk(o.brans), []))


def _anahtar(kumeler) -> tuple:
    return tuple(sorted(tuple(sorted(k)) for k in kumeler))


class DerslikCozucu:
    """Küme listesinden FET derslik adı üretir; gerekirse sanal dersliği oluşturur (var olanı yeniden kullanır)."""

    def __init__(self, calisma: Calisma):
        self.calisma = calisma
        self.harita = brans_derslikleri(calisma)
        self.sanallar = {_anahtar(r.gercek_kumeler): r.ad for r in calisma.derslikler.filter(sanal=True)}
        self.adlar = set(calisma.derslikler.values_list("ad", flat=True))

    def kumeler(self, ogretmenler: list[CalismaOgretmen]) -> list[list[str]]:
        return [k for k in (ogretmen_kumesi(o, self.harita) for o in ogretmenler) if k]

    def ad(self, kumeler: list[list[str]]) -> str:
        if not kumeler:
            return ""
        if len(kumeler) == 1 and len(kumeler[0]) == 1:
            return kumeler[0][0]
        a = _anahtar(kumeler)
        if a not in self.sanallar:
            ad = "+".join("/".join(k) for k in a)
            Derslik.objects.create(calisma=self.calisma, ad=ad, sanal=True, gercek_kumeler=[list(k) for k in a],
                                   aciklama="Branşa göre otomatik")
            self.sanallar[a] = ad
            self.adlar.add(ad)
        return self.sanallar[a]


def sabit_derslikleri_cikar(calisma: Calisma) -> list[str]:
    """İçe aktarılan atamaların dersliklerinden öğretmenin sabit branş dersliğini çıkarır: öğretmenin bütün
    atamalarında kendi branş dersliklerinden yalnız aynı tek derslik kullanılabiliyorsa o derslik sabitlenir."""
    harita = brans_derslikleri(calisma)
    odalar = {r.ad: r for r in calisma.derslikler.all()}
    rapor = []
    for o in calisma.ogretmenler.filter(derslik__isnull=True):
        b = set(harita.get(_buyuk(o.brans), []))
        if len(b) < 2:
            continue
        secenekler = set()
        for a in o.atamalar.select_related("derslik", "ders__derslik").filter(sube__isnull=False):
            r = a.etkin_derslik
            kumeler = (r.gercek_kumeler if r.sanal else [[r.ad]]) if r else []
            secenekler.add(frozenset(x for k in kumeler if set(k) <= b for x in k))
        if len(secenekler) == 1:
            tek = next(iter(secenekler))
            if len(tek) == 1:
                o.derslik = odalar[next(iter(tek))]
                o.save(update_fields=["derslik"])
                rapor.append(f"{o.ad}: sabit derslik {o.derslik.ad}")
    return rapor
