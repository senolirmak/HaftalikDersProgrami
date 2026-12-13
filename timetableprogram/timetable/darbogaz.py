"""
Darboğaz analizi: hazırlanmış .fet'in kural gevşetilmiş varyantlarını üretir ve fet-cl ile
aynı koşullarda (aynı süre, aynı sayıda tohum) çalıştırıp karşılaştırır.

Her varyant tek bir değişiklik içerir; böylece hangi kuralın kaç etkinliği engellediği görülür.
Varyantlar yalnızca deney içindir; kaynak .fet'e ve kurallara dokunulmaz.
"""

from __future__ import annotations

import random
import xml.etree.ElementTree as ET
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .calistirici import CalistirmaSonucu, calistir
from .donusum import yorum_metni
from .nobet import NOBET_ETIKETI


@dataclass
class Varyant:
    ad: str
    aciklama: str
    uygula: Callable[[ET.Element], int]   # değişen öğe sayısını döndürür


@dataclass
class VaryantSonucu:
    varyant: Varyant
    degisen: int
    sonuclar: list[CalistirmaSonucu] = field(default_factory=list)

    @property
    def en_iyi(self) -> CalistirmaSonucu | None:
        return max(self.sonuclar, key=lambda s: (s.basarili, s.yerlesen_sayisi), default=None)


def _kisitlar(kok: ET.Element, tag: str, yorum_oneki: str | None = None):
    for liste in ("Time_Constraints_List", "Space_Constraints_List"):
        for k in kok.find(liste).findall(tag):
            if k.findtext("Active", "true") != "true":
                continue
            if yorum_oneki and not yorum_metni(k).startswith(yorum_oneki):
                continue
            yield k


def _set(k: ET.Element, etiket: str, deger) -> None:
    k.find(etiket).text = str(deger)


def _pasif(k: ET.Element) -> None:
    _set(k, "Active", "false")


def bosluk(max_gap: int | None) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintTeachersMaxGapsPerWeek"):
            _pasif(k) if max_gap is None else _set(k, "Max_Gaps", max_gap)
            n += 1
        return n
    return f


def nobet_bos_azalt(azalt: int = 1) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintActivitiesMaxSimultaneousInSelectedTimeSlots", NOBET_ETIKETI):
            _set(k, "Max_Number_of_Simultaneous_Activities",
                 int(k.findtext("Max_Number_of_Simultaneous_Activities")) + azalt)
            n += 1
        return n
    return f


def nobet_max_ders(mx: int) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintActivitiesOccupyMaxTimeSlotsFromSelection", NOBET_ETIKETI):
            _set(k, "Max_Number_of_Occupied_Time_Slots", mx)
            n += 1
        return n
    return f


def nobet_kapat(kok) -> int:
    n = 0
    for liste in ("Time_Constraints_List", "Space_Constraints_List"):
        for k in kok.find(liste):
            if yorum_metni(k).startswith(NOBET_ETIKETI + ":") and k.findtext("Active") == "true":
                _pasif(k)
                n += 1
    return n


def ogretmen_min_gun(yeni: int) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintTeacherMinDaysPerWeek"):
            if int(k.findtext("Minimum_Days_Per_Week")) > yeni:
                _set(k, "Minimum_Days_Per_Week", yeni)
                n += 1
        return n
    return f


def ogretmen_musait(ogretmenler: list[str]) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintTeacherNotAvailableTimes"):
            if k.findtext("Teacher", "").strip() in ogretmenler:
                _pasif(k)
                n += 1
        return n
    return f


def min_gun_agirlik(agirlik: float) -> Callable[[ET.Element], int]:
    def f(kok):
        n = 0
        for k in _kisitlar(kok, "ConstraintMinDaysBetweenActivities"):
            if float(k.findtext("Weight_Percentage")) > agirlik:
                _set(k, "Weight_Percentage", f"{agirlik:g}")
                n += 1
        return n
    return f


def varsayilan_varyantlar(takilan_ogretmenler: list[str]) -> list[Varyant]:
    return [
        Varyant("V0-baz", "Değişiklik yok (karşılaştırma)", lambda kok: 0),
        Varyant("V1-bosluk4", "Öğretmen haftalık boşluk sınırı 3 → 4", bosluk(4)),
        Varyant("V2-bosluk-yok", "Öğretmen haftalık boşluk sınırı kaldırıldı", bosluk(None)),
        Varyant("V3-nobet-bos3", "Her saatte en az 4 → 3 boş nöbetçi", nobet_bos_azalt(1)),
        Varyant("V4-nobet-max5", "Nöbet günü en fazla 4 → 5 ders", nobet_max_ders(5)),
        Varyant("V5-nobet-yok", "Tüm nöbet kısıtları kapalı (referans)", nobet_kapat),
        Varyant("V6-min-gun4", "Öğretmene özel 'en az 5 gün' → 4 gün", ogretmen_min_gun(4)),
        Varyant("V7-takilan-musait", "Takılan öğretmenlerin kapalı saatleri kaldırıldı", ogretmen_musait(takilan_ogretmenler)),
        Varyant("V8-farkli-gun80", "'Farklı günlerde' kısıtı ağırlığı %95 → %80", min_gun_agirlik(80)),
    ]


def varyant_dosyasi_yaz(kaynak: Path, varyant: Varyant, hedef: Path) -> int:
    agac = ET.parse(kaynak)
    n = varyant.uygula(agac.getroot())
    ET.indent(agac, space="  ")
    hedef.parent.mkdir(parents=True, exist_ok=True)
    agac.write(hedef, encoding="UTF-8", xml_declaration=True)
    return n


def calistir_hepsi(kaynak: Path, varyantlar: list[Varyant], cikti: Path,
                   sure: int, tohum_sayisi: int, es_zamanli: int) -> list[VaryantSonucu]:
    sonuclar = []
    isler = []
    for v in varyantlar:
        dosya = cikti / f"{v.ad}.fet"
        vs = VaryantSonucu(v, varyant_dosyasi_yaz(kaynak, v, dosya))
        sonuclar.append(vs)
        for i in range(tohum_sayisi):
            isler.append((vs, dosya, cikti / v.ad / f"t{i + 1}"))

    def bir(is_):
        vs, dosya, dizin = is_
        tohum = tuple(random.randint(1, 4_000_000_000) for _ in range(6))
        return vs, calistir(dosya, sure_siniri=sure, cikti_dizini=dizin, tohum=tohum)

    with ThreadPoolExecutor(es_zamanli) as ex:
        for vs, s in ex.map(bir, isler):
            vs.sonuclar.append(s)
    return sonuclar


def nobetci_bosluk_istisnasi(ek: int) -> Callable[[ET.Element], int]:
    """Genel haftalık boşluk sınırını öğretmen bazlıya çevirir: nöbetçilere +ek hak.

    Nöbetçiler, nöbet kısıtı yorumlarından ('timetableokul: nöbet: AD GÜN en az ...') bulunur.
    """
    def f(kok):
        genel = list(_kisitlar(kok, "ConstraintTeachersMaxGapsPerWeek"))
        if not genel:
            return 0
        sinir = int(genel[0].findtext("Max_Gaps"))
        for k in genel:
            _pasif(k)
        gunler = [d.findtext("Name") for d in kok.findall("Days_List/Day")]
        nobetciler = set()
        for k in _kisitlar(kok, "ConstraintActivitiesOccupyMinTimeSlotsFromSelection", NOBET_ETIKETI):
            metin = yorum_metni(k)[len(NOBET_ETIKETI) + 1:].strip()
            for g in gunler:
                if f" {g} en az" in metin:
                    nobetciler.add(metin.split(f" {g} en az")[0].strip())
        tl = kok.find("Time_Constraints_List")
        n = len(genel)
        for t in kok.findall("Teachers_List/Teacher"):
            ad = t.findtext("Name")
            k = ET.SubElement(tl, "ConstraintTeacherMaxGapsPerWeek")
            for etiket, deger in (("Weight_Percentage", "100"), ("Teacher_Name", ad),
                                  ("Max_Gaps", str(sinir + (ek if ad in nobetciler else 0))),
                                  ("Active", "true"), ("Comments", "timetableokul: darbogaz boşluk istisnası")):
                ET.SubElement(k, etiket).text = deger
            n += 1
        return n
    return f


def ikinci_tur_varyantlar(ogretmenler: list[str], bosluk_ek: int = 2) -> list[Varyant]:
    v = [Varyant("V0-baz", "Değişiklik yok (karşılaştırma)", lambda kok: 0)]
    for i, t in enumerate(ogretmenler, 1):
        v.append(Varyant(f"V9{chr(96 + i)}-musait-{t.split()[0]}", f"Yalnız {t} kapalı saatleri açık",
                         ogretmen_musait([t])))
    v.append(Varyant("V10-nobetci-bosluk", f"Nöbetçilere +{bosluk_ek} haftalık boşluk (diğerleri aynı)",
                     nobetci_bosluk_istisnasi(bosluk_ek)))
    return v


def _etkinlik_bilgisi(kok: ET.Element) -> dict[int, dict]:
    return {int(a.findtext("Id")): {"ders": a.findtext("Subject", ""),
                                    "ogretmenler": [t.text for t in a.findall("Teacher")],
                                    "siniflar": [s.text for s in a.findall("Students")]}
            for a in kok.findall("Activities_List/Activity")}


def min_gun_secici(secici: Callable[[list[dict]], bool], agirlik: float | None) -> Callable[[ET.Element], int]:
    """'Farklı günlerde' kısıtlarından secici(etkinlik bilgileri) True olanları gevşetir.
    agirlik None -> kısıt kapatılır; sayı -> ağırlık bu değere indirilir."""
    def f(kok):
        bilgi = _etkinlik_bilgisi(kok)
        n = 0
        for k in _kisitlar(kok, "ConstraintMinDaysBetweenActivities"):
            es = [bilgi[int(x.text)] for x in k.findall("Activity_Id") if int(x.text) in bilgi]
            if es and secici(es):
                _pasif(k) if agirlik is None else _set(k, "Weight_Percentage", f"{agirlik:g}")
                n += 1
        return n
    return f


def ucuncu_tur_varyantlar(takilan_siniflar: list[str], takilan_ogretmenler: list[str]) -> list[Varyant]:
    tde = "TÜRK DİLİ VE EDEBİYATI"
    sinif = lambda es: any(s in takilan_siniflar for e in es for s in e["siniflar"])
    ogretmen = lambda es: any(t in takilan_ogretmenler for e in es for t in e["ogretmenler"])
    return [
        Varyant("V0-baz", "Değişiklik yok (yeni nöbet listesi)", lambda kok: 0),
        Varyant("F1-tde-takilan-kapali", "TDE farklı gün kısıtı kapalı: takılan sınıf/öğretmenlerde",
                min_gun_secici(lambda es: es[0]["ders"] == tde and (sinif(es) or ogretmen(es)), None)),
        Varyant("F2-tde-tumu-50", "TDE farklı gün kısıtı %95 → %50 (tüm TDE)",
                min_gun_secici(lambda es: es[0]["ders"] == tde, 50)),
        Varyant("F3-tde-tumu-kapali", "TDE farklı gün kısıtı kapalı (tüm TDE)",
                min_gun_secici(lambda es: es[0]["ders"] == tde, None)),
        Varyant("F4-takilan-sinif-50", "Takılan sınıfların tüm bölünmüş dersleri %95 → %50",
                min_gun_secici(sinif, 50)),
        Varyant("F5-takilan-sinif-kapali", "Takılan sınıfların tüm bölünmüş derslerinde kısıt kapalı",
                min_gun_secici(sinif, None)),
        Varyant("F6-tumu-50", "Tüm farklı gün kısıtları %95 → %50", min_gun_secici(lambda es: True, 50)),
        Varyant("F7-tumu-kapali", "Tüm farklı gün kısıtları kapalı", min_gun_secici(lambda es: True, None)),
    ]
