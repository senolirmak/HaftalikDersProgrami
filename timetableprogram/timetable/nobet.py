"""
Nöbet çizelgesi: Excel'den okuma, .fet'e nöbet kısıtları ekleme, sonuçta nöbetçi dağılımı raporu.

Kurallar (okul isteği):
  * Nöbetçi öğretmenin nöbet gününde kendi kısıtları devre dışı: o güne düşen
    "müsait değil" saatleri kaldırılır. Kaldırılan saatler öğretmenin "nöbet günü en az"
    kısıtının açıklamasına yazılır (iz); dosya yeniden hazırlanırken ya da çalışmaya içe
    alınırken `acilan_kapalilari_geri_yukle` bu izden saatleri geri koyar. İz olmadan, nöbet
    günü değişen öğretmenin eski nöbet günündeki kapalı saatleri kalıcı olarak kaybolurdu.
  * Nöbet gününde en az `min_ders`, en fazla `max_ders` ders saati
    (ActivitiesOccupyMin/MaxTimeSlotsFromSelection, seçim = nöbet gününün tüm saatleri).
  * O günün nöbetçilerinin boş saatleri düzenli dağılsın: her ders saatinde en az
    `en_az_bos` nöbetçi derste olmasın (ActivitiesMaxSimultaneousInSelectedTimeSlots).

FET eşzamanlılığı *etkinlik* sayısıyla ölçer; birden fazla nöbetçinin birlikte girdiği
etkinlik (ör. BEDEN/GÖRSEL/MÜZİK) birden çok nöbetçiyi meşgul eder. Bu fazlalık için
sınır güvenli tarafta kalacak şekilde düşürülür.
"""

from __future__ import annotations

import functools
import itertools
import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .donusum import ETIKET, DonusumRaporu, _alt, ogretmen_kapali_ekle, yorum_metni
from .veri import TimetableVeri

NOBET_ETIKETI = f"{ETIKET}: nöbet"
ACILAN_ONEKI = "nöbet günü açılan kapalı saatler: "
_NOBET_MIN_YORUM = re.compile(r"^(?P<ad>.+) (?P<gun>\S+) en az \d+ ders"
                              r"(?:; nöbet günü açılan kapalı saatler:\s*(?P<saatler>.*))?$")


def onceki_nobet_bilgisi(kok: ET.Element) -> dict[str, tuple[str, list[str] | None]]:
    """Önceki hazırlamanın nöbet izleri: öğretmen -> (nöbet günü, açılan kapalı saat adları).
    Saat listesi None: iz yok (bu özellikten önce hazırlanmış dosya); []: o gün kapalı saati yoktu."""
    out: dict[str, tuple[str, list[str] | None]] = {}
    on = NOBET_ETIKETI + ": "
    for k in kok.find("Time_Constraints_List").findall("ConstraintActivitiesOccupyMinTimeSlotsFromSelection"):
        y = yorum_metni(k)
        if not y.startswith(on):
            continue
        m = _NOBET_MIN_YORUM.match(y[len(on):])
        if m:
            saatler = m.group("saatler")
            iz = [x.strip() for x in saatler.split("|") if x.strip()] if saatler is not None else None
            out[m.group("ad")] = (m.group("gun"), iz)
    return out


def acilan_kapalilari_geri_yukle(veri: TimetableVeri, rapor: DonusumRaporu) -> tuple[int, list[str]]:
    """Önceki hazırlamanın nöbet gününde açtığı kapalı saatleri geri koyar.
    Döndürür: (geri konan saat sayısı, izi olmayan nöbetçiler)."""
    n, izsiz = 0, []
    for t, (gun, saatler) in sorted(onceki_nobet_bilgisi(veri.kok).items()):
        if saatler is None:
            izsiz.append(t)
            continue
        if saatler and t in veri.ogretmenler:
            ogretmen_kapali_ekle(veri, t, gun, saatler, rapor)
            n += len(saatler)
    if n:
        rapor.ekle(f"Önceki nöbet günlerinde açılmış {n} kapalı saat geri konuldu.")
    return n, izsiz


@dataclass
class NobetGorevi:
    gun: str
    ogretmen: str
    yer: str


def nobet_oku(xlsx: str | Path, sayfa: str | None = None) -> list[NobetGorevi]:
    """Başlıkları 'Gün', 'Adı Soyadı', 'Nöbet Yeri' olan sayfayı okur."""
    import openpyxl

    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    sayfalar = [wb[sayfa]] if sayfa else wb.worksheets
    for ws in sayfalar:
        satirlar = list(ws.iter_rows(values_only=True))
        if not satirlar:
            continue
        baslik = [str(c or "").strip().lower() for c in satirlar[0]]
        try:
            ig, io = baslik.index("gün"), baslik.index("adı soyadı")
        except ValueError:
            continue
        iy = baslik.index("nöbet yeri") if "nöbet yeri" in baslik else None
        return [NobetGorevi(str(r[ig]).strip(), str(r[io]).strip(),
                            str(r[iy] or "").strip() if iy is not None else "")
                for r in satirlar[1:] if r[ig] and r[io]]
    raise ValueError(f"{xlsx}: 'Gün' ve 'Adı Soyadı' başlıklı sayfa bulunamadı.")


def gunlere_gore(nobet: list[NobetGorevi]) -> dict[str, list[str]]:
    d: dict[str, list[str]] = defaultdict(list)
    for n in nobet:
        d[n.gun].append(n.ogretmen)
    return dict(d)


def nobet_dogrula(veri: TimetableVeri, nobet: list[NobetGorevi]) -> list[str]:
    hatalar = []
    gorulen: dict[str, str] = {}
    for n in nobet:
        if n.gun not in veri.gunler:
            hatalar.append(f"Bilinmeyen gün: {n.gun} ({n.ogretmen})")
        if n.ogretmen not in veri.ogretmenler:
            hatalar.append(f".fet'te olmayan öğretmen: {n.ogretmen}")
        if n.ogretmen in gorulen and gorulen[n.ogretmen] != n.gun:
            hatalar.append(f"{n.ogretmen} birden fazla günde nöbetçi: {gorulen[n.ogretmen]}, {n.gun}")
        gorulen[n.ogretmen] = n.gun
    return hatalar


def _secili_slotlar(k: ET.Element, gun: str, saatler: list[str]):
    _alt(k, "Number_of_Selected_Time_Slots", str(len(saatler)))
    for s in saatler:
        ts = ET.SubElement(k, "Selected_Time_Slot")
        _alt(ts, "Selected_Day", gun)
        _alt(ts, "Selected_Hour", s)


def _secim_kisiti(veri: TimetableVeri, tur: str, idler: list[int], gun: str,
                  sayi_etiketi: str, sayi: int, yorum: str, saatler: list[str] | None = None) -> ET.Element:
    k = ET.SubElement(veri.kok.find("Time_Constraints_List"), tur)
    _alt(k, "Weight_Percentage", "100")
    _alt(k, "Number_of_Activities", str(len(idler)))
    for i in idler:
        _alt(k, "Activity_Id", str(i))
    _secili_slotlar(k, gun, saatler or veri.saatler)
    _alt(k, sayi_etiketi, str(sayi))
    _alt(k, "Active", "true")
    _alt(k, "Comments", f"{NOBET_ETIKETI}: {yorum}")
    return k


def onceki_nobet_kisitlarini_sil(veri: TimetableVeri) -> int:
    n = 0
    for liste in (veri.kok.find("Time_Constraints_List"), veri.kok.find("Space_Constraints_List")):
        for k in list(liste):
            if yorum_metni(k).startswith(NOBET_ETIKETI + ":"):
                liste.remove(k)
                n += 1
    return n


def ortak_kumeler(etkinlikler) -> set[frozenset[str]]:
    """Birden çok öğretmenin birlikte girdiği etkinliklerin öğretmen kümeleri (BE/GS ekipleri)."""
    return {frozenset(e.ogretmenler) for e in etkinlikler if len(set(e.ogretmenler)) > 1}


def ortak_fazlalik(kumeler, nobetciler: set[str]) -> int:
    """O günün nöbetçileri için ortak ders payı: aynı saatte birlikte derste olabilecek ekiplerin
    etkinlik sayısının üstüne yarattığı en büyük 'fazla meşgul nöbetçi'. Boş nöbetçi sınırı bu kadar düşer
    (günün bütün saatlerinde: FET'in eş zamanlılık kısıtı etkinlik sayar, öğretmen değil)."""
    return _en_buyuk_fazla(frozenset(frozenset(k & nobetciler) for k in kumeler if len(k & nobetciler) > 1))


@functools.lru_cache(maxsize=4096)
def _en_buyuk_fazla(kumeler: frozenset) -> int:
    kumeler = list(kumeler)
    en_iyi = 0
    for r in range(1, len(kumeler) + 1):
        for secim in itertools.combinations(kumeler, r):
            birlesim = set().union(*secim)
            if len(birlesim) == sum(len(k) for k in secim):      # öğretmen çakışması yok
                en_iyi = max(en_iyi, sum(len(k) - 1 for k in secim))
    return en_iyi


def _ortak_fazlalik(etkinlikler, nobetciler: set[str]) -> int:
    return ortak_fazlalik(ortak_kumeler(etkinlikler), nobetciler)


def _saat_araligi(saatler: list[str], tum: list[str]) -> str:
    """['5. Ders', '6. Ders', '8. Ders'] -> '5-6, 8' (ardışık saatler aralık olarak)."""
    no = sorted(tum.index(h) + 1 for h in saatler)
    parca, bas = [], no[0]
    for a, b in zip(no, no[1:] + [None]):
        if b != a + 1:
            parca.append(f"{bas}-{a}" if a > bas else f"{a}")
            bas = b
    return ", ".join(parca)


def nobet_kisitlarini_uygula(veri: TimetableVeri, nobet: list[NobetGorevi], rapor: DonusumRaporu,
                             min_ders: int = 3, max_ders: int = 4,
                             en_az_bos: int | None = None,
                             istisnalar: dict[str, tuple[int, int]] | None = None,
                             saat_bazli_bos: dict[int, int] | None = None,
                             kapali_kalan: dict[str, dict[str, set[str]]] | None = None,
                             gun_saat_bos: dict[str, dict[int, int]] | None = None) -> None:
    """istisnalar: {öğretmen: (min_ders, max_ders)} — o öğretmen için genel 3-4 yerine.
    saat_bazli_bos: {saat no: en az boş nöbetçi} — o saatler için en_az_bos yerine (ör. {7: 3, 8: 3}).
    kapali_kalan: {öğretmen: {gün: {saat adı}}} — nöbet günü de kapalı kalan saatler (Cuma namazı; sonraki
    adımda eklenir). O saatte nöbetçi okulda değildir: boş sayılmaması için o saatin eş zamanlılık sınırı düşer.
    gun_saat_bos: {gün: {saat no: en az boş nöbetçi}} — o gün+saat için saat_bazli_bos/en_az_bos yerine (kapsama istisnası)."""
    istisnalar = istisnalar or {}

    def sinir(t: str) -> tuple[int, int]:
        return istisnalar.get(t, (min_ders, max_ders))

    silinen = onceki_nobet_kisitlarini_sil(veri)
    if silinen:
        rapor.ekle(f"Önceki {silinen} nöbet kısıtı silindi (yeniden üretiliyor).")

    nobet_gunu = {n.ogretmen: n.gun for n in nobet}

    # 1) Nöbet gününe düşen "müsait değil" saatlerini kaldır (iz için sakla)
    acilan: dict[str, list[str]] = {}
    tl = veri.kok.find("Time_Constraints_List")
    for k in list(tl.findall("ConstraintTeacherNotAvailableTimes")):
        t = k.findtext("Teacher", "").strip()
        gun = nobet_gunu.get(t)
        if not gun:
            continue
        kaldirilan = [x for x in k.findall("Not_Available_Time") if x.findtext("Day", "").strip() == gun]
        if not kaldirilan:
            continue
        acilan.setdefault(t, []).extend(x.findtext("Hour", "").strip() for x in kaldirilan)
        for x in kaldirilan:
            k.remove(x)
        kalan = len(k.findall("Not_Available_Time"))
        if kalan == 0:
            tl.remove(k)
        else:
            k.find("Number_of_Not_Available_Times").text = str(kalan)
        rapor.ekle(f"  {t}: nöbet günü {gun} için {len(kaldirilan)} müsait değil saati kaldırıldı "
                   f"({', '.join(x.findtext('Hour') for x in kaldirilan)}).")

    # 2) Öğretmen başına nöbet gününde min/max ders saati
    ogretmen_etk: dict[str, list] = defaultdict(list)
    for e in veri.aktif_etkinlikler:
        for t in e.ogretmenler:
            ogretmen_etk[t].append(e)
    for n in nobet:
        idler = [e.id for e in ogretmen_etk.get(n.ogretmen, [])]
        if not idler:
            rapor.ekle(f"  UYARI: {n.ogretmen} için etkinlik yok, nöbet ders sınırı eklenmedi.")
            continue
        mn, mx = sinir(n.ogretmen)
        _secim_kisiti(veri, "ConstraintActivitiesOccupyMinTimeSlotsFromSelection", idler, n.gun,
                      "Min_Number_of_Occupied_Time_Slots", mn,
                      f"{n.ogretmen} {n.gun} en az {mn} ders; {ACILAN_ONEKI}{'|'.join(acilan.get(n.ogretmen, []))}")
        _secim_kisiti(veri, "ConstraintActivitiesOccupyMaxTimeSlotsFromSelection", idler, n.gun,
                      "Max_Number_of_Occupied_Time_Slots", mx, f"{n.ogretmen} {n.gun} en fazla {mx} ders")
        if n.ogretmen in istisnalar:
            rapor.ekle(f"  İSTİSNA: {n.ogretmen} nöbet günü {n.gun}: {mn}-{mx} ders.")
    rapor.ekle(f"{len(nobet)} nöbetçi için nöbet gününde {min_ders}-{max_ders} ders saati kısıtı eklendi.")

    # 3) Gün başına: her saatte en az K nöbetçi boşta
    for gun, ogretmenler in gunlere_gore(nobet).items():
        N = len(ogretmenler)
        toplam_max = sum(sinir(t)[1] for t in ogretmenler)
        K = en_az_bos if en_az_bos is not None else N - (math.ceil(toplam_max / len(veri.saatler)) + 1)
        etk = {e.id: e for t in ogretmenler for e in ogretmen_etk.get(t, [])}
        fazla = _ortak_fazlalik(etk.values(), set(ogretmenler))
        en_fazla_etk = N - K - fazla
        alt_sinir = math.ceil(sum(sinir(t)[0] for t in ogretmenler) / len(veri.saatler))   # ortalama derste olan nöbetçi
        if en_fazla_etk < alt_sinir:
            rapor.ekle(f"  UYARI {gun}: en az {K} boş nöbetçi istenirse saat başına en fazla {en_fazla_etk} "
                       f"etkinlik kalıyor; {N} nöbetçi × en az {min_ders} ders için yetersiz olabilir.")
        # O saatte kapalı kalan (okulda olmayan) nöbetçi sayısı: derste olmasa da boş nöbetçi sayılmaz
        disarda = {h: sum(1 for t in ogretmenler if h in (kapali_kalan or {}).get(t, {}).get(gun, ()))
                   for h in veri.saatler}
        # Saatleri eşiklerine göre grupla; her grup için ayrı eş zamanlılık kısıtı
        gruplar: dict[tuple[int, int], list[str]] = defaultdict(list)
        for i, h in enumerate(veri.saatler, 1):
            esik_i = ((gun_saat_bos or {}).get(gun) or {}).get(i, (saat_bazli_bos or {}).get(i, K))
            gruplar[(esik_i, disarda[h])].append(h)
        for (k_bos, dis), saatler in sorted(gruplar.items(), key=lambda x: (-x[0][0], x[0][1])):
            sinir_etk = max(0, N - k_bos - fazla - dis)
            aralik = f"{_saat_araligi(saatler, veri.saatler)}. saat" if len(gruplar) > 1 else "her saatte"
            ek = f", {dis} nöbetçi Cuma namazında" if dis else ""
            _secim_kisiti(veri, "ConstraintActivitiesMaxSimultaneousInSelectedTimeSlots", sorted(etk), gun,
                          "Max_Number_of_Simultaneous_Activities", sinir_etk,
                          f"{gun} {N} nöbetçi, {aralik} en az {k_bos} boşta (ortak ders payı {fazla}{ek})",
                          saatler=saatler)
            rapor.ekle(f"  {gun}: {N} nöbetçi -> {aralik} en az {k_bos} nöbetçi boşta "
                       f"(saat başına en fazla {sinir_etk} nöbetçi etkinliği, ortak ders payı {fazla}{ek}).")


def nobet_dagilimi(veri: TimetableVeri, nobet: list[NobetGorevi], yerlesimler: dict) -> dict:
    """Üretilen programda (gün, saat) -> boştaki nöbetçiler; öğretmen -> nöbet günü ders saati.

    yerlesimler: {etkinlik_id: Yerlesim(gun, saat)} (calistirici.yerlesimleri_oku çıktısı).
    """
    from .nobet_dagitim import musait_olmayanlar
    na = musait_olmayanlar(veri)   # hazır dosyada nöbet günü yalnız kapalı kalanlar (ör. Cuma namazı) durur
    saat_idx = {s: i for i, s in enumerate(veri.saatler)}
    derste: dict[tuple[str, str], set[str]] = defaultdict(set)
    for id_, y in yerlesimler.items():
        e = veri.etkinlik(id_)
        if not e or not y.gun or y.saat not in saat_idx:
            continue
        for d in range(e.sure):
            i = saat_idx[y.saat] + d
            if i < len(veri.saatler):
                for t in e.ogretmenler:
                    derste[(y.gun, veri.saatler[i])].add(t)
    bos: dict[tuple[str, str], list[str]] = {}
    ders_sayisi: dict[str, int] = {}
    for gun, ogretmenler in gunlere_gore(nobet).items():
        for s in veri.saatler:
            bos[(gun, s)] = [t for t in ogretmenler if t not in derste[(gun, s)] and (gun, s) not in na[t]]
        for t in ogretmenler:
            ders_sayisi[t] = sum(1 for s in veri.saatler if t in derste[(gun, s)])
    return {"bos": bos, "ders_sayisi": ders_sayisi}


def nobet_on_kontrol(veri: TimetableVeri, nobet: list[NobetGorevi], min_ders: int, max_ders: int,
                     istisnalar: dict[str, tuple[int, int]] | None = None) -> list[str]:
    """Kesin imkânsızlıklar:
    * ders blokları nöbet gününde min..max saat oluşturamıyor;
    * nöbet gününe en fazla max ders düşerse kalan yük diğer günlerin müsait saatlerine sığmıyor.
    """
    from .analiz import analiz_et

    istisnalar = istisnalar or {}
    od = analiz_et(veri).ogretmenler
    uyarilar = []
    for n in nobet:
        min_ders_t, max_ders_t = istisnalar.get(n.ogretmen, (min_ders, max_ders))
        o = od.get(n.ogretmen)
        if o and o.yuk:
            diger = sorted((s for g, s in o.musait_gun_saat.items() if g != n.gun), reverse=True)
            if o.max_gun:
                diger = diger[: o.max_gun - 1]
            if o.yuk - max_ders_t > sum(diger):
                uyarilar.append(
                    f"{n.ogretmen} ({n.gun}): yük {o.yuk} saat; nöbet gününe en fazla {max_ders_t} düşerse "
                    f"kalan {o.yuk - max_ders_t} saat diğer günlere sığmıyor (müsait {sum(diger)}: {diger}). "
                    f"En az {o.yuk - sum(diger)} ders nöbet gününe düşmeli.")
        min_ders, max_ders_g = min_ders_t, max_ders_t
        bloklar = [e.sure for e in veri.aktif_etkinlikler if n.ogretmen in e.ogretmenler]
        toplamlar = {sum(c) for r in range(1, len(bloklar) + 1)
                     for c in itertools.combinations(sorted(bloklar), r)} if len(bloklar) <= 16 else None
        if toplamlar is not None and not any(min_ders <= t <= max_ders_g for t in toplamlar):
            uyarilar.append(f"{n.ogretmen} ({n.gun}): ders blokları {sorted(bloklar, reverse=True)} ile "
                            f"nöbet gününde {min_ders}-{max_ders_g} saat oluşturulamaz.")
        if sum(bloklar) < min_ders:
            uyarilar.append(f"{n.ogretmen}: toplam yükü {sum(bloklar)} saat < {min_ders}.")
    return uyarilar
