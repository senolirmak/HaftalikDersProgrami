"""
Üretilen programın FET'ten bağımsız denetimi.

FET'in sonucuna körü körüne güvenmemek için, .fet verisindeki kuralları yerleşimlere karşı
yeniden kontrol eder. Zorunlu kural ihlalleri HATA, yumuşak (ağırlık < 100) olanlar BİLGİ.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .nobet import NobetGorevi
from .nobet_dagitim import musait_olmayanlar
from .veri import TimetableVeri


@dataclass
class Denetim:
    hatalar: list[str] = field(default_factory=list)
    bilgiler: list[str] = field(default_factory=list)
    ozet: dict[str, str] = field(default_factory=dict)


def yerlesim_oku(xml_yolu: str | Path) -> dict[int, tuple[str, str, list[str]]]:
    """activities.xml -> {id: (gün, saat, gerçek derslikler)}"""
    sonuc = {}
    for a in ET.parse(xml_yolu).getroot().findall("Activity"):
        gercek = [r.text for r in a.findall("Real_Room") if r.text]
        oda = (a.findtext("Room") or "").strip()
        sonuc[int(a.findtext("Id"))] = ((a.findtext("Day") or "").strip(), (a.findtext("Hour") or "").strip(),
                                        gercek or ([oda] if oda else []))
    return sonuc


GELMELI_ONEKI = "timetablekopru: boş gün olamaz: "    # yorum: "<önek><ÖĞRETMEN> <Gün>"


def secim_alt_sinirlari(veri: TimetableVeri) -> list[tuple[list[int], set[tuple[str, str]], int, float, str]]:
    """Nöbet dışındaki aktif ConstraintActivitiesOccupyMinTimeSlotsFromSelection kısıtları (ör. 'boş gün olamaz'):
    [(etkinlik id'leri, seçili (gün, saat adı) kümesi, en az dolu slot, ağırlık, yorum)]. Nöbet olanlar nöbet
    parametreleriyle ayrıca denetlenir."""
    from .donusum import yorum_metni
    from .nobet import NOBET_ETIKETI
    out = []
    for k in veri.kisitlar("ConstraintActivitiesOccupyMinTimeSlotsFromSelection"):
        y = yorum_metni(k.eleman)
        if y.startswith(NOBET_ETIKETI + ":"):
            continue
        ids = [int(x.text) for x in k.eleman.findall("Activity_Id") if (x.text or "").strip()]
        slot = {(ts.findtext("Selected_Day", "").strip(), ts.findtext("Selected_Hour", "").strip())
                for ts in k.eleman.findall("Selected_Time_Slot")}
        out.append((ids, slot, int(k.deger("Min_Number_of_Occupied_Time_Slots", "0") or 0), k.agirlik, y))
    return out


def denetle(veri: TimetableVeri, yer: dict, nobet: list[NobetGorevi] | None = None,
            min_ders: int = 3, max_ders: int = 4, en_az_bos: int = 4,
            saat_bazli_bos: dict[int, int] | None = None, ogle_sonra: int | None = None) -> Denetim:
    d = Denetim()
    H = {h: i for i, h in enumerate(veri.saatler)}
    n_saat = len(veri.saatler)
    na = musait_olmayanlar(veri)

    sinif_slot: dict[str, dict] = defaultdict(dict)
    ogr_slot: dict[str, dict] = defaultdict(dict)
    oda_slot: dict[str, dict] = defaultdict(dict)
    yerlesmeyen = 0
    for e in veri.aktif_etkinlikler:
        g, h, odalar = yer.get(e.id, ("", "", []))
        if not g:
            yerlesmeyen += 1
            d.hatalar.append(f"Yerleşmemiş: {e.kisa()}")
            continue
        bas = H[h]
        if bas + e.sure > n_saat:
            d.hatalar.append(f"Gün dışına taşıyor: {e.kisa()} {g} {h}")
        for k in range(e.sure):
            slot = (g, bas + k)
            for s in {c for ad in e.ogrenciler for c in veri.ogrenci_siniflari(ad)}:
                if slot in sinif_slot[s]:
                    d.hatalar.append(f"Sınıf çakışması {s} {g} {bas + k + 1}: #{e.id} ve #{sinif_slot[s][slot]}")
                sinif_slot[s][slot] = e.id
            for t in e.ogretmenler:
                if slot in ogr_slot[t]:
                    d.hatalar.append(f"Öğretmen çakışması {t} {g} {bas + k + 1}: #{e.id} ve #{ogr_slot[t][slot]}")
                ogr_slot[t][slot] = e.id
                if (g, veri.saatler[bas + k]) in na[t]:
                    d.hatalar.append(f"Kapalı saatte ders: {t} {g} {bas + k + 1} (#{e.id})")
            for r in odalar:
                if slot in oda_slot[r]:
                    d.hatalar.append(f"Derslik çakışması {r} {g} {bas + k + 1}: #{e.id} ve #{oda_slot[r][slot]}")
                oda_slot[r][slot] = e.id
    d.ozet["Yerleşen"] = f"{len(veri.aktif_etkinlikler) - yerlesmeyen}/{len(veri.aktif_etkinlikler)}"

    # Sınıflar dolu mu (boş saat)
    bos_sinif = {s: veri.slot_sayisi - len(sl) for s, sl in sinif_slot.items() if len(sl) < veri.slot_sayisi}
    d.ozet["Boş saati olan sınıf"] = str(len(bos_sinif)) + (f" {bos_sinif}" if bos_sinif else "")

    # Derslik tercihleri
    sanal = {r.findtext("Name"): [[x.text for x in s.findall("Real_Room")] for s in r.findall("Set_of_Real_Rooms")]
             for r in veri.kok.findall("Rooms_List/Room") if r.findtext("Virtual") == "true"}
    for k in veri.kisitlar("ConstraintActivityPreferredRoom"):
        id_, oda = int(k.deger("Activity_Id")), k.deger("Room")
        gercek = yer.get(id_, ("", "", []))[2]
        if oda in sanal:
            if len(gercek) != len(sanal[oda]) or not all(any(r in kume for r in gercek) for kume in sanal[oda]):
                d.hatalar.append(f"Derslik kuralı: #{id_} {oda} için {gercek}")
        elif gercek != [oda]:
            d.hatalar.append(f"Derslik kuralı: #{id_} {oda} yerine {gercek}")

    # Öğretmen gün / boşluk kısıtları
    def gunler(t):
        return {g for (g, _) in ogr_slot[t]}

    def bosluk(t):
        top = 0
        for g in veri.gunler:
            saatler = sorted(i for (gg, i) in ogr_slot[t] if gg == g)
            if saatler:
                top += sum(1 for i in range(saatler[0], saatler[-1] + 1)
                           if (g, i) not in ogr_slot[t] and (g, veri.saatler[i]) not in na[t])
        return top

    for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek"):
        t, n = k.deger("Teacher"), int(k.deger("Minimum_Days_Per_Week"))
        if k.agirlik >= 100 and len(gunler(t)) < n:
            d.hatalar.append(f"{t}: {len(gunler(t))} gün < en az {n}")
    for k in veri.kisitlar("ConstraintTeacherMaxDaysPerWeek"):
        t, n = k.deger("Teacher"), int(k.deger("Max_Days_Per_Week"))
        if k.agirlik >= 100 and len(gunler(t)) > n:
            d.hatalar.append(f"{t}: {len(gunler(t))} gün > en fazla {n}")
    gunluk = {t: [sum(1 for (g, _) in ogr_slot[t] if g == gun) for gun in veri.gunler] for t in ogr_slot}
    for k in veri.kisitlar("ConstraintTeacherMaxHoursDaily"):
        t, n = k.deger("Teacher_Name"), int(k.deger("Maximum_Hours_Daily"))
        asim = [(g, x) for g, x in zip(veri.gunler, gunluk.get(t, [])) if x > n]
        if asim:
            msg = f"{t}: günde en fazla {n} aşıldı: " + ", ".join(f"{g} {x}" for g, x in asim)
            (d.hatalar if k.agirlik >= 100 else d.bilgiler).append(msg + ("" if k.agirlik >= 100 else f" (esnek %{k.agirlik:g})"))
    # günlük en az ders: genel kısıt herkese, özel kısıt öğretmene (ikisi birlikte geçerli; %100 olanlar hata)
    min_kurallari = [(None, k) for k in veri.kisitlar("ConstraintTeachersMinHoursDaily")] + \
                    [(k.deger("Teacher"), k) for k in veri.kisitlar("ConstraintTeacherMinHoursDaily")]
    for kim, k in min_kurallari:
        n, bos_izin = int(k.deger("Minimum_Hours_Daily")), k.deger("Allow_Empty_Days") != "false"
        for t in ([kim] if kim else sorted(gunluk)):
            az = [(g, x) for g, x in zip(veri.gunler, gunluk.get(t, [0] * len(veri.gunler))) if x < n and (x or not bos_izin)]
            if az:
                msg = f"{t}: günde en az {n} ders olmalı: " + ", ".join(f"{g} {x}" for g, x in az)
                (d.hatalar if k.agirlik >= 100 else d.bilgiler).append(
                    msg + ("" if k.agirlik >= 100 else f" (esnek %{k.agirlik:g})"))
    yogun = sorted(max(v) for v in gunluk.values())
    d.ozet["En yoğun gün (öğretmen)"] = (f"en fazla {yogun[-1]} saat; 7+ saatlik günü olan "
                                         f"{sum(1 for x in yogun if x >= 7)} öğretmen") if yogun else "-"
    farklar = [max(v) - min(x for x in v if x) for v in gunluk.values() if any(v)]
    d.ozet["Günlük dağılım farkı (ort.)"] = f"{sum(farklar) / len(farklar):.2f} saat (en yoğun − en hafif çalışılan gün)"
    for k in veri.kisitlar("ConstraintTeachersMaxGapsPerWeek"):
        n = int(k.deger("Max_Gaps"))
        asanlar = {t: bosluk(t) for t in ogr_slot if bosluk(t) > n}
        if k.agirlik >= 100 and asanlar:
            d.hatalar.append(f"Haftalık boşluk > {n}: {asanlar}")
        d.ozet["Öğretmen boşluk (en fazla)"] = str(max((bosluk(t) for t in ogr_slot), default=0)) + f" / sınır {n}"
    ozel = [(k.deger("Teacher_Name"), int(k.deger("Max_Gaps")), k.agirlik)
            for k in veri.kisitlar("ConstraintTeacherMaxGapsPerWeek")]
    for t, n, agirlik in ozel:
        if t in ogr_slot and bosluk(t) > n:
            msg = f"{t}: haftalık boşluk {bosluk(t)} > {n}"
            (d.hatalar if agirlik >= 100 else d.bilgiler).append(msg + ("" if agirlik >= 100 else f" (esnek %{agirlik:g})"))
    if ozel and "Öğretmen boşluk (en fazla)" not in d.ozet:
        d.ozet["Öğretmen boşluk (en fazla)"] = (str(max((bosluk(t) for t in ogr_slot), default=0))
                                               + f" / öğretmen bazlı sınır {min(n for _, n, _ in ozel)}–{max(n for _, n, _ in ozel)}")
    def gunluk_bosluk(t):
        out = {}
        for g in veri.gunler:
            saatler = sorted(i for (gg, i) in ogr_slot[t] if gg == g)
            if saatler:
                out[g] = sum(1 for i in range(saatler[0], saatler[-1] + 1)
                             if (g, i) not in ogr_slot[t] and (g, veri.saatler[i]) not in na[t])
        return out

    gunluk_sinir = {}
    for k in veri.kisitlar("ConstraintTeachersMaxGapsPerDay"):
        for t in ogr_slot:
            gunluk_sinir[t] = (int(k.deger("Max_Gaps")), k.agirlik)
    for k in veri.kisitlar("ConstraintTeacherMaxGapsPerDay"):
        t = k.deger("Teacher_Name")
        n = int(k.deger("Max_Gaps"))
        if t not in gunluk_sinir or n < gunluk_sinir[t][0]:
            gunluk_sinir[t] = (n, k.agirlik)
    for t, (n, agirlik) in sorted(gunluk_sinir.items()):
        asim = [(g, x) for g, x in gunluk_bosluk(t).items() if x > n]
        if asim:
            msg = f"{t}: günlük boşluk > {n}: " + ", ".join(f"{g} {x}" for g, x in asim)
            (d.hatalar if agirlik >= 100 else d.bilgiler).append(msg + ("" if agirlik >= 100 else f" (esnek %{agirlik:g})"))
    if gunluk_sinir:
        d.ozet["Öğretmen günlük boşluk (en fazla)"] = (
            str(max((max(gunluk_bosluk(t).values(), default=0) for t in ogr_slot), default=0))
            + f" / sınır {min(n for n, _ in gunluk_sinir.values())}")
    for k in veri.kisitlar("ConstraintTeacherIntervalMaxDaysPerWeek"):
        t, bas, n = k.deger("Teacher_Name"), H[k.deger("Interval_Start_Hour")], int(k.deger("Max_Days_Per_Week"))
        g_say = len({g for (g, i) in ogr_slot[t] if i >= bas})
        if g_say > n:
            d.hatalar.append(f"{t}: {k.deger('Interval_Start_Hour')} sonrası {g_say} gün > {n}")

    # İki etkinlik aynı gün art arda, sıra serbest (tekil ders çiftleri)
    for k in veri.kisitlar("ConstraintTwoActivitiesGrouped"):
        i1, i2 = int(k.deger("First_Activity_Id")), int(k.deger("Second_Activity_Id"))
        e1, e2 = veri.etkinlik(i1), veri.etkinlik(i2)
        y1, y2 = yer.get(i1, ("", "", [])), yer.get(i2, ("", "", []))
        if not (e1 and e2 and y1[0] and y2[0]) or y1[1] not in H or y2[1] not in H:
            continue
        b1, b2 = H[y1[1]], H[y2[1]]
        if y1[0] != y2[0] or not (b1 + e1.sure == b2 or b2 + e2.sure == b1):
            msg = (f"Art arda olmalı: #{i1} {e1.ders} ve #{i2} {e2.ders} ({','.join(e1.ogrenciler)}; "
                   f"{y1[0]} {b1 + 1}. / {y2[0]} {b2 + 1}.)")
            (d.hatalar if k.agirlik >= 100 else d.bilgiler).append(msg)

    # Seçili saatlerde en az dolu slot (ör. öğretmenin boş günü olamayacak gün)
    for ids, slot, n, agirlik, y in secim_alt_sinirlari(veri):
        dolu = set()
        for i in ids:
            e, (g, h, _) = veri.etkinlik(i), yer.get(i, ("", "", []))
            if e and g and h in H:
                dolu |= {(g, veri.saatler[H[h] + k]) for k in range(e.sure) if H[h] + k < n_saat}
        if len(dolu & slot) < n:
            ad = y[len(GELMELI_ONEKI):] if y.startswith(GELMELI_ONEKI) else (y or f"{len(ids)} etkinlik")
            msg = (f"Boş gün olamaz: {ad} ({len(dolu & slot)} ders)" if y.startswith(GELMELI_ONEKI)
                   else f"Seçili saatlerde en az {n} dolu slot: {ad} ({len(dolu & slot)})")
            (d.hatalar if agirlik >= 100 else d.bilgiler).append(msg + ("" if agirlik >= 100 else f" (esnek %{agirlik:g})"))

    # 'Farklı günlerde' (yumuşak)
    ihlal = 0
    for k in veri.kisitlar("ConstraintMinDaysBetweenActivities"):
        ids = [int(x.text) for x in k.eleman.findall("Activity_Id")]
        gs = [yer.get(i, ("",))[0] for i in ids]
        if (k.deger("Consecutive_If_Same_Day") or "").strip().lower() == "true":
            # FET 'aynı güne düşerse ardışık olsun'u ağırlıktan bağımsız kesin uygular
            gun_parca = defaultdict(list)
            for i in ids:
                g_, h_, _ = yer.get(i, ("", "", []))
                e_ = veri.etkinlik(i)
                if g_ and e_ and h_ in H:
                    gun_parca[g_].append((H[h_], e_.sure))
            for g_, parcalar in gun_parca.items():
                parcalar.sort()
                if any(b2 != b1 + s1 for (b1, s1), (b2, _) in zip(parcalar, parcalar[1:])):
                    e = veri.etkinlik(ids[0])
                    d.hatalar.append(f"Aynı güne düşen parçalar ardışık değil: {e.ders} {','.join(e.ogrenciler)} ({g_})")
        if len([g for g in gs if g]) != len(set(g for g in gs if g)):
            ihlal += 1
            e = veri.etkinlik(ids[0])
            msg = f"Aynı güne düşen parçalar: {e.ders} {','.join(e.ogrenciler)} ({', '.join(gs)})"
            (d.hatalar if k.agirlik >= 100 else d.bilgiler).append(msg)
    d.ozet["'Farklı günlerde' ihlali"] = str(ihlal)

    # Öğle arasına bitişik pencere (FET kısıtı değil; ölçülür, yumuşak)
    if ogle_sonra:
        from .ogle import ogle_pencereleri
        op = ogle_pencereleri(veri, yer, ogle_sonra, na)
        d.ozet["Öğle penceresi"] = (f"{sum(len(v) for v in op.values())} ({len(op)} öğretmen; "
                                    f"{ogle_sonra}.–{ogle_sonra + 1}. ders arası öğle)")
        for t, lst in sorted(op.items()):
            d.bilgiler.append(f"Öğle penceresi: {t} " + ", ".join(f"{g} {i + 1}." for g, i in lst))

    # Nöbet
    if nobet:
        gun_nobetci: dict[str, list[str]] = defaultdict(list)
        for n in nobet:
            gun_nobetci[n.gun].append(n.ogretmen)
            ders = sum(1 for (g, _) in ogr_slot[n.ogretmen] if g == n.gun)
            if not min_ders <= ders <= max_ders:
                d.hatalar.append(f"Nöbet: {n.ogretmen} {n.gun} {ders} ders (olması gereken {min_ders}-{max_ders})")
        en_kotu = []
        for g, ogretmenler in gun_nobetci.items():
            for i in range(n_saat):
                # kapalı saatteki nöbetçi (ör. Cuma namazında) okulda değildir: boş sayılmaz
                bos = sum(1 for t in ogretmenler if (g, i) not in ogr_slot[t] and (g, veri.saatler[i]) not in na[t])
                esik = (saat_bazli_bos or {}).get((g, i + 1), (saat_bazli_bos or {}).get(i + 1, en_az_bos))
                if bos < esik:
                    d.hatalar.append(f"Nöbet: {g} {i + 1}. saat {bos} boş nöbetçi < {esik}")
                en_kotu.append(bos)
        d.ozet["Boş nöbetçi (en az)"] = str(min(en_kotu, default=0))
    return d
