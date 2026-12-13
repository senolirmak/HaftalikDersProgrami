"""İyileştirmeler: içe alınmış bir denemenin (ProgramHucresi) kalite özeti, öneriler, elle düzenleme,
kilitleme ve onaylayıp yayınlama.

Her değişiklik mevcut denetimle (dogrulama.denetle: çakışma, kapalı saat, derslik, gün/boşluk sınırları,
nöbet) sınanır; zorunlu ihlal sayısını artıran hamle uygulanmaz.
"""

from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.db import transaction

from timetableprogram.timetable.dogrulama import denetle
from timetableprogram.timetable.hazirla import yapilandirma_oku
from timetableprogram.timetable.nobet_dagitim import pencere_kapalilari
from timetableprogram.timetable.olcut import nobet_parametreleri
from timetableprogram.timetable.veri import TimetableVeri, oku

from ..models import CalismaOgretmen, IyilestirmeOnerisi, UretimCalistirmasi
from . import uretim
from .olcum import gunluk_dersler, ogretmen_bosluklari, olc


@dataclass
class Baglam:
    r: UretimCalistirmasi
    veri: TimetableVeri
    yer: dict                      # id -> (gün, saat, [derslik])
    kurallar: Path
    nargs: tuple
    na: dict
    ogle: int | None = None         # öğle arası ayarı (öneri uygunluğunda öğle penceresi artmasın diye)

    def denetim(self, yer: dict | None = None):
        return denetle(self.veri, yer if yer is not None else self.yer, *self.nargs)


def yukle(r: UretimCalistirmasi) -> Baglam:
    hazir = uretim.hazir_fet(r)
    if not hazir:
        raise RuntimeError("Çalıştırmanın hazır .fet dosyası bulunamadı.")
    veri = oku(hazir)
    yer = {h.etkinlik_id: (h.gun, h.saat, [x for x in h.derslik.split(",") if x]) for h in r.hucreler.all()}
    kurallar = Path(r.cikti_klasoru) / "kurallar.json"
    yap, kok = yapilandirma_oku(kurallar)
    from timetableprogram.timetable.ogle import ogle_ayari
    oa = ogle_ayari(yap)
    return Baglam(r=r, veri=veri, yer=yer, kurallar=kurallar, nargs=nobet_parametreleri(yap, kok),
                  na=pencere_kapalilari(veri), ogle=oa["sonra"] if oa else None)


def ozet(b: Baglam) -> dict:
    return olc(b.veri, b.yer, b.kurallar)


def ogle_sonra(b: Baglam) -> int | None:
    from timetableprogram.timetable.ogle import ogle_ayari
    oa = ogle_ayari(json.loads(b.kurallar.read_text(encoding="utf-8")) if b.kurallar.exists() else {})
    return oa["sonra"] if oa else None


def son_asamali_ayar(r: UretimCalistirmasi, isler: list[dict]) -> dict:
    """En yeni aşamalı işin form seçimleri (yeni iyileştirme başlatılana kadar form bunlarla gelir).
    Bu çalıştırmada aşamalı iş yoksa çalışmanın önceki çalıştırmalarına bakılır; hiç yoksa {} (varsayılanlar)."""
    from timetableprogram.timetable.asamali import ASAMALAR
    b = next((x["bilgi"] for x in isler if x["bilgi"].get("amac") == "asamali"), None)
    if b is None:
        for o in r.calisma.calistirmalar.exclude(pk=r.pk).order_by("-id")[:20]:
            for d in _is_dizinleri(o):
                j = json.loads((d / "is.json").read_text(encoding="utf-8")) if (d / "is.json").exists() else {}
                if j.get("amac") == "asamali":
                    b = j
                    break
            if b is not None:
                break
    if b is None:
        return {}
    adlar = {v[0]: k for k, v in ASAMALAR.items()}
    kodlar = b.get("asama_kodlari") or [adlar[a] for a in b.get("asamalar", []) if a in adlar]
    return {"kodlar": kodlar, "adim": b.get("adim"), "yontem": b.get("yontem"), "tur": b.get("tur"),
            "paralel": b.get("paralel"), "agresiflik": b.get("agresiflik"), "tavan": b.get("tavan"),
            "cok_baslangic": b.get("cok_baslangic"), "kesif_tur": b.get("kesif_tur"),
            "alt_sure": b.get("alt_sure"), "sinif_araligi": b.get("sinif_araligi")}


def asama_olcutleri(b: Baglam) -> list[dict]:
    """Aşamalı iyileştirmenin dört ölçütü (çalışma sırasıyla), güncel tablo için: kod, ad, açıklama, değer ve
    en çok etkilenen öğretmenler."""
    from timetableprogram.timetable.asamali import ASAMALAR, SIRA, VARSAYILAN, durum, olcutler
    o = olcutler(durum(b.veri, b.yer, b.nargs, ogle_sonra(b)), ayrinti=True)
    return [{"kod": m, "no": n + 1, "ad": ASAMALAR[m][0], "aciklama": ASAMALAR[m][1], "deger": o[m],
             "ogretmenler": o["ogretmen"][m][:12], "ogretmen_sayisi": len(o["ogretmen"][m]),
             "varsayilan": m in VARSAYILAN}
            for n, m in enumerate(SIRA)]


# ------------------------------------------------------------------ yardımcılar

def _slotlar(b: Baglam, i: int, gun: str, saat: str) -> list[tuple[str, int]]:
    H = {h: k for k, h in enumerate(b.veri.saatler)}
    e = b.veri.etkinlik(i)
    return [(gun, H[saat] + k) for k in range(e.sure)] if saat in H else []


def _dolu(b: Baglam, yer: dict) -> tuple[dict, dict]:
    """(öğretmen -> {(gün, saat_i): id}, şube -> {(gün, saat_i): id})"""
    H = {h: k for k, h in enumerate(b.veri.saatler)}
    ogr: dict[str, dict] = defaultdict(dict)
    sube: dict[str, dict] = defaultdict(dict)
    for e in b.veri.aktif_etkinlikler:
        g, h, _ = yer.get(e.id, ("", "", []))
        if not g or h not in H:
            continue
        for k in range(e.sure):
            for t in e.ogretmenler:
                ogr[t][(g, H[h] + k)] = e.id
            for s in e.ogrenciler:
                sube[s][(g, H[h] + k)] = e.id
    return ogr, sube


def _hata_sayisi(b: Baglam, yer: dict) -> tuple[int, int]:
    d = denetle(b.veri, yer, *b.nargs, ogle_sonra=b.ogle)   # öğle penceresi de yumuşak sayıya girer
    return len(d.hatalar), len(d.bilgiler)


def _uygun(b: Baglam, yeni: dict, taban: tuple[int, int]) -> bool:
    z, y = _hata_sayisi(b, yeni)
    return z <= taban[0] and y <= taban[1]


def _odasiz(b: Baglam, i: int) -> bool:
    return not any(k.deger("Activity_Id") == str(i) for k in b.veri.kisitlar("ConstraintActivityPreferredRoom"))


# ------------------------------------------------------------------ öneriler

def _yer_degistir(b: Baglam, taban) -> list[IyilestirmeOnerisi]:
    """Öğretmenin gün içindeki boşluğunu, aynı şubenin aynı gündeki bir dersiyle yer değiştirerek kapatır
    (şubenin o günkü dolu saatleri değişmez)."""
    H = b.veri.saatler
    ogr, sube = _dolu(b, b.yer)
    bosluk0 = ogretmen_bosluklari(b.veri, b.yer, b.na, b.nargs[0])
    oneriler = []
    kullanilan: set[int] = set()
    for t, slotlar in sorted(ogr.items(), key=lambda x: -bosluk0.get(x[0], 0)):
        if bosluk0.get(t, 0) == 0:
            continue
        for g in b.veri.gunler:
            gun = sorted(i for (gg, i) in slotlar if gg == g)
            if len(gun) < 2:
                continue
            bosluklar = [i for i in range(gun[0], gun[-1] + 1) if (g, i) not in slotlar and (g, H[i]) not in b.na.get(t, set())]
            for bos_i in bosluklar:
                # T'nin bu gün kenardaki tek saatlik dersi L; L'nin şubesinin bos_i'deki dersi M
                for kenar in (gun[0], gun[-1]):
                    L = slotlar[(g, kenar)]
                    eL = b.veri.etkinlik(L)
                    if L in kullanilan or eL.sure != 1 or len(eL.ogretmenler) != 1 or not eL.ogrenciler or not _odasiz(b, L):
                        continue
                    s = eL.ogrenciler[0]
                    M = sube.get(s, {}).get((g, bos_i))
                    if not M or M in kullanilan:
                        continue
                    eM = b.veri.etkinlik(M)
                    if eM.sure != 1 or not _odasiz(b, M) or set(eM.ogretmenler) & set(eL.ogretmenler):
                        continue
                    yeni = dict(b.yer)
                    yeni[L] = (g, H[bos_i], [])
                    yeni[M] = (g, H[kenar], [])
                    sonra = ogretmen_bosluklari(b.veri, yeni, b.na, b.nargs[0])
                    ilgili = set(eL.ogretmenler) | set(eM.ogretmenler)
                    kazanc = sum(bosluk0.get(x, 0) - sonra.get(x, 0) for x in ilgili)
                    if kazanc <= 0 or not _uygun(b, yeni, taban):
                        continue
                    kullanilan |= {L, M}
                    oneriler.append(IyilestirmeOnerisi(
                        calistirma=b.r, tur="yer_degistir", kazanc=kazanc,
                        aciklama=(f"{t} · {g} {kenar + 1}. ders ({s} {eL.ders}) ↔ {bos_i + 1}. ders boşluğu "
                                  f"({', '.join(eM.ogretmenler)} – {eM.ders}). Öğretmen boşluğu "
                                  f"{bosluk0.get(t, 0)} → {sonra.get(t, 0)} saat, şube programı aynı gün içinde kalır."),
                        degisiklik={"tasima": [{"id": L, "gun": g, "saat": H[bos_i]}, {"id": M, "gun": g, "saat": H[kenar]}],
                                    "ogretmen": t}))
                    break
    return oneriler


def _gun_birlestir(b: Baglam, taban, min_saat: int, haric: set[str]) -> list[IyilestirmeOnerisi]:
    """Öğretmenin 'en az N ders' kuralını ihlal eden gününü, derslerini şubenin başka gündeki aynı süreli
    dersiyle değiştirerek boşaltmayı dener. Olmazsa kilitle-yeniden üret önerir."""
    H = b.veri.saatler
    gunluk = gunluk_dersler(b.veri, b.yer)
    oneriler = []
    for t, gunler in gunluk.items():
        if t in haric:
            continue
        for g, n in gunler.items():
            if not 0 < n < min_saat:
                continue
            ogr, sube = _dolu(b, b.yer)
            idler = sorted({i for (gg, _), i in ogr[t].items() if gg == g})
            yeni = dict(b.yer)
            tasima = []
            for L in idler:
                eL = b.veri.etkinlik(L)
                if len(eL.ogretmenler) != 1 or not eL.ogrenciler or not _odasiz(b, L):
                    break
                s = eL.ogrenciler[0]
                bulundu = False
                for (g2, h2), M in sorted(sube.get(s, {}).items()):
                    eM = b.veri.etkinlik(M)
                    if g2 == g or eM.sure != eL.sure or M in [x["id"] for x in tasima] or not _odasiz(b, M) \
                            or t in eM.ogretmenler or yeni[M][1] != H[h2]:
                        continue
                    deneme = dict(yeni)
                    deneme[L] = (g2, yeni[M][1], [])
                    deneme[M] = (g, yeni[L][1], [])
                    if _uygun(b, deneme, taban):
                        tasima += [{"id": L, "gun": g2, "saat": yeni[M][1]}, {"id": M, "gun": g, "saat": yeni[L][1]}]
                        yeni = deneme
                        bulundu = True
                        break
                if not bulundu:
                    break
            if tasima and len(tasima) == 2 * len(idler):
                hedefler = sorted({x["gun"] for x in tasima[::2]})
                oneriler.append(IyilestirmeOnerisi(
                    calistirma=b.r, tur="gun_birlestir", kazanc=1,
                    aciklama=(f"{t} · {g} günü {n} ders (en az {min_saat} kuralını ihlal). Ders(ler) şubesinin "
                              f"{', '.join(hedefler)} günündeki dersiyle yer değiştirince {g} boş gün olur."),
                    degisiklik={"tasima": tasima, "ogretmen": t}))
            else:
                oneriler.append(IyilestirmeOnerisi(
                    calistirma=b.r, tur="gun_birlestir", kazanc=0,
                    aciklama=(f"{t} · {g} günü {n} ders (en az {min_saat} kuralını ihlal). Kurallara uyan yer "
                              f"değişikliği bulunamadı; bu öğretmeni serbest bırakıp kilitleyin ve yeniden üretin."),
                    degisiklik={"serbest": sorted({i for i in ogr[t].values()}), "ogretmen": t}))
    return oneriler


def _ayni_gun(b: Baglam) -> list[IyilestirmeOnerisi]:
    """Aynı atamanın blok parçaları aynı güne düşmüş (farklı günlerde kuralı esnek)."""
    etk = b.r.metrikler.get("etkinlikler") or {}
    gruplar: dict[tuple, list[int]] = defaultdict(list)
    for i, v in etk.items():
        gruplar[tuple(v["atamalar"])].append(int(i))
    oneriler = []
    for idler in gruplar.values():
        if len(idler) < 2:
            continue
        gunler = defaultdict(list)
        for i in idler:
            g = b.yer.get(i, ("",))[0]
            if g:
                gunler[g].append(i)
        for g, ayni in gunler.items():
            if len(ayni) > 1:
                e = b.veri.etkinlik(ayni[0])
                serbest = set(idler)
                for s in e.ogrenciler:   # şubenin o günkü dersleri de serbest kalsın ki yer açılabilsin
                    serbest |= {x.id for x in b.veri.aktif_etkinlikler
                                if s in x.ogrenciler and b.yer.get(x.id, ("",))[0] == g}
                oneriler.append(IyilestirmeOnerisi(
                    calistirma=b.r, tur="ayni_gun", kazanc=0,
                    aciklama=(f"{', '.join(e.ogrenciler)} {e.ders} ({', '.join(e.ogretmenler)}) · iki blok parçası "
                              f"{g} gününe düştü. Uygun yer bulunamadı; kilitleyip yeniden üretmeyi deneyin."),
                    degisiklik={"serbest": sorted(serbest)}))
    return oneriler


@transaction.atomic
def oneriler_hesapla(r: UretimCalistirmasi) -> int:
    b = yukle(r)
    taban = _hata_sayisi(b, b.yer)
    r.oneriler.filter(durum="oneri").delete()
    min_k = r.calisma.kisitlar.filter(tur="ogretmen_min_saat").order_by("-aktif").first()
    min_saat = int(min_k.kapsam.get("deger", 3)) if min_k else 3
    haric = set((min_k.kapsam.get("haric") or []) if min_k else [])
    # idareciler (müdür, müdür yardımcısı) günlük en az ders kuralından muaf: 2 saatlik günleri olumsuzluk değil
    haric |= {o.ad for o in r.calisma.ogretmenler.filter(gorev__in=CalismaOgretmen.IDARECI_GOREVLER)}
    liste = _yer_degistir(b, taban) + _gun_birlestir(b, taban, min_saat, haric) + _ayni_gun(b)
    IyilestirmeOnerisi.objects.bulk_create(liste)
    return len(liste)


# ------------------------------------------------------------------ uygulama

def _tasimalari_yaz(r: UretimCalistirmasi, tasima: list[dict]) -> None:
    for t in tasima:
        r.hucreler.filter(etkinlik_id=t["id"]).update(gun=t["gun"], saat=t["saat"], degisti=True)


@transaction.atomic
def uygula(o: IyilestirmeOnerisi) -> str:
    b = yukle(o.calistirma)
    tasima = o.degisiklik.get("tasima") or []
    if not tasima:
        raise RuntimeError("Bu öneri doğrudan uygulanamaz; 'Kilitle' ile yeniden üretime hazırlayın.")
    taban = _hata_sayisi(b, b.yer)
    yeni = dict(b.yer)
    for t in tasima:
        yeni[t["id"]] = (t["gun"], t["saat"], b.yer.get(t["id"], ("", "", []))[2])
    if not _uygun(b, yeni, taban):
        o.durum = "eskidi"
        o.save()
        raise RuntimeError("Program bu öneriden sonra değişmiş; öneri artık kurallara uymuyor. Önerileri yenileyin.")
    _tasimalari_yaz(o.calistirma, tasima)
    o.durum = "uygulandi"
    o.save()
    ids = {t["id"] for t in tasima}
    for diger in o.calistirma.oneriler.filter(durum="oneri"):
        if ids & {t["id"] for t in diger.degisiklik.get("tasima") or []}:
            diger.durum = "eskidi"
            diger.save()
    return f"{len(tasima)} ders taşındı."


@transaction.atomic
def kilitle(o: IyilestirmeOnerisi) -> str:
    serbest = set(o.degisiklik.get("serbest") or [t["id"] for t in o.degisiklik.get("tasima") or []])
    r = o.calistirma
    r.hucreler.update(kilitli=True)
    r.hucreler.filter(etkinlik_id__in=serbest).update(kilitli=False)
    o.durum = "kilitlendi"
    o.save()
    return f"{r.hucreler.count() - len(serbest)} ders kilitlendi, {len(serbest)} ders serbest. 'Kilitle ve yeniden üret' ile devam edin."


@transaction.atomic
def ogretmenleri_serbest_birak(r: UretimCalistirmasi, ogretmenler: list[str], gunler: list[str] | None = None,
                               sube_dahil: bool = True) -> str:
    """Kilitle-yeniden üret hazırlığı: tüm dersleri kilitler, seçilen öğretmenlerin derslerini açar.
    gunler verilirse yalnız o günlerdeki dersleri (ör. eski ve yeni boş/nöbet günü), yoksa hepsi.
    sube_dahil: açılan derslerin şubelerinin aynı günlerdeki (gunler verildiyse o günlerdeki) dersleri de açılır;
    ders yalnız öğretmenle değil şubeyle de yer değiştirdiğinden yer açmak için gerekir."""
    sec, gs = set(ogretmenler), set(gunler or [])
    if not sec:
        raise RuntimeError("En az bir öğretmen seçin.")
    hucreler = list(r.hucreler.exclude(gun=""))
    hedef = [h for h in hucreler if sec & set(h.ogretmen_listesi) and (not gs or h.gun in gs)]
    serbest = {h.etkinlik_id for h in hedef}
    ogr_n = len(serbest)
    if sube_dahil:
        cift = {(s, h.gun) for h in hedef for s in h.sube.split(",") if s}
        cift |= {(s, g) for (s, _) in set(cift) for g in gs}
        serbest |= {h.etkinlik_id for h in hucreler if any((s, h.gun) in cift for s in h.sube.split(",") if s)}
    r.hucreler.update(kilitli=True)
    r.hucreler.filter(etkinlik_id__in=serbest).update(kilitli=False)
    kim = ", ".join(sorted(sec)) if len(sec) <= 3 else f"{len(sec)} öğretmen"
    return (f"{kim}{' · ' + ', '.join(g for g in r.calisma.gunler if g in gs) if gs else ''}: "
            f"{len(serbest)} ders serbest ({ogr_n} öğretmen dersi"
            + (f", {len(serbest) - ogr_n} şube dersi" if sube_dahil else "")
            + f"), {len(hucreler) - len(serbest)} ders kilitli. Kuralları değiştirdiyseniz 'Kilitle ve yeniden üret' "
              "ile devam edin.")


def elle_tasi(r: UretimCalistirmasi, i: int, gun: str, saat: str) -> tuple[bool, str]:
    """Dersi (gun, saat)'e taşır; hedefte aynı şubenin aynı süreli dersi varsa yer değiştirir.
    Zorunlu ihlal artarsa uygulanmaz."""
    b = yukle(r)
    e = b.veri.etkinlik(i)
    if not e or gun not in b.veri.gunler or saat not in b.veri.saatler:
        return False, "Geçersiz hedef."
    H = {h: k for k, h in enumerate(b.veri.saatler)}
    if H[saat] + e.sure > len(b.veri.saatler):
        return False, f"{e.sure} saatlik ders {saat} başlayınca gün dışına taşar."
    eski = b.yer.get(i)
    if not eski or (eski[0], eski[1]) == (gun, saat):
        return False, "Değişiklik yok."
    _, sube = _dolu(b, b.yer)
    yeni = dict(b.yer)
    yeni[i] = (gun, saat, eski[2])
    takas = None
    for s in e.ogrenciler:
        diger = sube.get(s, {}).get((gun, H[saat]))
        if diger and diger != i:
            ed = b.veri.etkinlik(diger)
            if ed.sure == e.sure and b.yer[diger][1] == saat:
                takas = diger
                yeni[diger] = (eski[0], eski[1], b.yer[diger][2])
    once = b.denetim()
    sonra = b.denetim(yeni)
    yeni_hatalar = [h for h in sonra.hatalar if h not in once.hatalar]
    if len(sonra.hatalar) > len(once.hatalar):
        return False, "Uygulanmadı — " + "; ".join(yeni_hatalar[:3])
    tasima = [{"id": i, "gun": gun, "saat": saat}]
    if takas:
        tasima.append({"id": takas, "gun": eski[0], "saat": eski[1]})
    _tasimalari_yaz(r, tasima)
    ids = {t["id"] for t in tasima}                  # aynı dersleri taşıyan bekleyen öneriler eskidi
    for diger in r.oneriler.filter(durum="oneri"):
        if ids & {t["id"] for t in diger.degisiklik.get("tasima") or []}:
            diger.durum = "eskidi"
            diger.save()
    IyilestirmeOnerisi.objects.create(calistirma=r, tur="elle", durum="uygulandi",
                                      aciklama=f"{e.kisa()} → {gun} {saat}" + (f" (#{takas} ile yer değiştirdi)" if takas else ""),
                                      degisiklik={"tasima": tasima})
    uyari = len(sonra.bilgiler) - len(once.bilgiler)
    return True, ("Taşındı" + (" (şubenin dersiyle yer değiştirdi)" if takas else "")
                  + (f"; {uyari} yeni yumuşak kural ihlali" if uyari > 0 else "") + ".")


# ------------------------------------------------------------------ onay / yayın

def _activities_xml(yer: dict, hedef: Path) -> None:
    kok = ET.Element("Activities_Timetable")
    for i in sorted(yer):
        g, h, odalar = yer[i]
        a = ET.SubElement(kok, "Activity")
        ET.SubElement(a, "Id").text = str(i)
        ET.SubElement(a, "Day").text = g
        ET.SubElement(a, "Hour").text = h
        ET.SubElement(a, "Room").text = ""
        for o in odalar:
            ET.SubElement(a, "Real_Room").text = o
    agac = ET.ElementTree(kok)
    ET.indent(agac, space="  ")
    agac.write(hedef, encoding="UTF-8", xml_declaration=True)


def _baslangiclari_guncelle(fet: Path, yer: dict) -> None:
    raw = fet.read_bytes().decode("utf-8-sig")
    agac = ET.ElementTree(ET.fromstring(raw))
    for k in agac.getroot().iter("ConstraintActivityPreferredStartingTime"):
        i = int(k.findtext("Activity_Id", "0"))
        if i in yer and yer[i][0]:
            k.find("Preferred_Day").text = yer[i][0]
            k.find("Preferred_Hour").text = yer[i][1]
    agac.write(fet, encoding="UTF-8", xml_declaration=True)


def asil_yap(r: UretimCalistirmasi) -> UretimCalistirmasi | None:
    """İyileştirilmiş aday çatalı asıl üretimin yerine geçirir. Eski asıl ve kardeş çatallar arşive (eski) alınır;
    çözüm onayı ayrıca 'Onayla ve yayınla' ile yapılır. Dönen: yerine geçilen eski asıl."""
    if r.rol != "catal":
        raise RuntimeError("Yalnız çatal, asıl üretimin yerine geçebilir.")
    if not r.secili_deneme:
        raise RuntimeError("Önce çatalın bir denemesini içe alıp iyileştirin (Üretim → İçe al ve incele).")
    with transaction.atomic():
        eski = r.calisma.calistirmalar.filter(rol="asil").first()
        r.calisma.calistirmalar.filter(rol__in=("asil", "catal")).exclude(pk=r.pk).update(rol="eski")
        r.rol = "asil"
        r.save(update_fields=["rol"])
    return eski


def _kabul_adi(taban: str, var_mi) -> str:
    """Proje dizininde aynı ad varsa (aynı gün aynı deneme yeniden onaylanıyor) _v2, _v3… ekler: kabul edilmiş
    çözümün üzerine yazılmaz; önceki sürüm Çözümler'de durur, yeni onay run'ın onaylı çözümü olur."""
    ad, n = taban, 1
    while var_mi(ad):
        n += 1
        ad = f"{taban}_v{n}"
    return ad


def onayla_ve_yayinla(r: UretimCalistirmasi) -> str:
    """İncelenen programı çözüm olarak kaydedip proje dizinine kabul eder (Haftalık programlar, e-Okul ve
    sunucuya yayın ekranlarında görünür). Zorunlu ihlal varsa reddeder."""
    from timetableprogram.timetable.sonuclar import (BEKLEYEN_ONEKI, KabulHatasi, calisma_koku, cikti_koku, cozum_getir,
                                                   kabul_et)

    b = yukle(r)
    d = b.denetim()
    if d.hatalar:
        raise RuntimeError(f"{len(d.hatalar)} zorunlu kural ihlali var; önce giderin: {d.hatalar[0]}")
    kaynak_xml = uretim.deneme_xml(r, r.secili_deneme)
    if not kaynak_xml or kaynak_xml.parent.name.endswith("-highest"):
        raise RuntimeError("İncelenen deneme tam çözüm değil.")
    ad = kaynak_xml.parent.name
    calisma_adi = _kabul_adi(f"cozum_{datetime.now():%Y%m%d}_timetablekopru_c{r.calisma_id}_run{r.no}_{r.secili_deneme}",
                             lambda a: (cikti_koku() / a).exists())
    hedef = calisma_koku() / calisma_adi
    if hedef.exists():
        shutil.rmtree(hedef)
    tt = hedef / "timetables" / ad
    tt.mkdir(parents=True)
    run = Path(r.cikti_klasoru)
    for p in ["kurallar.json", "NobetciListesi.xlsx", "etkinlikler.json", "uretim.log"]:
        if (run / p).exists():
            shutil.copy2(run / p, hedef / p)
    hazir = uretim.hazir_fet(r)
    shutil.copy2(hazir, hedef / f"{hazir.stem}_kullanilan.fet")
    for p in kaynak_xml.parent.iterdir():
        if p.is_file() and not p.name.endswith(".html"):
            shutil.copy2(p, tt / p.name)
    _activities_xml(b.yer, tt / f"{ad}_activities.xml")
    _baslangiclari_guncelle(tt / f"{ad}_data_and_timetable.fet", b.yer)
    (hedef / "timetablekopru.json").write_text(json.dumps({
        "calisma": r.calisma.ad, "calisma_id": r.calisma_id, "calistirma": r.no, "deneme": r.secili_deneme,
        "elle_degisen": r.hucreler.filter(degisti=True).count(), "zaman": datetime.now().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    c = cozum_getir(BEKLEYEN_ONEKI + (tt.relative_to(calisma_koku())).as_posix())
    if not c:
        raise RuntimeError("Çözüm kaydedildi ama bulunamadı.")
    try:
        yol = kabul_et(c)
    except KabulHatasi as e:       # sayfa hata vermesin: ileti kullanıcıya gösterilir
        raise RuntimeError(str(e)) from e
    r.kabul_cozum = (yol.relative_to(yol.parent).as_posix() + f"/timetables/{ad}")
    r.save(update_fields=["kabul_cozum"])
    if r.rol == "catal":   # onaylanan çatal asıl üretimin yerine geçer
        asil_yap(r)
    cal = r.calisma
    cal.not_metni = f"run_{r.no} onaylandı ({calisma_adi})"
    cal.save()
    return calisma_adi


# ------------------------------------------------------------------ otomatik iyileştirme (takas / LNS)

def _is_dizinleri(r: UretimCalistirmasi) -> list[Path]:
    return sorted((Path(r.cikti_klasoru) / "otomatik").glob("iyi*"), key=lambda p: p.stat().st_mtime, reverse=True) \
        if (Path(r.cikti_klasoru) / "otomatik").exists() else []


def _kural_degisti(r: UretimCalistirmasi, bilgi: dict) -> bool:
    """İş başladıktan sonra kısıt / nöbet / Cuma namazı ayarı değişti mi? İş kurallarını başlarken kopyalar,
    sonraki değişiklik ona yansımaz."""
    from datetime import datetime
    degisiklik = r.calisma.kural_degisiklik
    if not degisiklik:
        return False
    ts = bilgi.get("baslangic_ts")
    if ts is None:
        try:
            ts = datetime.fromisoformat(bilgi["baslangic"]).timestamp()
        except (KeyError, ValueError):
            return False
    return degisiklik.timestamp() > ts


def calisma_iyilestirmesi_suren(calisma) -> list[int]:
    """Çalışmanın iyileştirmesi sürmekte olan çalıştırma numaraları."""
    return [r.no for r in calisma.calistirmalar.all() if otomatik_calisiyor(r)]


def otomatik_isler(r: UretimCalistirmasi) -> list[dict]:
    """Çalıştırmanın otomatik iyileştirme işleri (en yeni önce): dizin, ayarlar, durum, özet, sonuç xml."""
    import re
    out = []
    for d in _is_dizinleri(r):
        bilgi = json.loads((d / "is.json").read_text(encoding="utf-8")) if (d / "is.json").exists() else {}
        log = (d / "is.log").read_text(encoding="utf-8", errors="replace") if (d / "is.log").exists() else ""
        from timetableprogram import surec
        calisiyor = surec.canli(bilgi.get("pid"))
        xml = next(iter((d / "cozum" / "timetables").glob("*/*_activities.xml")), None) \
            if (d / "cozum" / "timetables").exists() else None
        if xml and xml.parent.name.endswith(("-highest", "-current")):
            xml = None
        ozet = re.search(r"^Özet: (.*)$", log, re.M)
        hata = re.search(r"^(CommandError: .*|.*Error: .*)$", log, re.M)
        if calisiyor:
            durum = "suruyor"
        elif xml:
            durum = "hazir"
        elif "İyileşme yok" in log:
            durum = "degismedi"
        else:
            durum = "hata"
        asama = json.loads((d / "asamalar.json").read_text(encoding="utf-8")) if (d / "asamalar.json").exists() else None
        out.append({"ad": d.name, "dizin": d, "bilgi": bilgi, "durum": durum,
                    "kural_degisti": _kural_degisti(r, bilgi), "ozet": ozet.group(1) if ozet else "",
                    "asamalar": asama,
                    "hata": hata.group(1) if hata else "", "xml": xml, "log": "\n".join(log.splitlines()[-120:]),
                    "alindi": bilgi.get("alindi", False), "deneme": bilgi.get("deneme", ""),
                    # aktif: sürüyor ya da içe alınmayı bekliyor; gerisi (alınmış, iyileşme yok, hata) geçmiştir
                    "aktif": durum == "suruyor" or (durum == "hazir" and not bilgi.get("alindi", False))})
    return out


def otomatik_calisiyor(r: UretimCalistirmasi) -> bool:
    return any(i["durum"] == "suruyor" for i in otomatik_isler(r))


AGRESIFLIKLER = [("dengeli", "Dengeli (4 sınıf)"), ("ince", "İnce (2–3 sınıf)"), ("agresif", "Agresif (5–6 sınıf)"),
                 ("uyarlamali", "Uyarlamalı (2→5, takılınca büyür)")]


def otomatik_baslat(r: UretimCalistirmasi, amac: str = "tumu", yontem: str = "takas", adim: int = 2_000_000,
                    tur: int = 10, paralel: int = 8, agirlik: dict | None = None,
                    asamalar: list[str] | None = None, agresiflik: str = "dengeli",
                    odak: list[str] | None = None, lns_adimlar: list[str] | None = None,
                    tavan: int | None = None, cok_baslangic: int = 1, kesif_tur: int = 2,
                    alt_sure: int | None = None, sinif_araligi: str | None = None) -> str:
    """Güncel yerleşimden (elle değişiklikler dahil) timetable_iyilestir işini arka planda başlatır.
    Zorunlu kurallar korunur; sonuç FET'e kilitli doğrulatılır. Sonuç 'içe al' ile tabloya gelir."""
    import os
    import re
    import subprocess
    import sys
    import time

    from django.conf import settings

    from timetableprogram import surec
    from timetableprogram.timetable.asamali import ASAMALAR, SIRA
    from timetableprogram.timetable.iyilestir import AMACLAR

    odak = [x for x in (odak or []) if x]
    if odak:   # öğretmen odaklı pencere azaltma: yalnız LNS, amaç pencere
        amac, yontem = "pencere", "lns"
        bilinmeyen = sorted(set(odak) - set(r.calisma.ogretmenler.values_list("ad", flat=True)))
        if bilinmeyen:
            raise RuntimeError("Öğretmen bulunamadı: " + ", ".join(bilinmeyen))
    if amac not in AMACLAR and amac != "asamali":
        raise RuntimeError("Bilinmeyen amaç.")
    if amac == "asamali":
        asamalar = [m for m in SIRA if m in (asamalar or [])]
        if not asamalar:
            raise RuntimeError("En az bir iyileştirme adımı seçin.")
    cok_baslangic, kesif_tur = max(1, cok_baslangic), max(1, kesif_tur)
    if yontem == "cpsat" and amac != "asamali":
        raise RuntimeError("CP-SAT yöntemi yalnız aşamalı iyileştirmede (tavan adımı) kullanılabilir.")
    if yontem != "lns":
        cok_baslangic = 1
    if cok_baslangic > 1 and cok_baslangic * kesif_tur >= tur:
        raise RuntimeError(f"Çok başlangıçlı arama: {cok_baslangic} × {kesif_tur} = {cok_baslangic * kesif_tur} keşif turu, "
                           f"LNS tur sayısı ({tur}) en az bir devam turu bırakmalı.")
    if otomatik_calisiyor(r) or uretim.calisan():
        raise RuntimeError("Bir üretim ya da iyileştirme zaten çalışıyor.")
    b = yukle(r)
    yap = json.loads(b.kurallar.read_text(encoding="utf-8"))
    if amac in AMACLAR and AMACLAR[amac][3] == "gerekli" and not (yap.get("genel") or {}).get("ogle_arasi"):
        raise RuntimeError("Bu amaç için Kısıtlar'da 'Öğle arası penceresi' tanımlı ve açık olmalı.")
    d = Path(r.cikti_klasoru) / "otomatik" / f"iyi_{datetime.now():%Y%m%d_%H%M%S}"
    d.mkdir(parents=True)
    run = Path(r.cikti_klasoru)
    for p in ["kurallar.json", "NobetciListesi.xlsx"]:
        if (run / p).exists():
            shutil.copy2(run / p, d / p)
    hazir = uretim.hazir_fet(r)
    uretim.kilitsiz_kopya(hazir, d / hazir.name)   # çatalın üretim kilitleri iyileştirmeyi engellemesin
    _activities_xml(b.yer, d / "kaynak_activities.xml")
    komut = [sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "timetable_iyilestir", str(d),
             str(d / "kaynak_activities.xml"), "--amac", amac, "--yontem", yontem, "--adim", str(adim),
             "--tur", str(tur), "--paralel", str(paralel),
             "--agresiflik", agresiflik if agresiflik in ("dengeli", "ince", "agresif", "uyarlamali") else "dengeli"]
    if amac == "asamali":
        komut += ["--asamalar", ",".join(asamalar)]
        lns_adimlar = [m for m in SIRA if m in (lns_adimlar or [])] if yontem in ("lns", "cpsat") else []
        if lns_adimlar:
            komut += ["--lns-adimlar", ",".join(lns_adimlar)]
        if tavan is not None:
            komut += ["--tavan", str(tavan)]
    if yontem == "cpsat" and sinif_araligi and re.fullmatch(r"\d{1,2},\d{1,2}", sinif_araligi):
        komut += ["--sinif-araligi", sinif_araligi]
    if yontem in ("lns", "cpsat") and alt_sure is not None:
        komut += ["--alt-sure", str(max(3, min(600, alt_sure)))]
    if cok_baslangic > 1:
        komut += ["--cok-baslangic", str(cok_baslangic), "--kesif-tur", str(kesif_tur)]
    for ad in odak:
        komut += ["--odak", ad]
    for k, v in (agirlik or {}).items():
        if v is not None and k in ("pencere", "denge", "uzun", "ogle"):
            komut += [f"--{k}-agirlik", str(v)]
    with open(d / "is.log", "w", encoding="utf-8") as log:
        p = subprocess.Popen(komut, cwd=settings.BASE_DIR, stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUNBUFFERED": "1"},
                             **surec.secenekler())
    (d / "is.json").write_text(json.dumps({
        "pid": p.pid, "amac": amac, "yontem": yontem, "adim": adim, "tur": tur,
        "amac_ad": ("Öğretmen odaklı pencere azaltma" if odak else AMACLAR[amac][0] if amac in AMACLAR else "Aşamalı iyileştirme"),
        "odak": odak,
        "asamalar": [ASAMALAR[m][0] for m in asamalar] if amac == "asamali" else [],
        "asama_kodlari": list(asamalar) if amac == "asamali" else [],
        "lns_adimlar": list(lns_adimlar or []) if amac == "asamali" else [],
        "deneme": r.secili_deneme, "baslangic_ts": time.time(),
        "paralel": paralel, "agresiflik": agresiflik, "tavan": tavan if amac == "asamali" else None,
        "cok_baslangic": cok_baslangic, "kesif_tur": kesif_tur,
        "alt_sure": alt_sure if yontem in ("lns", "cpsat") else None,
        "sinif_araligi": sinif_araligi if yontem == "cpsat" else None, "agirlik": agirlik or {}, "baslangic": datetime.now().isoformat(timespec="seconds"),
    }, ensure_ascii=False), encoding="utf-8")
    return d.name


def otomatik_durdur(r: UretimCalistirmasi, ad: str) -> None:
    from timetableprogram import surec
    for i in otomatik_isler(r):
        if i["ad"] == ad and i["durum"] == "suruyor":
            surec.durdur(i["bilgi"]["pid"])


@transaction.atomic
def kabul_cozumden_yukle(r: UretimCalistirmasi) -> tuple[str, int]:
    """Onaylanmış (kabul edilmiş) çözümü hücrelere geri yükler: önce o çözümün denemesi ham hâliyle içe alınır,
    sonra onaylı çözümdeki konumlar (iyileştirmeler/elle değişiklikler dahil) uygulanır. Kilit işaretleri sıfırlanır.
    Dönen: (deneme, iyileştirmeyle değişen ders sayısı)."""
    from timetableprogram.timetable.dogrulama import yerlesim_oku
    from timetableprogram.timetable.sonuclar import cozum_getir

    c = cozum_getir(r.kabul_cozum) if r.kabul_cozum else None
    if not c:
        raise RuntimeError("Bu üretimin onaylı çözümü bulunamadı.")
    xml = next(iter(sorted(c.dizin.glob("*_activities.xml"))), None)
    kok = next((p for p in [c.dizin, *c.dizin.parents] if (p / "timetablekopru.json").exists()), None)
    deneme = (json.loads((kok / "timetablekopru.json").read_text(encoding="utf-8")).get("deneme") if kok else "") or r.secili_deneme
    if not xml or not deneme:
        raise RuntimeError("Onaylı çözümün konum dosyası ya da deneme bilgisi yok.")
    uretim.ice_al(r, deneme)   # ham denemeyi yaz (hücreler ve öneriler yenilenir)
    yer = yerlesim_oku(xml)
    n = 0
    for h in r.hucreler.all():
        g, s, odalar = yer.get(h.etkinlik_id, ("", "", []))
        oda = ",".join(odalar)
        if g and (g, s, oda) != (h.gun, h.saat, h.derslik):
            h.gun, h.saat, h.derslik, h.degisti = g, s, oda, True
            h.save(update_fields=["gun", "saat", "derslik", "degisti"])
            n += 1
    IyilestirmeOnerisi.objects.create(calistirma=r, tur="elle", durum="uygulandi",
                                      aciklama=f"Onaylı çözümden geri yüklendi ({r.kabul_cozum.split('/')[0]}): "
                                               f"{deneme} üzerinde {n} ders yer değiştirmiş.", degisiklik={"geri_yukle": r.kabul_cozum})
    return deneme, n


@transaction.atomic
def otomatik_ice_al(r: UretimCalistirmasi, ad: str) -> int:
    """İyileştirilmiş (FET'in kilitli doğruladığı) yerleşimi hücrelere yazar. Kilit işaretleri korunur."""
    from timetableprogram.timetable.dogrulama import yerlesim_oku
    is_ = next((i for i in otomatik_isler(r) if i["ad"] == ad), None)
    if not is_ or is_["durum"] != "hazir":
        raise RuntimeError("Bu işin içe alınacak sonucu yok.")
    if is_["deneme"] and is_["deneme"] != r.secili_deneme:
        raise RuntimeError(f"Bu iş {is_['deneme']} denemesi için yapıldı; tabloda şu an {r.secili_deneme} var. "
                           f"Önce {is_['deneme']} denemesini içe alın ya da yedekten/onaylı çözümden geri yükleyin.")
    uretim.yedek_al(r, f"{ad} sonucu içe alınmadan önce")
    yer = yerlesim_oku(is_["xml"])
    n = 0
    for h in r.hucreler.all():
        g, s, odalar = yer.get(h.etkinlik_id, ("", "", []))
        oda = ",".join(odalar)
        if g and (g, s, oda) != (h.gun, h.saat, h.derslik):
            h.gun, h.saat, h.derslik, h.degisti = g, s, oda, True
            h.save(update_fields=["gun", "saat", "derslik", "degisti"])
            n += 1
    bilgi = dict(is_["bilgi"], alindi=True)
    (is_["dizin"] / "is.json").write_text(json.dumps(bilgi, ensure_ascii=False), encoding="utf-8")
    r.oneriler.filter(durum="oneri").update(durum="eskidi")
    IyilestirmeOnerisi.objects.create(calistirma=r, tur="elle", durum="uygulandi",
                                      aciklama=f"Otomatik iyileştirme ({bilgi.get('amac_ad')}, {bilgi.get('yontem')}): "
                                               f"{n} ders yer değiştirdi. {is_['ozet']}"[:400],
                                      degisiklik={"otomatik": ad})
    return n
