"""
Çalışmayı FET girdisine çevirir.

Çıktı dizini:
  <ad>.fet          kaynak .fet (Okul Yönetim dışa aktarımıyla aynı yapı; etkinlik açıklaması boş)
  kurallar.json     mevcut hazırlama hattının yapılandırması (nöbet, Cuma namazı, günlük yük, boşluk, öğle)
  NobetciListesi.xlsx
  etkinlikler.json  FET etkinlik id -> (atama id'leri, parça no): sonuç içe alma ve kilitleme için

Öğretmen başına tek "uygun olmadığı zamanlar" kısıtı yazılır; Cuma namazı hazırlamada aynı kısıta eklenir.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from timetableprogram.timetable.nobet import NobetGorevi as NG
from timetableprogram.timetable.nobet_dagitim import excel_yaz

from ..models import Calisma, DersAtama

FET_SURUMU = "7.0.8"


def dosya_adi(calisma: Calisma) -> str:
    """Çalışma adından güvenli .fet kök adı."""
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ad = re.sub(r"[^A-Za-z0-9]+", "_", calisma.ad.translate(tr)).strip("_").lower()
    return f"program_{ad or calisma.pk}"[:60]


@dataclass
class DisaAktarim:
    dizin: Path
    fet: Path
    kurallar: Path
    etkinlikler: dict[int, dict] = field(default_factory=dict)
    uyarilar: list[str] = field(default_factory=list)


def _alt(e: ET.Element, etiket: str, metin: str = "") -> ET.Element:
    x = ET.SubElement(e, etiket)
    x.text = metin
    return x


def _ad_eleman(ust: ET.Element, etiket: str, ad: str, **ek) -> ET.Element:
    e = ET.SubElement(ust, etiket)
    _alt(e, "Name", ad)
    _alt(e, "Long_Name")
    for k, v in ek.items():
        _alt(e, k, v)
    return e


def _kisit(liste: ET.Element, tag: str, agirlik: float, alanlar: list[tuple[str, str]], yorum: str = "",
           aktif: bool = True) -> ET.Element:
    k = ET.SubElement(liste, tag)
    _alt(k, "Weight_Percentage", f"{agirlik:g}")
    for a, v in alanlar:
        _alt(k, a, v)
    _alt(k, "Active", "true" if aktif else "false")
    _alt(k, "Comments", yorum)
    return k


def _kapali_ekle(k: ET.Element, kapali: dict, calisma: Calisma) -> None:
    """Number_of_Not_Available_Times'tan sonra Not_Available_Time öğeleri (gün sırasıyla)."""
    zamanlar = [(g, calisma.saat_adi(int(s))) for g in calisma.gunler for s in sorted(kapali.get(g, []))]
    konum = list(k).index(k.find("Number_of_Not_Available_Times")) + 1
    for i, (g, h) in enumerate(zamanlar):
        na = ET.Element("Not_Available_Time")
        _alt(na, "Day", g)
        _alt(na, "Hour", h)
        k.insert(konum + i, na)
    k.find("Number_of_Not_Available_Times").text = str(len(zamanlar))


def etkinlik_plani(calisma: Calisma) -> list[dict]:
    """Atamalardan FET etkinlik grupları: [{ogretmenler, ders, sube, parcalar, atamalar, derslik}].
    Ortak derslerde aynı ders+şubenin atamaları tek etkinlikte birleşir. Branş dersliği olan öğretmenlerin
    (Müzik → MZ-N, Görsel Sanatlar → GS-N) etkinliklerinde derslik branştan türetilir (services/derslik.py)."""
    from .derslik import DerslikCozucu
    cozucu = DerslikCozucu(calisma)
    atamalar = list(calisma.atamalar.select_related("ogretmen", "ogretmen__derslik", "ders", "sube", "derslik",
                                                    "ders__derslik")
                    .order_by("ogretmen__ad", "ders__ad", "sube__duzey", "sube__ad", "id"))
    gruplar: list[dict] = []
    ortak: dict[tuple, dict] = {}
    for a in atamalar:
        if a.ders.ortak and a.sube_id:
            g = ortak.get((a.ders_id, a.sube_id))
            if g:
                g["ogretmenler"].append(a.ogretmen.ad)
                g["_ogr"].append(a.ogretmen)
                g["atamalar"].append(a.id)
                if a.parcalar != g["parcalar"]:
                    g["uyumsuz"] = True
                continue
        g = {"ogretmenler": [a.ogretmen.ad], "ders": a.ders.ad, "sube": a.sube.ad if a.sube else "",
             "parcalar": a.parcalar, "atamalar": [a.id],
             "derslik": a.etkin_derslik.ad if a.etkin_derslik else "",
             "_ogr": [a.ogretmen], "_brans_odasi": bool(a.sube_id)}
        gruplar.append(g)
        if a.ders.ortak and a.sube_id:
            ortak[(a.ders_id, a.sube_id)] = g
    for g in gruplar:
        ogr = g.pop("_ogr")
        if g.pop("_brans_odasi"):
            kumeler = cozucu.kumeler(ogr)
            if kumeler:
                g["derslik"] = cozucu.ad(kumeler)
    return gruplar


def disa_aktar(calisma: Calisma, dizin: str | Path, ad: str | None = None) -> DisaAktarim:
    dizin = Path(dizin)
    dizin.mkdir(parents=True, exist_ok=True)
    ad = ad or dosya_adi(calisma)
    kok = ET.Element("fet", version=FET_SURUMU)
    _alt(kok, "Mode", "Official")
    _alt(kok, "Institution_Name", calisma.kurum_adi)
    _alt(kok, "Comments", f"timetablekopru: {calisma.ad} ({calisma.egitim_yili} {calisma.donem})")

    dl = _alt(kok, "Days_List")
    _alt(dl, "Number_of_Days", str(len(calisma.gunler)))
    for g in calisma.gunler:
        _ad_eleman(dl, "Day", g)
    hl = _alt(kok, "Hours_List")
    _alt(hl, "Number_of_Hours", str(len(calisma.saatler)))
    for h in calisma.saatler:
        _ad_eleman(hl, "Hour", h)

    dersler = list(calisma.dersler.all())
    sl = _alt(kok, "Subjects_List")
    for d in dersler:
        _ad_eleman(sl, "Subject", d.ad, Code="", Comments="")
    _alt(kok, "Activity_Tags_List")
    tl = _alt(kok, "Teachers_List")
    for o in calisma.ogretmenler.all():
        t = _ad_eleman(tl, "Teacher", o.ad, Code=o.kisa_ad, Target_Number_of_Hours="0")
        _alt(t, "Qualified_Subjects")
        _alt(t, "Comments")

    stl = _alt(kok, "Students_List")
    yillar: dict[str, list] = defaultdict(list)
    for s in calisma.subeler.all():
        yillar[s.yil_adi or f"{s.duzey}. Sınıf"].append(s)
    for yil, subeler in yillar.items():
        y = _ad_eleman(stl, "Year", yil, Code="", Number_of_Students="0", Comments="",
                       Number_of_Categories="0", First_Category_Is_Permanent="false", Separator=" ")
        for s in subeler:
            _ad_eleman(y, "Group", s.ad, Code="", Number_of_Students="0", Comments="")

    plan = etkinlik_plani(calisma)
    al = _alt(kok, "Activities_List")
    etkinlikler: dict[int, dict] = {}
    oda_kisitlari: list[tuple[int, str]] = []
    min_gun_gruplari: list[list[int]] = []
    tekil_id: dict[tuple, int] = {}      # (ilk öğretmen, ders, şube, 1 saatlik parça sırası) -> etkinlik id
    uyarilar = []
    no = 0
    for g in plan:
        if g.get("uyumsuz"):
            uyarilar.append(f"Ortak ders {g['ders']} / {g['sube']}: öğretmenlerin saat/blok yapısı farklı; "
                            f"ilk atamanınki ({'+'.join(map(str, g['parcalar']))}) kullanıldı.")
        ilk_id = no + 1
        idler = []
        tekil_sira = 0
        for i, sure in enumerate(g["parcalar"]):
            no += 1
            idler.append(no)
            if sure == 1 and g["sube"]:
                tekil_id[(g["ogretmenler"][0], g["ders"], g["sube"], tekil_sira)] = no
                tekil_sira += 1
            a = ET.SubElement(al, "Activity")
            for t in g["ogretmenler"]:
                _alt(a, "Teacher", t)
            _alt(a, "Subject", g["ders"])
            if g["sube"]:
                _alt(a, "Students", g["sube"])
            _alt(a, "Duration", str(sure))
            _alt(a, "Total_Duration", str(sum(g["parcalar"])))
            _alt(a, "Id", str(no))
            _alt(a, "Activity_Group_Id", str(ilk_id if len(g["parcalar"]) > 1 else 0))
            _alt(a, "Active", "true")
            # okul-kopru yorumu yazılmaz: her etkinlik tek şube + tek ders olduğundan Okul Yönetim (fet_kopru)
            # satırları Teacher × Students × Subject'ten birebir kurar; yorum yalnız FET'te elle değişiklikte eskirdi.
            _alt(a, "Comments", "")
            etkinlikler[no] = {"atamalar": g["atamalar"], "parca": i, "ogretmenler": g["ogretmenler"],
                               "ders": g["ders"], "sube": g["sube"], "sure": sure}
            if g["derslik"]:
                oda_kisitlari.append((no, g["derslik"]))
        if len(idler) > 1:
            min_gun_gruplari.append(idler)

    _alt(kok, "Buildings_List")
    rl = _alt(kok, "Rooms_List")
    for r in calisma.derslikler.all():
        e = _ad_eleman(rl, "Room", r.ad, Code="", Building="", Capacity=str(r.kapasite),
                       Virtual="true" if r.sanal else "false")
        if r.sanal:
            _alt(e, "Number_of_Sets_of_Real_Rooms", str(len(r.gercek_kumeler)))
            for kume in r.gercek_kumeler:
                s = _alt(e, "Set_of_Real_Rooms")
                _alt(s, "Number_of_Real_Rooms", str(len(kume)))
                for x in kume:
                    _alt(s, "Real_Room", x)
        _alt(e, "Comments", r.aciklama)

    zl = _alt(kok, "Time_Constraints_List")
    _kisit(zl, "ConstraintBasicCompulsoryTime", 100, [])
    ogretmen_adlari = [o.ad for o in calisma.ogretmenler.all()]
    idareciler = {o.ad for o in calisma.ogretmenler.all() if o.gorev in o.IDARECI_GOREVLER}
    sube_adlari = [s.ad for s in calisma.subeler.all()]
    kapali_ogr: dict[str, dict] = {}
    for k in calisma.kisitlar.filter(aktif=True):
        kp = k.kapsam or {}
        if k.tur == "ogretmen_uygun_degil" and kp.get("ogretmen") in ogretmen_adlari:
            hedef = kapali_ogr.setdefault(kp["ogretmen"], {})
            for gun, s in (kp.get("kapali") or {}).items():
                hedef[gun] = sorted(set(hedef.get(gun, [])) | {int(x) for x in s})
        elif k.tur in ("ogretmen_max_gun", "ogretmen_min_gun"):
            mx = k.tur == "ogretmen_max_gun"
            alan = "Max_Days_Per_Week" if mx else "Minimum_Days_Per_Week"
            if kp.get("ogretmenler") == "tumu":
                _kisit(zl, "ConstraintTeachersMaxDaysPerWeek" if mx else "ConstraintTeachersMinDaysPerWeek",
                       k.agirlik, [(alan, str(kp["deger"]))], k.aciklama)
            else:
                for t in kp.get("ogretmenler") or []:
                    if t in ogretmen_adlari:
                        _kisit(zl, "ConstraintTeacherMaxDaysPerWeek" if mx else "ConstraintTeacherMinDaysPerWeek",
                               k.agirlik, [("Teacher", t), (alan, str(kp["deger"]))], k.aciklama)
        elif k.tur == "ogretmen_min_saat":
            bos = "true" if kp.get("bos_gun_serbest", True) else "false"
            # idareciler (müdür, müdür yardımcısı) her zaman muaf
            haric = set(kp.get("haric") or []) | idareciler
            kim = kp.get("ogretmenler")
            if kim == "tumu" and not haric:
                _kisit(zl, "ConstraintTeachersMinHoursDaily", k.agirlik,
                       [("Minimum_Hours_Daily", str(kp["deger"])), ("Allow_Empty_Days", bos)], k.aciklama)
            else:
                # Genel kısıt öğretmene özel kısıtla gevşetilemez: hariç tutulan varsa her öğretmene ayrı kısıt
                for t in (ogretmen_adlari if kim == "tumu" else kim or []):
                    if t in haric or t not in ogretmen_adlari:
                        continue
                    _kisit(zl, "ConstraintTeacherMinHoursDaily", k.agirlik,
                           [("Teacher", t), ("Minimum_Hours_Daily", str(kp["deger"])), ("Allow_Empty_Days", bos)],
                           k.aciklama)
        elif k.tur == "sube_max_bosluk":
            if kp.get("subeler") == "tumu":
                _kisit(zl, "ConstraintStudentsMaxGapsPerWeek", k.agirlik, [("Max_Gaps", str(kp["deger"]))], k.aciklama)
            else:
                for s in kp.get("subeler") or []:
                    if s in sube_adlari:
                        _kisit(zl, "ConstraintStudentsSetMaxGapsPerWeek", k.agirlik,
                               [("Max_Gaps", str(kp["deger"])), ("Students", s)], k.aciklama)
        elif k.tur == "sube_uygun_degil" and kp.get("sube") in sube_adlari:
            e = _kisit(zl, "ConstraintStudentsSetNotAvailableTimes", 100,
                       [("Students", kp["sube"]), ("Number_of_Not_Available_Times", "0")], k.aciklama)
            _kapali_ekle(e, kp.get("kapali") or {}, calisma)
        elif k.tur == "ders_ayni_gun":
            for idler in min_gun_gruplari:
                _kisit(zl, "ConstraintMinDaysBetweenActivities", k.agirlik,
                       [("Consecutive_If_Same_Day", "true" if kp.get("ardisik", True) else "false"),
                        ("Number_of_Activities", str(len(idler)))] + [("Activity_Id", str(i)) for i in idler]
                       + [("MinDays", str(kp.get("min_gun", 1)))])
        elif k.tur == "ogretmen_gelmeli_gun":
            # öğretmenin o gün en az 1 dersi olsun: tüm etkinlikleri, seçim = günün bütün saatleri
            from timetableprogram.timetable.dogrulama import GELMELI_ONEKI
            from .kisitlar import ogretmen_kapali
            tum_kisitlar = list(calisma.kisitlar.all())
            for t, gunler_ in (kp.get("gunler") or {}).items():
                idler = [i for i, x in etkinlikler.items() if t in x["ogretmenler"]]
                if t not in ogretmen_adlari or not idler:
                    uyarilar.append(f"Boş gün olamaz: {t} için etkinlik yok; kısıt yazılmadı.")
                    continue
                kapali = ogretmen_kapali(tum_kisitlar, t)
                for g in gunler_:
                    if g not in calisma.gunler:
                        continue
                    if len(kapali.get(g, set())) >= len(calisma.saatler):
                        uyarilar.append(f"Boş gün olamaz: {t} {g} günü tümüyle kapalı; kısıt yazılmadı.")
                        continue
                    e = _kisit(zl, "ConstraintActivitiesOccupyMinTimeSlotsFromSelection", k.agirlik,
                               [("Number_of_Activities", str(len(idler)))] + [("Activity_Id", str(i)) for i in idler]
                               + [("Number_of_Selected_Time_Slots", str(len(calisma.saatler)))],
                               f"{GELMELI_ONEKI}{t} {g}")
                    konum = list(e).index(e.find("Number_of_Selected_Time_Slots")) + 1
                    for j, h in enumerate(calisma.saatler):
                        ts = ET.Element("Selected_Time_Slot")
                        _alt(ts, "Selected_Day", g)
                        _alt(ts, "Selected_Hour", h)
                        e.insert(konum + j, ts)
                    na_ = ET.Element("Min_Number_of_Occupied_Time_Slots")
                    na_.text = "1"
                    e.insert(konum + len(calisma.saatler), na_)
        elif k.tur == "tekil_ardisik":
            # iki tekil ders aynı gün art arda (sıra serbest): FET için tek 2 saatlik blok gibi
            ids = []
            for x in (kp.get("a") or {}, kp.get("b") or {}):
                ids.append(tekil_id.get((x.get("ogretmen"), x.get("ders"), x.get("sube"), int(x.get("sira", 0)))))
            if None in ids or ids[0] == ids[1]:
                uyarilar.append(f"Tekil çift bulunamadı (atama değişmiş olabilir): {kp.get('a')} + {kp.get('b')}")
                continue
            _kisit(zl, "ConstraintTwoActivitiesGrouped", k.agirlik,
                   [("First_Activity_Id", str(ids[0])), ("Second_Activity_Id", str(ids[1]))], k.aciklama)
    for t in ogretmen_adlari:
        kapali = kapali_ogr.get(t)
        if kapali and any(kapali.values()):
            e = _kisit(zl, "ConstraintTeacherNotAvailableTimes", 100,
                       [("Teacher", t), ("Number_of_Not_Available_Times", "0")])
            _kapali_ekle(e, kapali, calisma)

    ml = _alt(kok, "Space_Constraints_List")
    _kisit(ml, "ConstraintBasicCompulsorySpace", 100, [])
    for i, oda in oda_kisitlari:
        _kisit(ml, "ConstraintActivityPreferredRoom", 100,
               [("Activity_Id", str(i)), ("Room", oda), ("Permanently_Locked", "false")])
    derslik_adlari = {r.ad for r in calisma.derslikler.all()}
    for k in calisma.kisitlar.filter(aktif=True, tur="derslik_uygun_degil"):
        if (k.kapsam or {}).get("derslik") in derslik_adlari:
            e = _kisit(ml, "ConstraintRoomNotAvailableTimes", 100,
                       [("Room", k.kapsam["derslik"]), ("Number_of_Not_Available_Times", "0")], k.aciklama)
            _kapali_ekle(e, k.kapsam.get("kapali") or {}, calisma)
    _alt(kok, "Timetable_Generation_Options_List")

    agac = ET.ElementTree(kok)
    ET.indent(agac, space="  ")
    fet = dizin / f"{ad}.fet"
    agac.write(fet, encoding="UTF-8", xml_declaration=True)

    yap, nobet = kurallar_kur(calisma, fet.name)
    if nobet:
        excel_yaz(nobet, dizin / "NobetciListesi.xlsx")
    kurallar = dizin / "kurallar.json"
    kurallar.write_text(json.dumps(yap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dizin / "etkinlikler.json").write_text(json.dumps(etkinlikler, ensure_ascii=False), encoding="utf-8")
    return DisaAktarim(dizin=dizin, fet=fet, kurallar=kurallar, etkinlikler=etkinlikler, uyarilar=uyarilar)


def kurallar_kur(calisma: Calisma, kaynak: str) -> tuple[dict, list[NG]]:
    """Hazırlama hattı (timetable/hazirla.py) yapılandırması + nöbet listesi."""
    yap: dict = {"_aciklama": f"timetablekopru: '{calisma.ad}' çalışmasından üretildi. Elle düzenlemeyin.", "kaynak": kaynak}
    genel: dict = {}
    aktif = {k.tur: k for k in calisma.kisitlar.filter(aktif=True).order_by("id")}
    b = aktif.get("ogretmen_max_bosluk")
    if b:
        genel["bos_saat_haftalik"] = {"en_fazla": int(b.kapsam.get("deger", 4)), "agirlik": b.agirlik,
                                      "nobetci_ek": int(b.kapsam.get("nobetci_ek", 0) or 0),
                                      "istisnalar": b.kapsam.get("istisnalar") or {}}
    bg = aktif.get("ogretmen_max_bosluk_gunluk")
    if bg:
        genel["bos_saat_gunluk"] = {"en_fazla": int(bg.kapsam.get("deger", 2)), "agirlik": bg.agirlik,
                                    "istisnalar": bg.kapsam.get("istisnalar") or {}}
    o = aktif.get("ogle_arasi")
    if o:
        genel["ogle_arasi"] = {"sonra": int(o.kapsam.get("sonra", 6)), "agirlik": int(o.kapsam.get("agirlik", 300))}
    if genel:
        yap["genel"] = genel

    nobet: list[NG] = []
    na = getattr(calisma, "nobet_ayari", None)
    gorevler = list(calisma.nobet_gorevleri.select_related("ogretmen"))
    if na and na.aktif and gorevler:
        nobet = [NG(gun=n.gun, ogretmen=n.ogretmen.ad, yer=n.yer) for n in gorevler]
        yap["nobet"] = {"dosya": "NobetciListesi.xlsx", "min_ders": na.min_ders, "max_ders": na.max_ders,
                        "en_az_bos": na.en_az_bos, "en_az_bos_saat": na.en_az_bos_saat or {},
                        "en_az_bos_gun_saat": na.en_az_bos_gun_saat or {},
                        "yasak_gunler": na.yasak_gunler or {}, "istisnalar": na.istisnalar or {},
                        "namaza_gidene_cuma_yok": na.namaz_cuma_kesin,
                        "namaz_cuma_yumusak": na.namaz_cuma == "yumusak"}

    m = aktif.get("ogretmen_max_saat")
    if m:
        yap["gunluk_yuk"] = {"en_fazla": int(m.kapsam.get("deger", 8)), "dengeli": bool(m.kapsam.get("dengeli")),
                             "istisnalar": m.kapsam.get("istisnalar") or {}}

    ca = getattr(calisma, "cuma_ayari", None)
    if ca and ca.aktif and ca.kapali_saatler:
        kisiler = sorted(p.ad for p in ca.personel.all())
        if kisiler:
            yap["cuma_namazi"] = {"gun": ca.gun, "saatler": [int(x) for x in ca.kapali_saatler], "ogretmenler": kisiler}
    return yap, nobet


def atama_etkinlik_sayisi(a: DersAtama) -> int:
    return len(a.parcalar)
