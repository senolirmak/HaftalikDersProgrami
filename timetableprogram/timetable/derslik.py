"""
Derslik (oda) tanımları ve etkinliklere derslik atama.

Yapılandırma (JSON) biçimi:
{
  "gercek": {"GS-1": 40, "MZ-1": 40},                  # ad: kapasite
  "sanal": {"GSM": [["GS-1", "GS-2"], ["MZ-1", "MZ-2"]]},  # her kümeden bir gerçek derslik kullanılır
  "atamalar": [                                         # sırayla; etkinliğe ilk eşleşen kural uygulanır
    {"ogretmen": "AYŞE ÖRNEK", "derslik": "GSM-MZ1"},
    {"dersler": ["GÖRSEL SANATLAR/MÜZİK"], "derslik": "GSM"}
  ]
}
Bir atama kuralında "ogretmen" ve/veya "dersler" bulunabilir; ikisi de verilmişse ikisi de sağlanmalı.

FET sanal derslik: etkinlik, sanal dersliğin her "gerçek derslik kümesinden" birer gerçek derslik
kaplar. Böylece iki öğretmenli bölünmüş ders (ör. Görsel + Müzik) iki atölyeyi aynı anda kullanır.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from .donusum import ETIKET, DonusumRaporu, _alt, yorum_metni
from .veri import TimetableVeri

DERSLIK_ETIKETI = f"{ETIKET}: derslik"


def yapilandirma_oku(yol: str | Path) -> dict:
    return json.loads(Path(yol).read_text(encoding="utf-8"))


def _oda_listesi(veri: TimetableVeri) -> ET.Element:
    rl = veri.kok.find("Rooms_List")
    if rl is None:
        # Rooms_List, Buildings_List'ten hemen sonra gelmeli
        bl = veri.kok.find("Buildings_List")
        rl = ET.Element("Rooms_List")
        veri.kok.insert(list(veri.kok).index(bl) + 1, rl)
    return rl


def _oda_temel(rl: ET.Element, ad: str, kapasite: int, sanal: bool) -> ET.Element:
    r = ET.SubElement(rl, "Room")
    _alt(r, "Name", ad)
    _alt(r, "Long_Name", "")
    _alt(r, "Code", "")
    _alt(r, "Building", "")
    _alt(r, "Capacity", str(kapasite))
    _alt(r, "Virtual", "true" if sanal else "false")
    return r


def derslikleri_uygula(veri: TimetableVeri, yap: dict, rapor: DonusumRaporu) -> None:
    rl = _oda_listesi(veri)
    mevcut = {r.findtext("Name") for r in rl.findall("Room")}

    # Önceki timetableokul (ya da eski fetokul) derslik kısıtlarını temizle (yeniden üretilebilir olsun)
    sl = veri.kok.find("Space_Constraints_List")
    for k in list(sl):
        if yorum_metni(k).startswith(DERSLIK_ETIKETI):
            sl.remove(k)

    for ad, kap in yap.get("gercek", {}).items():
        if ad in mevcut:
            continue
        r = _oda_temel(rl, ad, int(kap), sanal=False)
        _alt(r, "Comments", DERSLIK_ETIKETI)
        mevcut.add(ad)
    for ad, kumeler in yap.get("sanal", {}).items():
        if ad in mevcut:
            continue
        for kume in kumeler:
            for g in kume:
                if g not in mevcut:
                    raise ValueError(f"Sanal derslik {ad}: tanımsız gerçek derslik {g}")
        r = _oda_temel(rl, ad, 1000, sanal=True)
        _alt(r, "Number_of_Sets_of_Real_Rooms", str(len(kumeler)))
        for kume in kumeler:
            s = ET.SubElement(r, "Set_of_Real_Rooms")
            _alt(s, "Number_of_Real_Rooms", str(len(kume)))
            for g in kume:
                _alt(s, "Real_Room", g)
        _alt(r, "Comments", DERSLIK_ETIKETI)
        mevcut.add(ad)
    rapor.ekle(f"Derslikler: gerçek {list(yap.get('gercek', {}))}, sanal {list(yap.get('sanal', {}))}")

    atamalar = yap.get("atamalar", [])
    for a in atamalar:
        if a["derslik"] not in mevcut:
            raise ValueError(f"Atama: tanımsız derslik {a['derslik']}")
        if "ogretmen" in a and a["ogretmen"] not in veri.ogretmenler:
            raise ValueError(f"Atama: .fet'te olmayan öğretmen {a['ogretmen']}")
        for d in a.get("dersler", []):
            if d not in veri.dersler:
                raise ValueError(f"Atama: .fet'te olmayan ders {d!r}")

    # Kaynakta zaten derslik kısıtı olan etkinliklere dokunma (derslikler kaynağa işlenmiş olabilir)
    zaten = {int(k.findtext("Activity_Id")) for k in sl.findall("ConstraintActivityPreferredRoom")}
    sayac: dict[str, int] = {}
    for e in veri.aktif_etkinlikler:
        if e.id in zaten:
            continue
        for a in atamalar:
            if "ogretmen" in a and a["ogretmen"] not in e.ogretmenler:
                continue
            if "dersler" in a and e.ders not in a["dersler"]:
                continue
            k = ET.SubElement(sl, "ConstraintActivityPreferredRoom")
            _alt(k, "Weight_Percentage", "100")
            _alt(k, "Activity_Id", str(e.id))
            _alt(k, "Room", a["derslik"])
            _alt(k, "Permanently_Locked", "false")
            _alt(k, "Active", "true")
            _alt(k, "Comments", f"{DERSLIK_ETIKETI}: {e.ders} / {', '.join(e.ogretmenler)}")
            sayac[a["derslik"]] = sayac.get(a["derslik"], 0) + 1
            break
    for d, n in sayac.items():
        rapor.ekle(f"  {d}: {n} etkinlik atandı.")


def derslik_doluluk_kontrolu(veri: TimetableVeri, yap: dict) -> list[str]:
    """Her gerçek dersliğin haftalık yükü slot sayısını aşıyor mu (kaba üst sınır kontrolü)."""
    kumeler = yap.get("sanal", {})
    atamalar = yap.get("atamalar", [])
    yuk: dict[str, float] = {}
    for e in veri.aktif_etkinlikler:
        for a in atamalar:
            if "ogretmen" in a and a["ogretmen"] not in e.ogretmenler:
                continue
            if "dersler" in a and e.ders not in a["dersler"]:
                continue
            for kume in kumeler.get(a["derslik"], [[a["derslik"]]]):
                for g in kume:      # yük kümedeki dersliklere eşit paylaştırılır
                    yuk[g] = yuk.get(g, 0) + e.sure / len(kume)
            break
    uyarilar = []
    for kume_listesi in kumeler.values():
        for kume in kume_listesi:
            toplam = sum(yuk.get(g, 0) for g in kume)
            if toplam > len(kume) * veri.slot_sayisi:
                uyarilar.append(f"Derslik kümesi {kume}: {toplam:.0f} saat > kapasite "
                                f"{len(kume) * veri.slot_sayisi}")
    for g, y in yuk.items():
        if y > veri.slot_sayisi:
            uyarilar.append(f"{g}: {y:.0f} saat > {veri.slot_sayisi}")
    return uyarilar
