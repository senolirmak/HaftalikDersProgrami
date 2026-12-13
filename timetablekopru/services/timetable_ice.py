"""
.fet dosyasını (isteğe bağlı kurallar.json ile birlikte) bir Çalışma'ya aktarır.

Etkinlikler (öğretmen, ders, şube, blok parçaları) DersAtama'ya; bilinen zaman/mekân kısıtları
Kisit satırlarına; kurallar.json'daki nöbet, Cuma namazı, günlük yük, boşluk ve kapalı saatler ilgili
ayarlara dönüştürülür. Karşılığı olmayan kısıtlar rapora yazılır (sessizce kaybolmaz).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from django.db import transaction

from timetableprogram.timetable.hazirla import _yol, yapilandirma_oku
from timetableprogram.timetable.nobet import nobet_oku, onceki_nobet_bilgisi
from timetableprogram.timetable.veri import _metin, oku

from ..models import (Calisma, CalismaDers, CalismaOgretmen, CumaNamaziAyari, DersAtama, DersDuzeySaati, Derslik,
                      Kisit, NobetAyari, NobetGorevi, Sube, blok_metni)
from .kisitlar import KATALOG, VARSAYILANLAR


def duzey_bul(ad: str, yil: str = "") -> int:
    for metin in (ad, yil):
        m = re.match(r"\s*(\d{1,2})", metin or "")
        if m:
            return int(m.group(1))
    return 0


def _saat_no(saat_adi: str, saatler: list[str]) -> int:
    m = re.match(r"\s*(\d+)", saat_adi or "")
    return int(m.group(1)) if m else saatler.index(saat_adi) + 1


def _kapali_oku(k, saatler: list[str]) -> dict[str, list[int]]:
    out: dict[str, set[int]] = defaultdict(set)
    for t in k.findall("Not_Available_Time"):
        g, h = (t.findtext("Day") or "").strip(), (t.findtext("Hour") or "").strip()
        if g and h:
            out[g].add(_saat_no(h, saatler))
    return {g: sorted(s) for g, s in out.items()}


def _birlestir(hedef: dict, ek: dict) -> dict:
    out = {g: set(s) for g, s in hedef.items()}
    for g, s in ek.items():
        out.setdefault(g, set()).update(int(x) for x in s)
    return {g: sorted(s) for g, s in out.items() if s}


# Eski kaynak .fet dosyalarındaki öğrencisiz "BOŞ…" sahte etkinlikleri: içe aktarmada her zaman atlanır (çalışmaya girmez)
ESKI_YER_TUTUCU_ONEKI = "BOŞ"


def ders_turu(ad: str) -> str:
    u = ad.upper()
    return "secmeli" if u.startswith("SEÇMELİ") else "zorunlu"


@transaction.atomic
def ice_aktar(calisma: Calisma, fet: str | Path, kurallar: str | Path | None = None) -> list[str]:
    """Boş bir çalışmaya .fet içeriğini yazar. Döndürür: rapor satırları."""
    from timetableprogram.models import DersKisaAdi, OgretmenBransi
    from timetableprogram.okul_yonetim import _ders_anahtari

    rapor: list[str] = []
    veri = oku(fet)
    kok = veri.kok
    yap, yap_kok = (yapilandirma_oku(kurallar) if kurallar else ({}, None))

    calisma.gunler = veri.gunler
    calisma.saatler = veri.saatler
    calisma.kurum_adi = _metin(kok, "Institution_Name")
    calisma.kaynak_fet = str(Path(fet).resolve())
    calisma.save()
    saatler = veri.saatler

    # --- şubeler
    subeler: dict[str, Sube] = {}
    for yil, gruplar in veri.yillar.items():
        for g in gruplar:
            subeler[g] = Sube.objects.create(calisma=calisma, ad=g, duzey=duzey_bul(g, yil), yil_adi=yil)
    rapor.append(f"{len(subeler)} şube")

    # --- derslikler
    derslikler: dict[str, Derslik] = {}
    for r in kok.findall("Rooms_List/Room"):
        ad = _metin(r, "Name")
        kumeler = [[x.text.strip() for x in s.findall("Real_Room") if x.text] for s in r.findall("Set_of_Real_Rooms")]
        derslikler[ad] = Derslik.objects.create(
            calisma=calisma, ad=ad, kapasite=int(_metin(r, "Capacity", "40") or 40),
            sanal=_metin(r, "Virtual", "false") == "true", gercek_kumeler=kumeler, aciklama=_metin(r, "Comments")[:200])
    if derslikler:
        rapor.append(f"{len(derslikler)} derslik")

    # --- dersler
    kisa = {_ders_anahtari(d.ders_adi): d.kisa_ad for d in DersKisaAdi.objects.all()}
    ortak_dersler = {e.ders for e in veri.etkinlikler if len(e.ogretmenler) > 1}
    dersler: dict[str, CalismaDers] = {}
    for ad in veri.dersler:
        if ad.startswith(ESKI_YER_TUTUCU_ONEKI):
            continue
        dersler[ad] = CalismaDers.objects.create(calisma=calisma, ad=ad, kisa_ad=kisa.get(_ders_anahtari(ad), "")[:30],
                                                 tur=ders_turu(ad), ortak=ad in ortak_dersler)

    # --- öğretmenler
    branslar = {_ders_anahtari(b.ogretmen): b.brans for b in OgretmenBransi.objects.all()}
    ogretmenler: dict[str, CalismaOgretmen] = {}
    for t in kok.findall("Teachers_List/Teacher"):
        ad = _metin(t, "Name")
        ogretmenler[ad] = CalismaOgretmen.objects.create(calisma=calisma, ad=ad, kisa_ad=_metin(t, "Code")[:30],
                                                         brans=branslar.get(_ders_anahtari(ad), ""))
    rapor.append(f"{len(ogretmenler)} öğretmen, {len(dersler)} ders")

    # --- etkinlikler -> atamalar
    oda: dict[int, str] = {}
    for k in kok.findall("Space_Constraints_List/ConstraintActivityPreferredRoom"):
        if _metin(k, "Active", "true") == "true":
            oda[int(_metin(k, "Activity_Id", "0"))] = _metin(k, "Room")
    gruplar: dict[int, list] = defaultdict(list)
    pasif = atlanan = 0
    for e in veri.etkinlikler:
        if not e.aktif:
            pasif += 1
            continue
        if e.ders.startswith(ESKI_YER_TUTUCU_ONEKI):
            atlanan += 1
            continue
        gruplar[e.grup_id or -e.id].append(e)
    atamalar: dict[tuple, DersAtama] = {}
    for _, etk in sorted(gruplar.items(), key=lambda x: min(e.id for e in x[1])):
        ilk = etk[0]
        sureler = sorted((e.sure for e in etk), reverse=True)
        oda_adi = next((oda[e.id] for e in etk if e.id in oda), "")
        siniflar = sorted({s for e in etk for o in e.ogrenciler for s in veri.ogrenci_siniflari(o)}) or [None]
        for t in ilk.ogretmenler:
            for s in siniflar:
                anahtar = (t, ilk.ders, s)
                if s is not None and anahtar in atamalar:   # aynı öğretmen/ders/şube iki ayrı grupta: birleştir
                    a = atamalar[anahtar]
                    a.saat += sum(sureler)
                    a.blok_yapisi = blok_metni(sorted(a.parcalar + sureler, reverse=True))
                    a.save()
                    continue
                if ilk.ders not in dersler:
                    dersler[ilk.ders] = CalismaDers.objects.create(calisma=calisma, ad=ilk.ders, tur=ders_turu(ilk.ders))
                atamalar[anahtar if s is not None else (t, ilk.ders, f"#{ilk.id}")] = DersAtama.objects.create(
                    calisma=calisma, ogretmen=ogretmenler[t], ders=dersler[ilk.ders],
                    sube=subeler.get(s) if s else None, saat=sum(sureler), blok_yapisi=blok_metni(sureler),
                    derslik=derslikler.get(oda_adi))
    rapor.append(f"{len(atamalar)} ders ataması ({sum(len(v) for v in gruplar.values())} etkinlik)")
    if pasif:
        rapor.append(f"{pasif} pasif etkinlik alınmadı")
    if atlanan:
        rapor.append(f"{atlanan} eski yer tutucu ({ESKI_YER_TUTUCU_ONEKI}…) etkinliği alınmadı")
    _derslikleri_derse_tasi(calisma)
    from .derslik import sabit_derslikleri_cikar
    rapor.extend(sabit_derslikleri_cikar(calisma))
    duzey_saatlerini_hesapla(calisma)
    yuk = Counter()
    for a in calisma.atamalar.all():
        yuk[a.ogretmen_id] += a.saat
    for o in calisma.ogretmenler.all():
        if yuk[o.id] > o.maks_saat:
            o.maks_saat = yuk[o.id]
            o.save(update_fields=["maks_saat"])
            rapor.append(f"{o.ad}: haftalık üst sınır mevcut yüküne ({yuk[o.id]}) çekildi")

    # --- kısıtlar
    referans = _yol(yap["kaynak"], yap_kok) if yap and yap.get("kaynak") else None
    _kisitlari_al(calisma, veri, saatler, rapor, referans, fet)
    if yap:
        _kurallari_al(calisma, yap, yap_kok, ogretmenler, rapor)
    else:
        NobetAyari.objects.get_or_create(calisma=calisma)
        CumaNamaziAyari.objects.get_or_create(calisma=calisma, defaults={"kapali_saatler": [5, 6], "aktif": False})
    varsayilan_kisitlari_ekle(calisma, pasif=True)
    return rapor


def _derslikleri_derse_tasi(calisma: Calisma) -> None:
    """Bir dersin tüm atamaları aynı derslikteyse derslik derse yazılır (atamada boş kalır)."""
    for d in calisma.dersler.all():
        odalar = {a.derslik_id for a in d.atamalar.all()}
        if len(odalar) == 1 and None not in odalar:
            d.derslik_id = odalar.pop()
            d.save(update_fields=["derslik"])
            d.atamalar.update(derslik=None)


def duzey_saatlerini_hesapla(calisma: Calisma, ustune_yaz: bool = False) -> int:
    """Atamalardan her dersin düzey başına haftalık saatini ve blok yapısını çıkarır (en sık görülen değer).
    Ortak derste şube saati öğretmenler arasında en büyüğüdür. Döndürür: yazılan satır sayısı."""
    sube_saat: dict[tuple, int] = {}
    sube_blok: dict[tuple, str] = {}
    for a in calisma.atamalar.filter(sube__isnull=False).select_related("sube"):
        k = (a.ders_id, a.sube.duzey, a.sube_id)
        if a.saat >= sube_saat.get(k, 0):
            sube_saat[k], sube_blok[k] = a.saat, blok_metni(a.parcalar)
    sayac: dict[tuple, Counter] = defaultdict(Counter)
    bloklar: dict[tuple, Counter] = defaultdict(Counter)
    for (d, z, s), n in sube_saat.items():
        sayac[(d, z)][n] += 1
        bloklar[(d, z)][sube_blok[(d, z, s)]] += 1
    n = 0
    for (d, z), c in sayac.items():
        saat = c.most_common(1)[0][0]
        blok = bloklar[(d, z)].most_common(1)[0][0]
        obj, yeni = DersDuzeySaati.objects.get_or_create(ders_id=d, duzey=z,
                                                         defaults={"haftalik_saat": saat, "blok_yapisi": blok})
        if not yeni and ustune_yaz:
            obj.haftalik_saat, obj.blok_yapisi = saat, blok
            obj.save()
        n += 1
    return n


def _ogretmen_kapalilari(kok, saatler: list[str]) -> dict[str, dict[str, list[int]]]:
    """Etkin, %100 'müsait değil' kısıtlarından öğretmen -> gün -> saat numaraları."""
    out: dict[str, dict] = {}
    for e in kok.find("Time_Constraints_List").findall("ConstraintTeacherNotAvailableTimes"):
        if _metin(e, "Active", "true") != "true" or float(_metin(e, "Weight_Percentage", "100") or 100) < 100:
            continue
        t = _metin(e, "Teacher")
        out[t] = _birlestir(out.get(t, {}), _kapali_oku(e, saatler))
    return out


def nobet_acilanlari(kok, saatler: list[str], referans: str | Path | None = None,
                     kaynak_yolu: str | Path | None = None) -> tuple[dict[str, dict[str, list[int]]], list[str]]:
    """Önceden hazırlanmış bir .fet'te nöbet adımının açtığı kapalı saatleri bulur.

    Yeni dosyalarda iz nöbet kısıtının açıklamasındadır. İzi olmayan (eski) dosyada, `referans` (asıl kaynak
    .fet) verilmişse öğretmenin ESKİ nöbet gününde referansta kapalı olup bu dosyada olmayan saatler alınır.
    Döndürür: (öğretmen -> gün -> geri konacak saatler, rapor satırları)."""
    bilgi = onceki_nobet_bilgisi(kok)
    if not bilgi:
        return {}, []
    ekler: dict[str, dict[str, list[int]]] = {}
    rapor: list[str] = []
    izsiz = {t: g for t, (g, iz) in bilgi.items() if iz is None}
    for t, (g, iz) in bilgi.items():
        if iz:
            ekler[t] = _birlestir(ekler.get(t, {}), {g: [_saat_no(h, saatler) for h in iz]})
    if ekler:
        rapor.append(f"Nöbet izi: {len(ekler)} öğretmenin nöbet gününde açılmış kapalı saatleri geri konuldu.")
    if izsiz:
        ref = Path(referans).resolve() if referans else None
        if ref and ref.exists() and (not kaynak_yolu or ref != Path(kaynak_yolu).resolve()):
            ref_kok = oku(ref).kok
            ref_kapali = _ogretmen_kapalilari(ref_kok, saatler)
            mevcut = _ogretmen_kapalilari(kok, saatler)
            for t, g in sorted(izsiz.items()):
                eksik = sorted(set(ref_kapali.get(t, {}).get(g, [])) - set(mevcut.get(t, {}).get(g, [])))
                if eksik:
                    ekler[t] = _birlestir(ekler.get(t, {}), {g: eksik})
                    rapor.append(f"Nöbet onarımı: {t} {g} {','.join(map(str, eksik))}. saat kapalı "
                                 f"({ref.name} kaynağından; eski nöbet günüydü)")
        else:
            rapor.append(f"UYARI: dosya önceden hazırlanmış (nöbet kısıtları var) ama {len(izsiz)} nöbetçinin "
                         "nöbet gününde açılan kapalı saatlerinin izi yok ve karşılaştırılacak asıl kaynak .fet "
                         "bulunamadı; bu öğretmenlerin eski nöbet günündeki kapalı saatleri eksik olabilir.")
    return ekler, rapor


def _kisitlari_al(calisma: Calisma, veri, saatler: list[str], rapor: list[str],
                  referans: str | Path | None = None, kaynak_yolu: str | Path | None = None) -> None:
    bilinmeyen: Counter = Counter()
    kapali: dict[str, dict] = {}
    gruplu: dict[tuple, list[str]] = defaultdict(list)     # (tur, deger, agirlik, aktif) -> öğretmenler
    tek: list[Kisit] = []
    bosluk_ist: dict[str, int] = {}
    gunluk_ist: dict[str, int] = {}
    min_gun_agirlik: Counter = Counter()
    gelmeli: dict[str, list[str]] = defaultdict(list)       # boş gün olamaz: öğretmen -> günler
    gelmeli_ayar: list[tuple[float, bool]] = []
    from timetableprogram.timetable.dogrulama import GELMELI_ONEKI
    for k in veri.zaman_kisitlari + veri.mekan_kisitlari:
        e, tag, aktif, ag = k.eleman, k.tur, k.aktif, k.agirlik
        if tag in ("ConstraintBasicCompulsoryTime", "ConstraintBasicCompulsorySpace", "ConstraintActivityPreferredRoom"):
            continue
        if tag == "ConstraintTeacherNotAvailableTimes" and ag >= 100 and aktif:
            t = _metin(e, "Teacher")
            kapali[t] = _birlestir(kapali.get(t, {}), _kapali_oku(e, saatler))
        elif tag in ("ConstraintTeacherMaxDaysPerWeek", "ConstraintTeacherMinDaysPerWeek"):
            tur = "ogretmen_max_gun" if "Max" in tag else "ogretmen_min_gun"
            deger = _metin(e, "Max_Days_Per_Week" if "Max" in tag else "Minimum_Days_Per_Week")
            gruplu[(tur, int(deger), ag, aktif)].append(_metin(e, "Teacher_Name") or _metin(e, "Teacher"))
        elif tag in ("ConstraintTeachersMaxDaysPerWeek", "ConstraintTeachersMinDaysPerWeek"):
            tur = "ogretmen_max_gun" if "Max" in tag else "ogretmen_min_gun"
            deger = _metin(e, "Max_Days_Per_Week" if "Max" in tag else "Minimum_Days_Per_Week")
            tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur=tur, agirlik=ag, aktif=aktif,
                             kapsam={"ogretmenler": "tumu", "deger": int(deger)}))
        elif tag in ("ConstraintTeachersMinHoursDaily", "ConstraintTeacherMinHoursDaily"):
            kim = "tumu" if tag == "ConstraintTeachersMinHoursDaily" else [_metin(e, "Teacher") or _metin(e, "Teacher_Name")]
            tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_min_saat", agirlik=ag, aktif=aktif,
                             kapsam={"ogretmenler": kim, "haric": [], "deger": int(_metin(e, "Minimum_Hours_Daily", "1")),
                                     "bos_gun_serbest": _metin(e, "Allow_Empty_Days", "true") == "true"}))
        elif tag == "ConstraintTeachersMaxGapsPerWeek":
            tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_bosluk", agirlik=ag, aktif=aktif,
                             kapsam={"deger": int(_metin(e, "Max_Gaps", "0")), "nobetci_ek": 0, "istisnalar": {}}))
        elif tag == "ConstraintTeacherMaxGapsPerWeek" and aktif:
            bosluk_ist[_metin(e, "Teacher_Name")] = int(_metin(e, "Max_Gaps", "0"))
        elif tag == "ConstraintTwoActivitiesGrouped":
            uclar = []
            for alan in ("First_Activity_Id", "Second_Activity_Id"):
                x = veri.etkinlik(int(_metin(e, alan, "0") or 0))
                if x and x.ogretmenler and x.ogrenciler and x.sure == 1:
                    ayni = [y for y in veri.aktif_etkinlikler if y.grup_id and y.grup_id == x.grup_id and y.sure == 1]
                    sira = [y.id for y in ayni].index(x.id) if x.grup_id and x in ayni else 0
                    uclar.append({"ogretmen": x.ogretmenler[0], "ders": x.ders, "sube": x.ogrenciler[0], "sira": sira})
            if len(uclar) == 2:
                tek.append(Kisit(calisma=calisma, kategori="ders", tur="tekil_ardisik", agirlik=ag, aktif=aktif,
                                 kapsam={"a": uclar[0], "b": uclar[1], "kaynak": "elle"},
                                 aciklama=_metin(e, "Comments")[:200]))
            else:
                bilinmeyen["ConstraintTwoActivitiesGrouped (tekil 1 saatlik iki ders dışında)"] += 1
        elif tag == "ConstraintTeachersMaxGapsPerDay":
            tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_bosluk_gunluk", agirlik=ag,
                             aktif=aktif, kapsam={"deger": int(_metin(e, "Max_Gaps", "0")), "istisnalar": {}}))
        elif tag == "ConstraintTeacherMaxGapsPerDay" and aktif:
            gunluk_ist[_metin(e, "Teacher_Name")] = int(_metin(e, "Max_Gaps", "0"))
        elif tag in ("ConstraintTeachersMaxHoursDaily", "ConstraintTeacherMaxHoursDaily"):
            if tag == "ConstraintTeachersMaxHoursDaily":
                tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_saat", agirlik=ag, aktif=aktif,
                                 kapsam={"deger": int(_metin(e, "Maximum_Hours_Daily", "8")), "dengeli": False,
                                         "istisnalar": {}}))
            else:
                bilinmeyen["ConstraintTeacherMaxHoursDaily (öğretmen bazlı; günlük yük kuralı ile verin)"] += 1
        elif tag in ("ConstraintStudentsMaxGapsPerWeek", "ConstraintStudentsSetMaxGapsPerWeek"):
            kim = "tumu" if tag == "ConstraintStudentsMaxGapsPerWeek" else [_metin(e, "Students")]
            tek.append(Kisit(calisma=calisma, kategori="sube", tur="sube_max_bosluk", agirlik=ag, aktif=aktif,
                             kapsam={"subeler": kim, "deger": int(_metin(e, "Max_Gaps", "0"))}))
        elif tag == "ConstraintStudentsSetNotAvailableTimes":
            tek.append(Kisit(calisma=calisma, kategori="sube", tur="sube_uygun_degil", agirlik=100, aktif=aktif,
                             kapsam={"sube": _metin(e, "Students"), "kapali": _kapali_oku(e, saatler)}))
        elif tag == "ConstraintRoomNotAvailableTimes":
            tek.append(Kisit(calisma=calisma, kategori="derslik", tur="derslik_uygun_degil", agirlik=100, aktif=aktif,
                             kapsam={"derslik": _metin(e, "Room"), "kapali": _kapali_oku(e, saatler)}))
        elif tag == "ConstraintActivitiesOccupyMinTimeSlotsFromSelection" and \
                _metin(e, "Comments").startswith(GELMELI_ONEKI):
            t, _, g = _metin(e, "Comments")[len(GELMELI_ONEKI):].rpartition(" ")
            if t and g and g not in gelmeli[t]:
                gelmeli[t].append(g)
                gelmeli_ayar.append((ag, aktif))
        elif tag == "ConstraintMinDaysBetweenActivities":
            min_gun_agirlik[(ag, _metin(e, "Consecutive_If_Same_Day", "true") == "true",
                             int(_metin(e, "MinDays", "1")), aktif)] += 1
        else:
            bilinmeyen[tag + ("" if aktif else " (pasif)")] += 1

    ekler, satirlar = nobet_acilanlari(veri.kok, saatler, referans, kaynak_yolu)
    for t, kp in ekler.items():
        kapali[t] = _birlestir(kapali.get(t, {}), kp)
    rapor.extend(satirlar)
    for t, kp in sorted(kapali.items()):
        if kp:
            tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_uygun_degil", agirlik=100,
                             kapsam={"ogretmen": t, "kapali": kp}))
    for (tur, deger, ag, aktif), kim in sorted(gruplu.items(), key=lambda x: (x[0][0], x[0][1])):
        tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur=tur, agirlik=ag, aktif=aktif,
                         kapsam={"ogretmenler": sorted(kim), "deger": deger}))
    if bosluk_ist:
        genel = next((k for k in tek if k.tur == "ogretmen_max_bosluk"), None)
        if genel is None:
            deger = Counter(bosluk_ist.values()).most_common(1)[0][0]
            genel = Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_bosluk", agirlik=100,
                          kapsam={"deger": deger, "nobetci_ek": 0, "istisnalar": {}})
            tek.append(genel)
        genel.kapsam["istisnalar"] = {t: n for t, n in bosluk_ist.items() if n != genel.kapsam["deger"]}
    if gunluk_ist:
        genel = next((k for k in tek if k.tur == "ogretmen_max_bosluk_gunluk"), None)
        if genel is None:
            deger = Counter(gunluk_ist.values()).most_common(1)[0][0]
            genel = Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_bosluk_gunluk", agirlik=100,
                          kapsam={"deger": deger, "istisnalar": {}})
            tek.append(genel)
        genel.kapsam["istisnalar"] = {t: n for t, n in gunluk_ist.items() if n != genel.kapsam["deger"]}
    if gelmeli:
        ag, aktif = Counter(gelmeli_ayar).most_common(1)[0][0]
        tek.append(Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_gelmeli_gun", agirlik=ag, aktif=aktif,
                         kapsam={"gunler": {t: sorted(g, key=lambda x: veri.gunler.index(x) if x in veri.gunler else 99)
                                            for t, g in gelmeli.items()}}))
    if min_gun_agirlik:
        (ag, ardisik, mg, aktif), n = min_gun_agirlik.most_common(1)[0]
        tek.append(Kisit(calisma=calisma, kategori="ders", tur="ders_ayni_gun", agirlik=ag, aktif=aktif,
                         kapsam={"min_gun": mg, "ardisik": ardisik}))
        if len(min_gun_agirlik) > 1:
            rapor.append(f"'Farklı günlerde' kısıtları farklı ayarlarda; en sık olanı ({n}) tüm bloklara uygulandı.")
    for k in tek:
        k.kategori = KATALOG[k.tur].kategori
        k.save()
    rapor.append(f"{len(tek)} kısıt satırı")
    for tag, n in bilinmeyen.items():
        rapor.append(f"UYARI: karşılığı olmayan kısıt aktarılmadı: {tag} × {n}")


def _kurallari_al(calisma: Calisma, yap: dict, kok: Path, ogretmenler: dict, rapor: list[str]) -> None:
    genel = yap.get("genel") or {}
    tur_haritasi = {"ConstraintTeachersMinDaysPerWeek": "ogretmen_min_gun", "ConstraintTeachersMinHoursDaily": "ogretmen_min_saat",
                    "ConstraintTeachersMaxGapsPerWeek": "ogretmen_max_bosluk",
                    "ConstraintTeachersMaxDaysPerWeek": "ogretmen_max_gun"}
    for tag in genel.get("pasiflestir") or []:
        tur, n = tur_haritasi.get(tag), 0
        for k in calisma.kisitlar.filter(tur=tur, aktif=True):
            if tur == "ogretmen_max_bosluk" or k.kapsam.get("ogretmenler") == "tumu":   # yalnız genel kısıt
                k.aktif = False
                k.save()
                n += 1
        rapor.append(f"kurallar: {tag} pasif ({n})")
    if genel.get("bos_saat_haftalik"):
        b = genel["bos_saat_haftalik"]
        calisma.kisitlar.filter(tur="ogretmen_max_bosluk").delete()
        Kisit.objects.create(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_bosluk",
                             agirlik=float(b.get("agirlik", 100)),
                             kapsam={"deger": int(b["en_fazla"]), "nobetci_ek": int(b.get("nobetci_ek", 0) or 0),
                                     "istisnalar": {k: int(v) for k, v in (b.get("istisnalar") or {}).items()
                                                    if not k.startswith("_")}})
    if genel.get("ogle_arasi"):
        o = genel["ogle_arasi"]
        Kisit.objects.create(calisma=calisma, kategori="ogretmen", tur="ogle_arasi", agirlik=100,
                             kapsam={"sonra": int(o.get("sonra", 6)), "agirlik": int(o.get("agirlik", 300))})

    for ad, k in (yap.get("ogretmenler") or {}).items():
        if ad.startswith("_") or not isinstance(k, dict):
            continue
        satir = calisma.kisitlar.filter(tur="ogretmen_uygun_degil", kapsam__ogretmen=ad).first()
        if k.get("musaitlik_ac") and satir:
            satir.delete()
            satir = None
            rapor.append(f"kurallar: {ad} kaynaktaki kapalı saatleri açıldı")
        if k.get("kapali"):
            if satir is None:
                satir = Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_uygun_degil", agirlik=100,
                              kapsam={"ogretmen": ad, "kapali": {}})
            satir.kapsam["kapali"] = _birlestir(satir.kapsam.get("kapali", {}), k["kapali"])
            satir.save()
        for anahtar in ("bos_gun", "son_saatler_bos"):
            if k.get(anahtar):
                rapor.append(f"UYARI: kurallar: {ad} '{anahtar}' kuralının karşılığı yok, aktarılmadı")

    if yap.get("gunluk_yuk"):
        g = yap["gunluk_yuk"]
        calisma.kisitlar.filter(tur="ogretmen_max_saat").delete()
        Kisit.objects.create(calisma=calisma, kategori="ogretmen", tur="ogretmen_max_saat", agirlik=100,
                             kapsam={"deger": int(g["en_fazla"]), "dengeli": bool(g.get("dengeli")),
                                     "istisnalar": {k: int(v) for k, v in (g.get("istisnalar") or {}).items()
                                                    if not k.startswith("_")}})

    ny = yap.get("nobet") or {}
    na = NobetAyari.objects.create(
        calisma=calisma, aktif=bool(ny), min_ders=ny.get("min_ders", 3), max_ders=ny.get("max_ders", 4),
        en_az_bos=ny.get("en_az_bos", 4),
        en_az_bos_saat={k: v for k, v in (ny.get("en_az_bos_saat") or {}).items() if not k.startswith("_")},
        en_az_bos_gun_saat={k: v for k, v in (ny.get("en_az_bos_gun_saat") or {}).items() if not k.startswith("_")},
        yasak_gunler={k: v for k, v in (ny.get("yasak_gunler") or {}).items() if not k.startswith("_")},
        istisnalar={k: v for k, v in (ny.get("istisnalar") or {}).items() if not k.startswith("_")},
        namaza_gidene_cuma_yok=bool(ny.get("namaza_gidene_cuma_yok", True)) or bool(ny.get("namaz_cuma_yumusak")),
        namaz_cuma_yumusak=bool(ny.get("namaz_cuma_yumusak", not ny.get("namaza_gidene_cuma_yok", True))))
    if ny.get("dosya"):
        yol = _yol(ny["dosya"], kok)
        if yol.exists():
            liste = nobet_oku(yol, ny.get("sayfa"))
            eksik = []
            for n in liste:
                o = ogretmenler.get(n.ogretmen)
                if o is None:
                    eksik.append(n.ogretmen)
                    continue
                NobetGorevi.objects.update_or_create(calisma=calisma, ogretmen=o, defaults={"gun": n.gun, "yer": n.yer})
            gunluk = Counter(n.gun for n in liste)
            if gunluk:
                na.gunluk_nobetci = len(liste) // max(1, len(gunluk))   # 51 kişi / 5 gün -> günde 10 (+1)
                na.save()
            rapor.append(f"{len(liste) - len(eksik)} nöbet görevi ({yol.name})"
                         + (f"; .fet'te olmayan: {', '.join(eksik)}" if eksik else ""))
        else:
            rapor.append(f"UYARI: nöbet listesi bulunamadı: {yol}")

    cn = yap.get("cuma_namazi") or yap.get("_cuma_namazi_kapali")
    ca = CumaNamaziAyari.objects.create(calisma=calisma, aktif=bool(yap.get("cuma_namazi")),
                                        gun=(cn or {}).get("gun", "Cuma"),
                                        kapali_saatler=(cn or {}).get("saatler", [5, 6]))
    if cn:
        ca.personel.set([ogretmenler[t] for t in cn.get("ogretmenler", []) if t in ogretmenler])
        rapor.append(f"Cuma namazı: {ca.personel.count()} personel, {ca.kapali_saatler} saatler"
                     + ("" if ca.aktif else " (kapalı)"))


def varsayilan_kisitlari_ekle(calisma: Calisma, pasif: bool = False) -> int:
    """Tasarımdaki varsayılan kısıtlardan çalışmada türü hiç olmayanları ekler (pasif=True: kapalı olarak)."""
    n = 0
    for tur, kapsam, agirlik, aktif in VARSAYILANLAR:
        if not calisma.kisitlar.filter(tur=tur).exists():
            Kisit.objects.create(calisma=calisma, kategori=KATALOG[tur].kategori, tur=tur, kapsam=kapsam,
                                 agirlik=agirlik, aktif=aktif and not pasif)
            n += 1
    return n


def kapalilari_onar(calisma: Calisma, fet: str | Path, referans: str | Path | None, uygula: bool = False) -> list[str]:
    """Önceden hazırlanmış bir .fet'ten kurulmuş çalışmada, nöbet adımının kaybettirdiği kapalı saatleri geri koyar.
    `fet`: çalışmanın kurulduğu dosya (iz ya da eski nöbet günleri buradan okunur); `referans`: asıl kaynak .fet."""
    veri = oku(fet)
    saatler = veri.saatler
    ekler, rapor = nobet_acilanlari(veri.kok, saatler, referans, fet)
    if not ekler:
        return rapor + ["Geri konacak kapalı saat yok."]
    for t, kp in sorted(ekler.items()):
        if not calisma.ogretmenler.filter(ad=t).exists():
            rapor.append(f"ATLANDI: {t} bu çalışmada yok")
            continue
        k = calisma.kisitlar.filter(tur="ogretmen_uygun_degil", kapsam__ogretmen=t).first()
        once = (k.kapsam.get("kapali") if k else {}) or {}
        sonra = _birlestir(once, kp)
        yeni = {g: sorted(set(s) - set(once.get(g, []))) for g, s in sonra.items()}
        yeni = {g: s for g, s in yeni.items() if s}
        if not yeni:
            continue
        rapor.append(f"{t}: " + ", ".join(f"{g} {','.join(map(str, s))}" for g, s in yeni.items())
                     + " geri kapatılacak" if not uygula else f"{t}: " + ", ".join(
                         f"{g} {','.join(map(str, s))}" for g, s in yeni.items()) + " geri kapatıldı")
        if uygula:
            if k is None:
                k = Kisit(calisma=calisma, kategori="ogretmen", tur="ogretmen_uygun_degil", agirlik=100, aktif=True)
            k.kapsam = {"ogretmen": t, "kapali": sonra}
            k.save()
    if uygula:
        calisma.dokun()
    return rapor
