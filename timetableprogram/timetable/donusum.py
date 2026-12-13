"""
.fet verisi üzerinde dönüşümler. Kaynak dosya değiştirilmez; sonuç yeni dosyaya yazılır.

FET'te kısıtlar birikimlidir: "tüm öğretmenler" kısıtı varken öğretmene özel daha
gevşek bir kısıt eklemek onu gevşetmez. Bu yüzden düşük yüklü öğretmenler için
istisna gerekiyorsa genel kısıtı pasifleştirip öğretmen bazlı kısıtlara dağıtmak gerekir.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .analiz import gun_saat_mumkun_mu
from .veri import TimetableVeri

ETIKET = "timetableokul"
# Proje adı değişmeden önce üretilmiş .fet dosyalarındaki kısıt yorumları bu önekle başlar.
ESKI_ETIKETLER = ("fetokul",)


def yorum_metni(k: ET.Element) -> str:
    """Kısıtın Comments metni; eski önekler (fetokul:) güncel ETIKET'e çevrilmiş olarak."""
    y = k.findtext("Comments") or ""
    for eski in ESKI_ETIKETLER:
        if y.startswith(eski + ":"):
            return ETIKET + y[len(eski):]
    return y


@dataclass
class DonusumRaporu:
    satirlar: list[str] = field(default_factory=list)

    def ekle(self, s: str):
        self.satirlar.append(s)


def _alt(e: ET.Element, etiket: str, metin: str) -> ET.Element:
    a = ET.SubElement(e, etiket)
    a.text = metin
    return a


def _kisit_ekle(veri: TimetableVeri, tur: str, alanlar: list[tuple[str, str]], yorum: str) -> ET.Element:
    liste = veri.kok.find("Time_Constraints_List")
    k = ET.SubElement(liste, tur)
    _alt(k, "Weight_Percentage", "100")
    for etiket, deger in alanlar:
        _alt(k, etiket, deger)
    _alt(k, "Active", "true")
    _alt(k, "Comments", f"{ETIKET}: {yorum}")
    return k


def gercek_bloklar(veri: TimetableVeri) -> dict[str, list[int]]:
    """Öğrencisi olan (gerçek) etkinliklerin öğretmen başına süre listesi."""
    bloklar: dict[str, list[int]] = {t: [] for t in veri.ogretmenler}
    for e in veri.aktif_etkinlikler:
        if e.ogrenciler:
            for t in e.ogretmenler:
                bloklar.setdefault(t, []).append(e.sure)
    return bloklar


def uygun_gun_saat(bloklar: list[int], G: int | None, H: int | None, gun_sayisi: int,
                   gunluk_kapasite: int, oncelik: str = "gun") -> tuple[int | None, int | None]:
    """Blok yapısıyla sağlanabilen (min gün, min günlük saat) çiftini seçer.

    Önce (G, H) denenir. Olmazsa oncelik="gun" ise gün sayısı korunmaya çalışılır
    (saat düşürülür), oncelik="saat" ise günlük saat korunmaya çalışılır (gün düşürülür).
    """
    G, H = G or 1, H or 1
    adaylar = [(g, h) for g in range(G, 0, -1) for h in range(H, 0, -1)]
    if oncelik == "gun":
        adaylar.sort(key=lambda gh: (-gh[0], -gh[1]))
    else:
        adaylar.sort(key=lambda gh: (-gh[1], -gh[0]))
    for g, h in adaylar:
        if gun_saat_mumkun_mu(bloklar, g, h, gun_sayisi, gunluk_kapasite) is not False:
            return g, h
    return 1, 1


def yer_tutuculari_kaldir(veri: TimetableVeri, rapor: DonusumRaporu, ders_oneki: str = "BOŞ") -> set[int]:
    """Öğrencisiz ve dersi `ders_oneki` ile başlayan etkinlikleri ve onlara bağlı kısıtları siler."""
    silinecek = {e.id for e in veri.etkinlikler if not e.ogrenciler and e.ders.startswith(ders_oneki)}
    if not silinecek:
        return silinecek

    al = veri.kok.find("Activities_List")
    for e in veri.etkinlikler:
        if e.id in silinecek:
            al.remove(e.eleman)

    # Etkinlik Id'si içeren kısıtlar (MinDaysBetween, SameStartingTime vb.)
    kisit_sil = 0
    for liste_adi in ("Time_Constraints_List", "Space_Constraints_List"):
        liste = veri.kok.find(liste_adi)
        for k in list(liste):
            idler = k.findall("Activity_Id")
            if not idler:
                continue
            kalan = [x for x in idler if int(x.text) not in silinecek]
            if len(kalan) == len(idler):
                continue
            if len(kalan) < 2:
                liste.remove(k)
                kisit_sil += 1
            else:
                for x in idler:
                    if x not in kalan:
                        k.remove(x)
                n = k.find("Number_of_Activities")
                if n is not None:
                    n.text = str(len(kalan))

    # Artık kullanılmayan dersleri listeden çıkar
    kullanilan = {a.findtext("Subject") for a in al.findall("Activity")}
    sl = veri.kok.find("Subjects_List")
    for s in list(sl):
        ad = s.findtext("Name")
        if ad and ad.startswith(ders_oneki) and ad not in kullanilan:
            sl.remove(s)

    rapor.ekle(f"{len(silinecek)} yer tutucu etkinlik ('{ders_oneki}*') ve {kisit_sil} bağlı kısıt silindi.")
    return silinecek


def genel_gun_saat_kisitlarini_dagit(veri: TimetableVeri, rapor: DonusumRaporu, oncelik: str = "gun") -> None:
    """TeachersMinDaysPerWeek + TeachersMinHoursDaily genel kısıtlarını pasifleştirir,
    her öğretmene gerçek yüküyle sağlanabilir öğretmen bazlı kısıtlar ekler.

    Ders blokları (etkinlik süreleri) ile (G, H) sağlanabilen öğretmen aynı kuralı alır;
    sağlanamayan için `uygun_gun_saat` ile en yakın sağlanabilir çift seçilir.
    """
    bloklar = gercek_bloklar(veri)

    def genel(tur, alan):
        for k in veri.kisitlar(tur):
            if k.agirlik >= 100:
                return k, int(k.deger(alan))
        return None, None

    kg, G = genel("ConstraintTeachersMinDaysPerWeek", "Minimum_Days_Per_Week")
    ks, H = genel("ConstraintTeachersMinHoursDaily", "Minimum_Hours_Daily")
    if kg is None and ks is None:
        rapor.ekle("Dağıtılacak genel min gün / min günlük saat kısıtı yok.")
        return
    bos_gun_izni = ks.deger("Allow_Empty_Days", "true") if ks is not None else "true"

    mevcut_min_gun = {k.deger("Teacher"): int(k.deger("Minimum_Days_Per_Week"))
                      for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek") if k.agirlik >= 100}
    mevcut_min_saat = {k.deger("Teacher"): int(k.deger("Minimum_Hours_Daily"))
                       for k in veri.kisitlar("ConstraintTeacherMinHoursDaily") if k.agirlik >= 100}

    for k in (kg, ks):
        if k is not None:
            k.eleman.find("Active").text = "false"
            c = k.eleman.find("Comments")
            c.text = f"{ETIKET}: öğretmen bazlı kısıtlara dağıtıldı, pasif"
    rapor.ekle(f"Genel kısıtlar pasifleştirildi: min gün={G}, min günlük saat={H}.")

    for t in veri.ogretmenler:
        L = sum(bloklar.get(t, []))
        if L == 0:
            continue
        if L >= 2 * (G or 1) * (H or 1):
            g, h = G, H       # bol yüklü öğretmen: blok kontrolüne gerek yok
        else:
            g, h = uygun_gun_saat(bloklar[t], G, H, len(veri.gunler), len(veri.saatler), oncelik)
            g = g if G else None
            h = h if H else None
        istisna = (g != G) or (h != H)

        if h and h > 1 and mevcut_min_saat.get(t, 0) < h:
            _kisit_ekle(veri, "ConstraintTeacherMinHoursDaily",
                        [("Teacher", t), ("Minimum_Hours_Daily", str(h)), ("Allow_Empty_Days", bos_gun_izni)],
                        f"genel kısıttan (H={H}), yük {L}")
        if g and g > 1 and mevcut_min_gun.get(t, 0) < g:
            _kisit_ekle(veri, "ConstraintTeacherMinDaysPerWeek",
                        [("Teacher", t), ("Minimum_Days_Per_Week", str(g))],
                        f"genel kısıttan (G={G}), yük {L}")
        if istisna:
            rapor.ekle(f"  İstisna: {t} (gerçek yük {L} saat) -> en az {g if g and g > 1 else '-'} gün, "
                       f"günde en az {h} saat")


def genel_kisitlari_pasiflestir(veri: TimetableVeri, rapor: DonusumRaporu, turler: list[str]) -> None:
    """Verilen türdeki (tüm öğretmenler) kısıtları silmeden pasifleştirir; FET'te görünür kalırlar."""
    for tur in turler:
        for k in veri.kisitlar(tur):
            k.eleman.find("Active").text = "false"
            c = k.eleman.find("Comments")
            if c is None:
                c = _alt(k.eleman, "Comments", "")
            c.text = f"{ETIKET}: pasifleştirildi"
            ozet = ", ".join(f"{a.tag}={a.text}" for a in k.eleman
                             if a.tag not in ("Weight_Percentage", "Active", "Comments"))
            rapor.ekle(f"Pasifleştirildi: {tur} ({ozet})")


def ogretmen_musaitligini_ac(veri: TimetableVeri, ogretmen: str, rapor: DonusumRaporu) -> int:
    """Öğretmenin tüm 'müsait değil' saatlerini kaldırır."""
    tl = veri.kok.find("Time_Constraints_List")
    n = 0
    for k in list(tl.findall("ConstraintTeacherNotAvailableTimes")):
        if k.findtext("Teacher", "").strip() == ogretmen:
            n += len(k.findall("Not_Available_Time"))
            tl.remove(k)
    rapor.ekle(f"  {ogretmen}: {n} müsait değil saati kaldırıldı (tüm kapalı saatler açıldı).")
    return n


def ogretmen_aralik_max_gun(veri: TimetableVeri, ogretmen: str, baslangic_saat: str, max_gun: int,
                            rapor: DonusumRaporu, bitis_saat: str = "", yorum: str = "") -> None:
    """Öğretmenin [baslangic_saat, bitis_saat) aralığında ders olan gün sayısı en fazla max_gun.
    bitis_saat boş -> gün sonu."""
    _kisit_ekle(veri, "ConstraintTeacherIntervalMaxDaysPerWeek",
                [("Teacher_Name", ogretmen), ("Interval_Start_Hour", baslangic_saat),
                 ("Interval_End_Hour", bitis_saat), ("Max_Days_Per_Week", str(max_gun))],
                yorum or f"{baslangic_saat} sonrası en fazla {max_gun} gün")
    rapor.ekle(f"  {ogretmen}: '{baslangic_saat}' ve sonrasında ders olan gün sayısı en fazla {max_gun}.")


def ogretmen_kapali_ekle(veri: TimetableVeri, ogretmen: str, gun: str, saatler: list[str],
                         rapor: DonusumRaporu) -> None:
    """Öğretmene 'müsait değil' saatleri ekler (varsa mevcut kısıta, yoksa yeni kısıt)."""
    tl = veri.kok.find("Time_Constraints_List")
    k = next((k for k in tl.findall("ConstraintTeacherNotAvailableTimes")
              if k.findtext("Teacher", "").strip() == ogretmen
              and float(k.findtext("Weight_Percentage", "100")) >= 100), None)
    if k is None:
        k = ET.SubElement(tl, "ConstraintTeacherNotAvailableTimes")
        _alt(k, "Weight_Percentage", "100")
        _alt(k, "Teacher", ogretmen)
        _alt(k, "Number_of_Not_Available_Times", "0")
        _alt(k, "Active", "true")
        _alt(k, "Comments", f"{ETIKET}: kapalı saat")
    mevcut = {(x.findtext("Day"), x.findtext("Hour")) for x in k.findall("Not_Available_Time")}
    yeni = [s for s in saatler if (gun, s) not in mevcut]
    konum = list(k).index(k.find("Active"))
    for i, s in enumerate(yeni):
        na = ET.Element("Not_Available_Time")
        _alt(na, "Day", gun)
        _alt(na, "Hour", s)
        k.insert(konum + i, na)
    k.find("Number_of_Not_Available_Times").text = str(len(k.findall("Not_Available_Time")))
    rapor.ekle(f"  {ogretmen}: {gun} {', '.join(saatler)} kapalı (müsait değil) yapıldı.")


def bolmeyi_duzelt(veri: TimetableVeri, ders: str, desen: list[int], rapor: DonusumRaporu) -> list[str]:
    """`ders` etkinlik gruplarını `desen` parçalarına (ör. [2, 2, 1]) göre yeniden böler.

    Aynı öğretmen/sınıf/ders grubu (Activity_Group_Id) birim olarak ele alınır. Toplam süre
    desenle aynıysa parçalar yeniden kurulur: mevcut etkinlik öğeleri yeniden kullanılır, eksik
    parça için yeni Id'li kopya eklenir, fazlası silinir. Gruba ait MinDaysBetweenActivities
    kısıtı yeni Id listesine güncellenir. Döndürür: uygulanamayan durumlar (uyarı metinleri).
    """
    desen = sorted(desen, reverse=True)
    uyarilar: list[str] = []
    gruplar: dict[int, list] = {}
    for e in veri.etkinlikler:
        if e.ders == ders:
            gruplar.setdefault(e.grup_id or e.id, []).append(e)

    al = veri.kok.find("Activities_List")
    sonraki_id = max(e.id for e in veri.etkinlikler) + 1
    tum_kisitlar = [k for l in ("Time_Constraints_List", "Space_Constraints_List")
                    for k in veri.kok.find(l)]
    duzeltilen = 0
    for gid, es in gruplar.items():
        mevcut = sorted((e.sure for e in es), reverse=True)
        if mevcut == desen:
            continue
        ozet = f"{', '.join(es[0].ogretmenler)} / {', '.join(es[0].ogrenciler)}"
        if sum(mevcut) != sum(desen):
            uyarilar.append(f"{ders} {ozet}: toplam {sum(mevcut)} saat, desen {desen} ({sum(desen)}) ile uyuşmuyor; atlandı.")
            continue
        eski_idler = {e.id for e in es}
        # Grubun etkinliklerine başvuran kısıtlar: yalnızca 'grubun kendi' MinDays kısıtı güncellenebilir
        ilgili = [k for k in tum_kisitlar
                  if {int(x.text) for x in k.findall("Activity_Id")} & eski_idler]
        min_gun = [k for k in ilgili if k.tag == "ConstraintMinDaysBetweenActivities"
                   and {int(x.text) for x in k.findall("Activity_Id")} == eski_idler]
        diger = [k for k in ilgili if k not in min_gun]
        if diger:
            uyarilar.append(f"{ders} {ozet}: başka kısıtlar ({', '.join(sorted({k.tag for k in diger}))}) "
                            f"bu etkinliklere bağlı; elle kontrol gerekli, atlandı.")
            continue

        es = sorted(es, key=lambda e: e.id)
        sablon = es[0].eleman
        konum = list(al).index(sablon)
        for e in es:
            al.remove(e.eleman)
        yeni_idler = []
        for i, sure in enumerate(desen):
            if i < len(es):
                el, id_ = es[i].eleman, es[i].id
            else:
                el, id_ = ET.fromstring(ET.tostring(sablon)), sonraki_id
                sonraki_id += 1
            yeni_idler.append(id_)
            el.find("Id").text = str(id_)
            el.find("Duration").text = str(sure)
            el.find("Total_Duration").text = str(sum(desen))
            al.insert(konum + i, el)
        for el in list(al)[konum:konum + len(desen)]:
            el.find("Activity_Group_Id").text = str(yeni_idler[0] if len(desen) > 1 else 0)

        for k in min_gun:
            for x in k.findall("Activity_Id"):
                k.remove(x)
            yer = list(k).index(k.find("MinDays"))
            for i, id_ in enumerate(yeni_idler):
                x = ET.Element("Activity_Id")
                x.text = str(id_)
                k.insert(yer + i, x)
            k.find("Number_of_Activities").text = str(len(yeni_idler))
        if not min_gun and len(desen) > 1:
            uyarilar.append(f"{ders} {ozet}: farklı gün (MinDays) kısıtı yoktu; eklenmedi.")
        duzeltilen += 1
        rapor.ekle(f"  {ders} {ozet}: {mevcut} -> {desen} (Id {sorted(eski_idler)} -> {yeni_idler})")
    rapor.ekle(f"Bölme {ders} {desen}: {duzeltilen} grup düzeltildi, {len(gruplar) - duzeltilen} grup zaten uygun"
               + (f" ya da atlandı ({len(uyarilar)})" if uyarilar else "") + ".")
    return uyarilar


def bos_saat_haftalik(veri: TimetableVeri, yap: dict, rapor: DonusumRaporu, nobetciler: set[str] | None = None) -> None:
    """Öğretmenlerin haftalık en fazla boş saati (kurallar.json genel.bos_saat_haftalik).

    yap: {"en_fazla": 3, "agirlik": 100, "nobetci_ek": 0, "istisnalar": {"AD SOYAD": 5}}
    İstisna ya da nöbetçi eki yoksa genel ConstraintTeachersMaxGapsPerWeek güncellenir (yoksa eklenir).
    Varsa genel kısıt pasifleştirilir ve her öğretmene ConstraintTeacherMaxGapsPerWeek yazılır: FET'te genel
    kısıt öğretmene özel kısıtla gevşetilemez (kısıtlar birikimlidir).
    """
    n = int(yap["en_fazla"])
    agirlik = str(yap.get("agirlik", 100))
    ek = int(yap.get("nobetci_ek", 0) or 0)
    istisnalar = {k: int(v) for k, v in (yap.get("istisnalar") or {}).items() if not k.startswith("_")}
    nobetciler = nobetciler or set()
    genel = veri.kisitlar("ConstraintTeachersMaxGapsPerWeek", sadece_aktif=False)
    if not istisnalar and not ek:
        if genel:
            k = genel[0].eleman
            k.find("Max_Gaps").text = str(n)
            k.find("Weight_Percentage").text = agirlik
            k.find("Active").text = "true"
            c = k.find("Comments")
            if c is None:
                c = _alt(k, "Comments", "")
            c.text = f"{ETIKET}: haftalık en fazla boş saat"
            for fazla in genel[1:]:
                fazla.eleman.find("Active").text = "false"
        else:
            k = _kisit_ekle(veri, "ConstraintTeachersMaxGapsPerWeek", [("Max_Gaps", str(n))], "haftalık en fazla boş saat")
            k.find("Weight_Percentage").text = agirlik
        rapor.ekle(f"Öğretmenler haftada en fazla {n} boş saat (%{agirlik}).")
        return
    for k in genel:
        k.eleman.find("Active").text = "false"
    ogretmenler = sorted({t for e in veri.aktif_etkinlikler if e.ogrenciler for t in e.ogretmenler})
    dagilim: dict[int, int] = {}
    for t in ogretmenler:
        sinir = istisnalar.get(t, n + (ek if t in nobetciler else 0))
        k = _kisit_ekle(veri, "ConstraintTeacherMaxGapsPerWeek", [("Teacher_Name", t), ("Max_Gaps", str(sinir))],
                        f"haftalık en fazla boş saat{' (istisna)' if t in istisnalar else ''}")
        k.find("Weight_Percentage").text = agirlik
        dagilim[sinir] = dagilim.get(sinir, 0) + 1
    rapor.ekle("Haftalık en fazla boş saat (öğretmen bazlı, genel kısıt pasif): "
               + ", ".join(f"{s}: {m} öğretmen" for s, m in sorted(dagilim.items())))


def bos_saat_gunluk(veri: TimetableVeri, yap: dict, rapor: DonusumRaporu) -> None:
    """Öğretmenlerin günlük en fazla boş saati / pencere (kurallar.json genel.bos_saat_gunluk).

    yap: {"en_fazla": 2, "agirlik": 100, "istisnalar": {"AD SOYAD": 3}}
    İstisna yoksa genel ConstraintTeachersMaxGapsPerDay güncellenir (yoksa eklenir). İstisna varsa genel kısıt
    pasifleştirilir ve her öğretmene ConstraintTeacherMaxGapsPerDay yazılır (FET'te kısıtlar birikimlidir).
    """
    n = int(yap["en_fazla"])
    agirlik = str(yap.get("agirlik", 100))
    istisnalar = {k: int(v) for k, v in (yap.get("istisnalar") or {}).items() if not k.startswith("_")}
    genel = veri.kisitlar("ConstraintTeachersMaxGapsPerDay", sadece_aktif=False)
    for k in veri.kisitlar("ConstraintTeacherMaxGapsPerDay", sadece_aktif=False):
        k.eleman.find("Active").text = "false"
    if not istisnalar:
        if genel:
            k = genel[0].eleman
            k.find("Max_Gaps").text = str(n)
            k.find("Weight_Percentage").text = agirlik
            k.find("Active").text = "true"
            c = k.find("Comments")
            if c is None:
                c = _alt(k, "Comments", "")
            c.text = f"{ETIKET}: günlük en fazla boş saat"
            for fazla in genel[1:]:
                fazla.eleman.find("Active").text = "false"
        else:
            k = _kisit_ekle(veri, "ConstraintTeachersMaxGapsPerDay", [("Max_Gaps", str(n))], "günlük en fazla boş saat")
            k.find("Weight_Percentage").text = agirlik
        rapor.ekle(f"Öğretmenler günde en fazla {n} boş saat (%{agirlik}).")
        return
    for k in genel:
        k.eleman.find("Active").text = "false"
    ogretmenler = sorted({t for e in veri.aktif_etkinlikler if e.ogrenciler for t in e.ogretmenler})
    dagilim: dict[int, int] = {}
    for t in ogretmenler:
        sinir = istisnalar.get(t, n)
        k = _kisit_ekle(veri, "ConstraintTeacherMaxGapsPerDay", [("Teacher_Name", t), ("Max_Gaps", str(sinir))],
                        f"günlük en fazla boş saat{' (istisna)' if t in istisnalar else ''}")
        k.find("Weight_Percentage").text = agirlik
        dagilim[sinir] = dagilim.get(sinir, 0) + 1
    rapor.ekle("Günlük en fazla boş saat (öğretmen bazlı, genel kısıt pasif): "
               + ", ".join(f"{s}: {m} öğretmen" for s, m in sorted(dagilim.items())))
