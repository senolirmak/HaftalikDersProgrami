"""Bir yerleşimin (fet-cl sonucu ya da elle düzenlenmiş) kalite ölçütleri.

Zorunlu/yumuşak ihlaller mevcut denetimden (timetable/dogrulama.denetle), boşluk ve nöbet uygunluğu
burada hesaplanır. Yerleşim: {etkinlik_id: (gün, saat, [derslikler])}.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from timetableprogram.timetable.calistirici import Yerlesim
from timetableprogram.timetable.dogrulama import denetle
from timetableprogram.timetable.hazirla import yapilandirma_oku
from timetableprogram.timetable.nobet import gunlere_gore, nobet_dagilimi
from timetableprogram.timetable.nobet_dagitim import pencere_kapalilari
from timetableprogram.timetable.ogle import ogle_pencereleri
from timetableprogram.timetable.olcut import nobet_parametreleri
from timetableprogram.timetable.veri import TimetableVeri


def ogretmen_bosluklari(veri: TimetableVeri, yer: dict, na=None, nobet=None) -> dict[str, int]:
    """Öğretmen -> haftalık boş saat (pencere; kapalı saatler ve verilmişse öğretmenin nöbet günü sayılmaz).
    nobet: NobetGorevi listesi; nöbet günü boşlukları nöbet saatleridir, pencere değildir (iyilestir._Durum ile aynı tanım)."""
    na = na if na is not None else pencere_kapalilari(veri)
    nobet_gunu = {n.ogretmen: n.gun for n in nobet or []}
    H = {h: i for i, h in enumerate(veri.saatler)}
    dolu: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for e in veri.aktif_etkinlikler:
        y = yer.get(e.id)
        if not y or not y[0] or y[1] not in H or not e.ogrenciler:
            continue
        for t in e.ogretmenler:
            for k in range(e.sure):
                dolu[t][y[0]].add(H[y[1]] + k)
    out = {}
    for t, gunler in dolu.items():
        kapali = {(g, H[h]) for g, h in na.get(t, set()) if h in H}
        out[t] = sum(sum(1 for i in range(min(s), max(s) + 1) if i not in s and (g, i) not in kapali)
                     for g, s in gunler.items() if g != nobet_gunu.get(t))
    return out


def gunluk_dersler(veri: TimetableVeri, yer: dict) -> dict[str, dict[str, int]]:
    """Öğretmen -> gün -> ders saati"""
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for e in veri.aktif_etkinlikler:
        y = yer.get(e.id)
        if y and y[0] and e.ogrenciler:
            for t in e.ogretmenler:
                out[t][y[0]] += e.sure
    return out


def odak_pencereleri(veri: TimetableVeri, yer: dict, kurallar: Path | None) -> dict[str, int]:
    """Öğretmen -> pencere sayısı (nöbet günü ve kapalı saatler hariç); odaklı iyileştirme adayları için."""
    from timetableprogram.timetable.iyilestir import _Durum
    yap, kok = yapilandirma_oku(kurallar) if kurallar and kurallar.exists() else ({}, None)
    d = _Durum(veri, yer, *nobet_parametreleri(yap, kok))
    return {t: n for t in veri.ogretmenler if (n := d.pencere_sayisi(t)) > 0}


def olc(veri: TimetableVeri, yer: dict, kurallar: Path | None) -> dict:
    yap, kok = yapilandirma_oku(kurallar) if kurallar and kurallar.exists() else ({}, None)
    nargs = nobet_parametreleri(yap, kok)
    nobet, mn, mx, en_az, saat_bazli = nargs
    oa = ((yap.get("genel") or {}).get("ogle_arasi") or {}).get("sonra")
    d = denetle(veri, yer, *nargs, ogle_sonra=oa)
    na = pencere_kapalilari(veri)
    bosluk = ogretmen_bosluklari(veri, yer, na, nobet)
    yerlesen = sum(1 for e in veri.aktif_etkinlikler if yer.get(e.id, ("",))[0])
    sonuc = {
        "yerlesen": yerlesen, "toplam": len(veri.aktif_etkinlikler),
        "bosluk": sum(bosluk.values()), "bosluk4": sum(1 for n in bosluk.values() if n >= 4),
        "zorunlu": len(d.hatalar), "yumusak": len(d.bilgiler),
        "hatalar": d.hatalar[:30], "bilgiler": d.bilgiler[:30],
        "ogle": sum(len(v) for v in ogle_pencereleri(veri, yer, oa, na).values()) if oa else None,
    }
    if nobet:
        yerlesim = {i: Yerlesim(g, h) for i, (g, h, *_) in yer.items()}
        dag = nobet_dagilimi(veri, nobet, yerlesim)
        gunler = gunlere_gore(nobet)
        uygun = 0
        sorunlar = []
        for gun, kisiler in gunler.items():
            ders_ok = all(mn <= dag["ders_sayisi"].get(t, 0) <= mx for t in kisiler)
            saat_ok = all(len(dag["bos"][(gun, s)]) >= min(saat_bazli.get((gun, i + 1), saat_bazli.get(i + 1, en_az)), len(kisiler))
                          for i, s in enumerate(veri.saatler))
            if ders_ok and saat_ok:
                uygun += 1
            else:
                sorunlar.append(gun)
        sonuc.update({"nobet_uygun": uygun, "nobet_gun": len(gunler), "nobet_sorunlu": sorunlar})
    return sonuc
