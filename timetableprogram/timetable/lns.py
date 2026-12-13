"""
Geniş komşuluk araması (LNS): geçerli bir programı FET'i küçük alt problemlerde çalıştırarak iyileştirir.

Her turda birkaç sınıfın tüm dersleri serbest bırakılır, geri kalan dersler mevcut yerlerine
sabitlenir (ConstraintActivityPreferredStartingTime %100) ve FET yalnızca serbest dersleri, .fet'teki
tüm kurallarla (günlük yük sınırları dahil) yeniden yerleştirir. Sonuç iyilestir._Durum puanıyla
karşılaştırılır; daha iyiyse yeni program olur. Paralel denemeler farklı sınıf kümeleriyle yapılır.
"""

from __future__ import annotations

import random
import shutil
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .calistirici import calistir
from .dogrulama import yerlesim_oku
from .asamali import hedef_ogretmenler, hedef_siniflar
from .iyilestir import TAVAN, _Durum
from .nobet import NobetGorevi
from .veri import TimetableVeri


@dataclass
class LnsSonucu:
    yer: dict
    baslangic: float
    bitis: float
    gecmis: list[str] = field(default_factory=list)


def _puan_yaz(p: float) -> str:
    """1e12 ve üstü, zorunlu/korunan kural ihlali cezasıdır; günlükte ihlal sayısı ve yumuşak puan ayrı yazılır."""
    if p < 1e11:
        return f"{p:.2f}"
    ihlal = round(p / 1e12)
    return f"{ihlal} ihlal + {p - ihlal * 1e12:.2f}"


def _alt_problem_yaz(kaynak: Path, yer: dict, serbest: set[int], hedef: Path,
                     bosluk_siniri: dict[str, int] | None = None) -> None:
    """bosluk_siniri: {öğretmen: en fazla haftalık boşluk}; odaklı iyileştirmede alt probleme %100 kısıt olarak
    eklenir (FET ancak o öğretmenin boşluğunu azaltan yerleşimleri kabul eder; çözülemezse tur sonuç vermez).
    FET öğretmen boşluk kısıtlarını yalnız %100 ağırlıkla kabul eder (yumuşak sınır mümkün değildir)."""
    raw = kaynak.read_bytes()
    agac = ET.ElementTree(ET.fromstring(raw.decode("utf-8-sig")))
    liste = agac.getroot().find("Time_Constraints_List")
    for i, (g, h, _) in yer.items():
        if i in serbest:
            continue
        k = ET.SubElement(liste, "ConstraintActivityPreferredStartingTime")
        for etiket, deger in (("Weight_Percentage", "100"), ("Activity_Id", str(i)), ("Preferred_Day", g),
                              ("Preferred_Hour", h), ("Permanently_Locked", "true"), ("Active", "true"),
                              ("Comments", "timetableokul: lns sabit")):
            ET.SubElement(k, etiket).text = deger
    for t, sinir in (bosluk_siniri or {}).items():
        k = ET.SubElement(liste, "ConstraintTeacherMaxGapsPerWeek")
        for etiket, deger in (("Weight_Percentage", "100"), ("Teacher", t), ("Max_Gaps", str(sinir)), ("Active", "true"),
                              ("Comments", "timetableokul: odak boşluk sınırı")):
            ET.SubElement(k, etiket).text = deger
    hedef.parent.mkdir(parents=True, exist_ok=True)
    agac.write(hedef, encoding="utf-8", xml_declaration=True)


def _tavan_siniri(d: _Durum, serbest: set[int], tavan: int, rnd: random.Random,
                  odak_olasilik: float = 0.5) -> dict[str, int]:
    """Tavan (öğretmen başına en çok `tavan` pencere) amaçlı LNS alt problemi için sert boşluk sınırları. FET boşluk
    kısıtını yalnız %100 ağırlıkla kabul eder, yumuşak sınır olmaz. Serbest bırakılan derslerin her öğretmeni için sınır
    max(tavan, güncel boşluk): kimse tavanı aşan yeni boşluk edinmez (mevcut durum bunu sağladığı için çözüm vardır).
    Olasılıkla (odak_olasilik) tavanı aşan bir öğretmen (aşan kısmın karesiyle orantılı) için sınır güncel boşluğunun
    1 altı yapılır: FET onu azaltmaya zorlanır, ama çoğu zaman çözümsüz kalır; bu yüzden her alt problemde konmaz."""
    ogr = sorted({t for i in serbest for t in d.akt[i].ogretmenler if t in d.ogr})
    bos = {t: d.timetable_bosluk(t) for t in ogr}
    sinir = {t: max(tavan, bos[t]) for t in ogr}
    asan = [t for t in ogr if bos[t] > tavan]
    if asan and rnd.random() < odak_olasilik:
        h = rnd.choices(asan, weights=[(bos[t] - tavan) ** 2 for t in asan])[0]
        sinir[h] = bos[h] - 1
    return sinir


def _sinif_sec(d: _Durum, veri: TimetableVeri, rnd: random.Random, sinif_sayisi: int,
               pencere_odak: bool = False, tavan: int = 0) -> set[str]:
    """Sorunlu bir öğretmenin sınıflarından + rastgele sınıflardan küme seç. pencere_odak: zorunlu ihlal yoksa öğretmen,
    haftalık pencere sayısının karesiyle orantılı çekilir (en çok boşluğu olan öğretmenlere odaklanır).
    tavan: verilirse yalnız bu sayıdan fazla penceresi olanlar, aşan kısmın karesiyle orantılı çekilir."""
    puanlar = []
    zorunlu = []
    for t in veri.ogretmenler:
        z, y = d.ogretmen_puani(t)
        puanlar.append((d.Z * z + y, t))
        if z:
            zorunlu.append(t)
    puanlar.sort(reverse=True)
    pencereli = [(t2, d.pencere_sayisi(t2)) for t2 in veri.ogretmenler if d.ogr[t2]] if pencere_odak and not zorunlu else []
    pencereli = [(t2, n - tavan) for t2, n in pencereli if n > tavan]
    if pencereli:
        t = rnd.choices([t2 for t2, _ in pencereli], weights=[n * n for _, n in pencereli])[0]
    else:
        t = rnd.choice(zorunlu) if zorunlu else rnd.choice(puanlar[:15])[1]
    siniflar = sorted({s for i, e in d.akt.items() if t in e.ogretmenler for s in e.ogrenciler})
    rnd.shuffle(siniflar)
    secim = set(siniflar[: max(1, sinif_sayisi - 1)])
    tum = sorted({s for e in d.akt.values() for s in e.ogrenciler})
    while len(secim) < sinif_sayisi:
        secim.add(rnd.choice(tum))
    return secim


def _sinif_sec_odak(d: _Durum, rnd: random.Random, sinif_sayisi: int, odak: set[str]) -> set[str]:
    """Odak öğretmen(ler)in sınıflarından bir kısmı + bu sınıflarla öğretmen paylaşan komşu sınıflar serbest bırakılır:
    pencereyi kapatmak için odak öğretmenin derslerinin yanı sıra ona bağlı komşu sınıfların da oynaması gerekir."""
    kendi = sorted({s for e in d.akt.values() if odak & set(e.ogretmenler) for s in e.ogrenciler})
    secim = set(rnd.sample(kendi, k=min(len(kendi), max(1, (sinif_sayisi + 1) // 2)))) if kendi else set()
    tum = sorted({s for e in d.akt.values() for s in e.ogrenciler})
    while len(secim) < min(sinif_sayisi, len(tum)):
        komsu = {s for e in d.akt.values() if set(e.ogrenciler) & secim for t2 in e.ogretmenler
                 for e2 in d.akt.values() if t2 in e2.ogretmenler for s in e2.ogrenciler} - secim
        secim.add(rnd.choice(sorted(komsu) if komsu and rnd.random() < 0.8 else sorted(set(tum) - secim)))
    return secim


def _sinif_sec_hedefli(d: _Durum, veri: TimetableVeri, rnd: random.Random, sinif_sayisi: int,
                       tavan: int = 0, taban: float = 0.15) -> set[str] | None:
    """Hedefli komşuluk: sınıf ağırlığı, o sınıfta dersi olan ve pencere sayısı `tavan`'ı aşan öğretmenlerin
    (aşan kısmın karesi) x (öğretmenin dersleri içinde o sınıfın payı) toplamıdır. Sınıflar bu ağırlıkla, yerine
    koymadan (Efraimidis-Spirakis anahtarı u**(1/w)) çekilir. Çeşitlilik için her sınıfa ortalama ağırlığın `taban`
    oranı kadar sabit ağırlık eklenir. Tavanı aşan öğretmen yoksa None döner (çağıran varsayılan seçime düşer)."""
    agirlik = hedef_siniflar(d, hedef_ogretmenler(d, olcut="tavan", tavan=tavan))
    if not agirlik:
        return None
    tum = sorted({s for e in d.akt.values() for s in e.ogrenciler})
    ort = sum(agirlik.values()) / len(tum)
    w = {s: agirlik.get(s, 0.0) + taban * ort for s in tum}
    anahtar = sorted(tum, key=lambda s: rnd.random() ** (1.0 / w[s]), reverse=True)
    return set(anahtar[:min(sinif_sayisi, len(tum))])


def _sinif_sec_cesitli(d: _Durum, veri: TimetableVeri, rnd: random.Random, sinif_sayisi: int,
                       denenen: set) -> set[str]:
    """Takılma tetiklenince kullanılan çeşitli seçim: (1) öğretmen, puanı ağırlık olacak biçimde TÜM pencereli
    öğretmenler arasından çekilir (hep en sorunlular değil); (2) kümeye rastgele değil, bu sınıfların öğretmenlerinin
    paylaştığı komşu sınıflar eklenir (birbirine bağlı sınıflar yer değiştirebilir); (3) daha önce denenmiş kümeler
    (denenen) atlanır."""
    adaylar = [(d.ogretmen_puani(t), t) for t in veri.ogretmenler]
    agirlik = [(1 + 100 * z + y) for (z, y), _ in adaylar]
    for _ in range(30):
        t = rnd.choices([t for _, t in adaylar], weights=agirlik)[0]
        secim = set(rnd.sample(sorted({s for e in d.akt.values() if t in e.ogretmenler for s in e.ogrenciler}),
                               k=1))
        while len(secim) < sinif_sayisi:
            komsu = {s for e in d.akt.values() if set(e.ogrenciler) & secim for t2 in e.ogretmenler
                     for e2 in d.akt.values() if t2 in e2.ogretmenler for s in e2.ogrenciler} - secim
            tum = sorted({s for e in d.akt.values() for s in e.ogrenciler} - secim)
            secim.add(rnd.choice(sorted(komsu) if komsu and rnd.random() < 0.8 else tum))
        k = frozenset(secim)
        if k not in denenen:
            denenen.add(k)
            return set(secim)
    return set(secim)


def _puan_ayir(dm: "_Durum", dy: "_Durum") -> str:
    """Aday çözümün puan farkını (yeni − mevcut) bileşenlerine ayırır; günlükte reddin nedenini gösterir.
    Bileşenler: pencere, günlük denge, gün saatlerinin karesi, 7-8 saatlik gün; kalan 'diğer' (öğle, nöbet,
    grup ve en az gün gibi terimler). Pencere artan/azalan öğretmenler ayrıca sayılır."""
    if dm.seviye:      # aşamalı ölçüt kipinde ayrıştırma tanımlı değil
        return ""
    f = {"pencere": 0.0, "denge": 0.0, "gün²": 0.0, "7-8 saat": 0.0}
    artan, azalan = {}, {}
    for t in dm.v.ogretmenler:
        if t not in dm.ogr or t not in dy.ogr:
            continue
        bm, by = sum(dm._gun_bosluklari(t).values()), sum(dy._gun_bosluklari(t).values())
        f["pencere"] += dm.w_pencere * (by - bm)
        if by > bm:
            artan[t] = by - bm
        elif by < bm:
            azalan[t] = bm - by
        xm, xy = dm.gunluk(t), dy.gunluk(t)
        cm, cy = [x for x in xm.values() if x], [x for x in xy.values() if x]
        f["denge"] += dm.w_denge * ((max(cy) - min(cy) if cy else 0) - (max(cm) - min(cm) if cm else 0))
        f["gün²"] += 0.1 * (sum(x * x for x in xy.values()) - sum(x * x for x in xm.values()))
        if dm.w_uzun:
            f["7-8 saat"] += dm.w_uzun * (sum(1 for x in xy.values() if x >= 7) - sum(1 for x in xm.values() if x >= 7))
    toplam = dy.toplam() - dm.toplam()
    f["diğer"] = toplam - sum(f.values())
    parca = [f"{ad} {v:+.1f}" for ad, v in f.items() if abs(v) >= 0.05]
    if not parca:
        return ""
    ek = ""
    if artan:
        ek += "; pencere artan: " + ", ".join(f"{t} +{n}" for t, n in sorted(artan.items(), key=lambda x: -x[1])[:4])
    if azalan:
        ek += "; azalan: " + ", ".join(f"{t} −{n}" for t, n in sorted(azalan.items(), key=lambda x: -x[1])[:4])
    return " [" + ", ".join(parca) + ek + "]"


def _puan_ayir_guvenli(dm, dy) -> str:
    """Yalnız günlük açıklaması içindir: ayrıştırma hata verirse arama kesilmez, açıklama boş kalır."""
    try:
        return _puan_ayir(dm, dy)
    except (AttributeError, KeyError, TypeError, ValueError):
        return ""


def lns(veri: TimetableVeri, kaynak: Path, yer: dict, nobet: list[NobetGorevi], calisma: Path,
        min_ders=3, max_ders=4, en_az_bos=4, saat_bazli_bos=None, tur=20, paralel=14,
        sinif_sayisi=4, sure=60, tohum=1, ilerleme=None, kayit: Path | None = None,
        ogle_sonra: int | None = None, ogle_agirlik: float = 300, agirlik: dict | None = None,
        seviye: dict | None = None, sinif_araligi: tuple[int, int] | None = None, cesitli_tetik: int = 3,
        odak: set[str] | None = None, pencere_odak: bool = False, pencere_tavan: int = 0,
        tavan_odak: float = 0.5, komsuluk: str = "dengeli", nobet_gunu_haric: bool = False,
        tavan: int = TAVAN, pencere_artmasin: bool = False, pencere_pay: int = 0) -> LnsSonucu:
    """sinif_araligi=(en az, en çok): komşuluk boyutu uyarlanır. Tur iyileşmezse boyut 1 büyür (en çoğa kadar),
    iyileşirse en aza döner; paralel denemelerin boyutları [en az, güncel] arasında dağıtılır (biri hep güncel
    boyutta): önce ince, takılınca agresif arama. Büyük komşulukta alt problem süresi uzatılır. Her sonuç FET'ten
    geldiği için .fet'teki tüm kurallara uyar; kabul ölçütü puanın iyileşmesidir.
    odak: öğretmen adları verilirse arama yalnız bu öğretmen(ler)in pencerelerini azaltmaya yönelir: komşuluk onların
    sınıflarından kurulur; bir sonuç, kalan odak öğretmenlerin TOPLAM penceresini azaltıyorsa (biri artsa da net kazanç) VE genel
    puan kötüleşmiyorsa (diğer ölçütlerdeki zarar telafi edilmiş) otomatik kabul edilir. Penceresi azalan öğretmen
    aramadan çıkarılır; diğerleri için tur sayısı dolana (ya da hepsi bitene) kadar sürer.
    pencere_artmasin: odaklı aramada serbest bırakılan derslerin öğretmenlerinden hiçbirinin FET boşluğu artmasın diye alt
    probleme %100 'en fazla mevcut boşluk' kısıtı konur (odak dışı öğretmenlerin penceresi artarak puanı bozmasın).
    pencere_pay: pencere_artmasin için öğretmen başına izin verilen ek boşluk (0 = hiç artmasın; 1 = en çok 1 artabilir).
    pencere_odak: odaksız aramada sınıf seçimi pencere sayısına göre ağırlıklanır (aşamalı akışın pencere adımı).
    komsuluk: 'dengeli' (varsayılan, eski davranış) ya da 'hedefli' (sınıflar, tavanı aşan öğretmenlerin derslerine göre
    ağırlıklı çekilir; _sinif_sec_hedefli). Takılma tetikçisinin çeşitli seçimi hedefli kipte de aynen çalışır."""
    rnd = random.Random(tohum)
    kucuk, buyuk = sinif_araligi or (sinif_sayisi, sinif_sayisi)
    guncel = kucuk
    # Takılma tetikçisi: art arda `cesitli_tetik` tur iyileşme gelmezse denemelerin yarısı çeşitli seçimle yapılır
    # (_sinif_sec_cesitli); iyileşme gelince kapanır. 0 = hiç devreye girmez.
    sabir, denenen = 0, set()
    sb = saat_bazli_bos or {}

    def durum(y):
        return _Durum(veri, y, nobet, min_ders, max_ders, en_az_bos, sb, ogle_sonra, ogle_agirlik, agirlik, seviye,
                       nobet_gunu_haric, tavan)

    def puan(y):
        return durum(y).toplam()

    odak = set(odak or ())
    kalan = set(odak)          # hâlâ aranan odak öğretmenler; pencereyi en az 1 azaltılan öğretmen buradan çıkarılır
    cikan: list[str] = []

    def pen(y, ogretmenler):
        dd = durum(y)
        return {t: dd.pencere_sayisi(t) for t in ogretmenler if t in dd.ogr}

    mevcut = {i: v for i, v in yer.items()}
    p0 = p = puan(mevcut)
    pm = pen(mevcut, kalan) if odak else {}
    kalan = {t for t in kalan if pm.get(t, 0) > 0}          # penceresi olmayanlar baştan çıkar
    gecmis = []
    for t in range(tur):
        if odak and not kalan:
            msg = "Tüm odak öğretmenler için pencere azaltıldı; arama bitirildi."
            gecmis.append(msg)
            if ilerleme:
                ilerleme(msg)
            break
        d = durum(mevcut)
        isler = []
        for j in range(paralel):
            boy = guncel if j == 0 else rnd.randint(kucuk, guncel)
            cesitli = cesitli_tetik and sabir >= cesitli_tetik and j % 2 == 1
            if odak:
                siniflar = _sinif_sec_odak(d, rnd, boy, kalan)
            else:
                siniflar = _sinif_sec_cesitli(d, veri, rnd, boy, denenen) if cesitli else None
                if siniflar is None and komsuluk == "hedefli":
                    siniflar = _sinif_sec_hedefli(d, veri, rnd, boy, pencere_tavan)
                if siniflar is None:
                    siniflar = _sinif_sec(d, veri, rnd, boy, pencere_odak, pencere_tavan)
            serbest = {i for i, e in d.akt.items() if set(e.ogrenciler) & siniflar}
            dosya = calisma / f"t{t}_{j}" / "alt.fet"
            # Her alt problemde kalan odak öğretmenlerden yalnız biri (rastgele) için boşluk sınırı konur: hepsi birden
            # sıkı bir kısıtla çoğu zaman çözümsüz kalır
            adaylar = [x for x in sorted(kalan) if x in d.ogr and d.timetable_bosluk(x) > 0] if odak else []
            sinir = {(h := rnd.choice(adaylar)): d.timetable_bosluk(h) - 1} if adaylar else None
            if odak and pencere_artmasin:
                sinir = dict(sinir or {})
                for i in serbest:
                    for x in d.akt[i].ogretmenler:
                        if x in d.ogr and x not in sinir:
                            sinir[x] = d.timetable_bosluk(x) + max(0, pencere_pay)
            if pencere_tavan and not odak:
                sinir = _tavan_siniri(d, serbest, pencere_tavan, rnd, tavan_odak)
            _alt_problem_yaz(kaynak, mevcut, serbest, dosya, sinir)
            isler.append((dosya, siniflar))

        def coz(is_):
            dosya, siniflar = is_
            s = calistir(dosya, sure_siniri=int(sure * max(1.0, len(siniflar) / 4)), cikti_dizini=dosya.parent / "out", tohum=[rnd.randint(1, 2**31 - 2) for _ in range(6)])
            if s.durum != "basarili" or not s.sonuc_dizini:
                return None, siniflar
            xml = next(Path(s.sonuc_dizini).glob("*_activities.xml"), None)
            return (yerlesim_oku(xml) if xml else None), siniflar

        with ThreadPoolExecutor(paralel) as ex:
            sonuclar = list(ex.map(coz, isler))
        en_iyi = None
        odak_azalan = 0
        reddedilen = None        # pencereyi azaltıp da kabul edilmeyen en az zararlı sonuç (günlükte açıklanır)
        for y, siniflar in sonuclar:
            if y is None:
                continue
            q = puan(y)
            if odak:
                # Net kazanç ölçütü: kalan odak öğretmenlerin toplam penceresi azalır (biri artsa bile toplamda kazanç
                # var) VE genel puan kötüleşmez (diğer ölçütler/öğretmenler dahil zarar telafi edilmiş) → kabul adayı
                py = pen(y, kalan)
                azalan = {x for x in kalan if py.get(x, 0) < pm.get(x, 0)}
                artan = {x for x in kalan if py.get(x, 0) > pm.get(x, 0)}
                net = sum(py.get(x, 0) - pm.get(x, 0) for x in kalan)
                odak_azalan += bool(azalan)
                if azalan and net < 0 and q <= p + 1e-9:
                    anahtar = (net, -len(azalan), q)
                    if en_iyi is None or anahtar < en_iyi[3]:
                        en_iyi = (q, y, siniflar, anahtar, azalan)
                elif azalan:
                    if reddedilen is None or (q - p) < reddedilen[0]:
                        reddedilen = (q - p, net, sorted(azalan), sorted(artan), _puan_ayir_guvenli(durum(mevcut), durum(y)))
                continue
            if en_iyi is None or q < en_iyi[0]:
                en_iyi = (q, y, siniflar, 0, set())
        basari = sum(1 for y, _ in sonuclar if y is not None)
        iyilesti = bool(en_iyi) and (True if odak else en_iyi[0] < p - 1e-9)
        if iyilesti:
            p, mevcut = en_iyi[0], en_iyi[1]
            cikanlar = sorted(en_iyi[4])
            if odak:
                for x in cikanlar:
                    kalan.discard(x)
                    cikan.append(x)
                pm = pen(mevcut, kalan)
            if kayit:                                        # her iyileşmede ara kayıt (kesilirse kaybolmasın)
                import pickle
                kayit.write_bytes(pickle.dumps(mevcut))
            msg = (f"tur {t + 1}: {basari}/{paralel} çözüldü, "
                   + (f"pencere azaltıldı ve kabul edildi: {', '.join(cikanlar)} (aramadan çıktı; kalan {len(kalan)}), "
                      + (f"net odak penceresi {en_iyi[3][0]:+d}, " if en_iyi[3] else "") if odak else "")
                   + f"puan → {_puan_yaz(p)} ({', '.join(sorted(en_iyi[2]))})")
            guncel = kucuk
            sabir = 0
        else:
            sabir += 1
            msg = (f"tur {t + 1}: {basari}/{paralel} çözüldü, iyileşme yok ("
                   + (f"kalan {len(kalan)} öğretmen, {odak_azalan} sonuç pencereyi azalttı ama kabul edilmedi, " if odak else "")
                   + (f"en az zararlısı: {', '.join(reddedilen[2])} azaldı"
                      + (f", {', '.join(reddedilen[3])} arttı" if reddedilen[3] else "")
                      + f"; net odak {reddedilen[1]:+d}, puan {reddedilen[0]:+.1f}{reddedilen[4]}, " if odak and reddedilen else "")
                   + f"puan {_puan_yaz(p)})")
            if guncel < buyuk:
                guncel += 1
                msg += f" · komşuluk {guncel} sınıfa büyüdü"
            if cesitli_tetik and sabir >= cesitli_tetik and not odak:
                msg += " · CSD"
        gecmis.append(msg)
        if ilerleme:
            ilerleme(msg)
        shutil.rmtree(calisma / f"t{t}_0", ignore_errors=True)
        for j in range(paralel):
            shutil.rmtree(calisma / f"t{t}_{j}", ignore_errors=True)
    return LnsSonucu(mevcut, p0, p, gecmis)
