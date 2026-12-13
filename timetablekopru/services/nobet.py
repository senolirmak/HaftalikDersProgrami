"""Nöbet çizelgesi dağıtımı (Özel Ayarlar → Dağıt).

Nöbet tutabilen her öğretmene bir gün verilir (günlere dengeli; yasak gün, tamamen kapalı gün ve
Cuma namazı gözetilir); sonra mevcut takas aramasıyla (timetable/nobet_dagitim.dagit) her saatte
kullanılabilir öğretmen sayısı en dengeli olacak biçimde iyileştirilir. Yerler mümkünse korunur.
"""

from __future__ import annotations

import tempfile
from collections import Counter

from django.db import transaction

from timetableprogram.timetable.nobet import NobetGorevi as NG
from timetableprogram.timetable.nobet_dagitim import dagit, tam_kapali_gunler, yerleri_ata
from timetableprogram.timetable.veri import oku

from ..models import Calisma, NobetGorevi
from .durum import ogretmen_yukleri
from .timetable_disa import disa_aktar
from .yardimci import tr_sira


def yasaklar(calisma: Calisma) -> dict[str, set[str]]:
    na = calisma.nobet_ayari
    y = {t: set(g) for t, g in (na.yasak_gunler or {}).items()}
    ca = getattr(calisma, "cuma_ayari", None)
    if ca and ca.aktif and na.namaz_cuma_kesin:
        for p in ca.personel.all():
            y.setdefault(p.ad, set()).add(ca.gun)
    return y


def kacinilanlar(calisma: Calisma) -> dict[str, set[str]]:
    """Yumuşak kural: namaza gidene Cuma nöbeti mümkünse verilmez (yasak değil, dağıtımda cezalı)."""
    na = calisma.nobet_ayari
    ca = getattr(calisma, "cuma_ayari", None)
    if not (ca and ca.aktif and na.namaz_cuma == "yumusak"):
        return {}
    return {p.ad: {ca.gun} for p in ca.personel.all()}


def namaz_kapalilari(calisma: Calisma) -> dict[str, set[tuple[str, str]]]:
    """Cuma namazına gidenlerin namaz saatleri: nöbet günü olsa da kapalı kalır (hazırlama bunları nöbet
    adımından sonra ekler). Dağıtımın müsaitlik hesabı için: {öğretmen: {(gün, saat adı)}}."""
    ca = getattr(calisma, "cuma_ayari", None)
    if not (ca and ca.aktif):
        return {}
    saatler = {(ca.gun, calisma.saat_adi(int(s))) for s in ca.kapali_saatler}
    return {p.ad: set(saatler) for p in ca.personel.all()}


KACINMA_CEZASI = 1000.0   # yumuşak kural ihlali başına (ders yoğunluğu cezasının üstünde)


def _kacinma(kacin: dict[str, set[str]]):
    return lambda t, g: 1 if g in kacin.get(t, ()) else 0


def gunleri_dengele(atama: dict[str, str], izinli: dict[str, list[str]], gunler: list[str],
                    hedef: int, tercih=None) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Her güne en az `hedef` nöbetçi düşmesi için öğretmenleri günler arasında taşır (atama yerinde değişir).
    Hedefin altındaki güne, fazlası olan günden o gün izinli biri gelir; doğrudan yoksa zincirleme taşıma
    (A: X→Y, B: Y→eksik gün) aranır. Az seçenekli öğretmenlere dokunulmaz, çok seçenekli olan taşınır.
    `tercih(öğretmen, gün)` verilirse (küçük = iyi), eşit adaylarda o güne daha uygun olan taşınır.
    Döndürür: (taşımalar [(öğretmen, eski gün, yeni gün)], sağlanamayan günler)."""
    tasimalar: list[tuple[str, str, str]] = []
    tasinan: set[str] = set()
    while True:
        sayac = Counter(atama.values())
        eksik = sorted((g for g in gunler if sayac[g] < hedef), key=lambda g: (sayac[g], gunler.index(g)))
        if not eksik:
            return tasimalar, []
        yol = None
        for d in eksik:
            # BFS: d'ye kim gelebilir? geldiği gün fazlaysa bitti, değilse o güne de biri gelmeli
            ebeveyn: dict[str, tuple[str, str] | None] = {d: None}
            kuyruk = [d]
            while kuyruk and yol is None:
                y = kuyruk.pop(0)
                adaylar = sorted((t for t, x in atama.items() if x != y and y in izinli.get(t, [])
                                  and x not in ebeveyn),
                                 key=lambda t: (t in tasinan, tercih(t, y) if tercih else 0, -len(izinli[t]), t))
                for t in adaylar:
                    x = atama[t]
                    if x in ebeveyn:
                        continue
                    ebeveyn[x] = (y, t)
                    if sayac[x] > hedef:
                        yol, son = ebeveyn, x
                        break
                    kuyruk.append(x)
            if yol is not None:
                break
        if yol is None:
            return tasimalar, eksik
        x = son
        while yol[x] is not None:
            y, t = yol[x]
            atama[t] = y
            tasimalar.append((t, x, y))
            tasinan.add(t)
            x = y


# Yalnız nöbetçi sayısı diğer yerlere yetmeyince (ör. 11 nöbetçili gün) kullanılan ek nöbet yeri
EK_YER = "GİRİŞ ORTA"


def yerleri_duzelt(calisma: Calisma, yerler: list[str] | None = None) -> list[str]:
    """Her günde bir nöbet yerine tek nöbetçi, boş yer yok. Yer listesi: çizelgede geçen bütün yerler.
    Öğretmen yerini korur; aynı yerde ikinci olan ya da yeri boş olan, o gün kullanılmayan bir yere geçer.
    Döndürür: rapor satırları (değişiklikler)."""
    gorevler = list(calisma.nobet_gorevleri.select_related("ogretmen"))
    yerler = yerler or sorted({n.yer.strip() for n in gorevler if n.yer.strip()}, key=tr_sira)
    if EK_YER not in yerler:        # ek yer çizelgede hiç geçmese de tanımlıdır
        yerler = [*yerler, EK_YER]
    rapor, degisen = [], []
    normal = [y for y in yerler if y != EK_YER]
    for g in calisma.gunler:
        gunun = sorted((n for n in gorevler if n.gun == g), key=lambda n: tr_sira(n.ogretmen.ad))
        # ek yer yalnız normal yerler yetmediğinde açılır
        gun_yerleri = yerler if len(gunun) > len(normal) and EK_YER in yerler else normal
        dolu: set[str] = set()
        bekleyen = []
        for n in gunun:
            y = n.yer.strip()
            if y and y not in dolu and (y in gun_yerleri or y not in yerler):
                dolu.add(y)
            else:
                bekleyen.append(n)
        bos = [y for y in gun_yerleri if y not in dolu]
        for n in bekleyen:
            yeni = bos.pop(0) if bos else ""
            if yeni != n.yer:
                rapor.append(f"{g}: {n.ogretmen.ad} {n.yer or '(yer yok)'} → {yeni or '(yer kalmadı)'}")
                n.yer = yeni
                degisen.append(n)
        if len(gunun) > len(gun_yerleri):
            rapor.append(f"UYARI: {g} günü {len(gunun)} nöbetçi var, {len(gun_yerleri)} nöbet yeri tanımlı; "
                         f"{len(gunun) - len(gun_yerleri)} kişinin yeri yok.")
    NobetGorevi.objects.bulk_update(degisen, ["yer"])
    return rapor


@transaction.atomic
def dagit_ve_kaydet(calisma: Calisma, tekrar: int = 20, yogunluk=None) -> list[str]:
    """Nöbet çizelgesini dağıtır. `yogunluk` (nobet_yogunluk.Yogunluk) verilirse nöbet günü, öğretmenin
    simülasyondaki doğal programında min–max ders olan ve her saatte yeterli boş nöbetçi kalan güne çekilir."""
    from . import nobet_yogunluk as NY
    na = calisma.nobet_ayari
    saat_bazli = {int(k): v for k, v in (na.en_az_bos_saat or {}).items() if str(k).isdigit()}
    tercih = ek_ceza = None
    kacin = kacinilanlar(calisma)
    k = _kacinma(kacin)
    yog_ceza = NY.ceza_fonksiyonu(yogunluk, calisma.gunler, na.min_ders, na.max_ders, na.en_az_bos, saat_bazli) \
        if yogunluk else None
    if yogunluk or kacin:
        def tercih(t, g):
            return KACINMA_CEZASI * k(t, g) + (NY.uzaklik(yogunluk.beklenen(t, g), na.min_ders, na.max_ders)
                                               if yogunluk else 0)

        def ek_ceza(a):
            return KACINMA_CEZASI * sum(k(t, g) for t, g in a.items()) + (yog_ceza(a) if yog_ceza else 0)
    yuk = ogretmen_yukleri(calisma)
    uygun = {o.ad: o for o in calisma.ogretmenler.all() if o.nobet_tutar and yuk.get(o.id, 0) >= na.min_ders}
    with tempfile.TemporaryDirectory() as d:
        veri = oku(disa_aktar(calisma, d, "nobet").fet)
    tam = tam_kapali_gunler(veri)
    yasak = yasaklar(calisma)
    izinli = {t: [g for g in calisma.gunler if g not in tam.get(t, set()) and g not in yasak.get(t, set())]
              for t in uygun}
    mevcut = {n.ogretmen.ad: n for n in calisma.nobet_gorevleri.select_related("ogretmen")}
    atama: dict[str, str] = {}
    for t, n in mevcut.items():
        if t in uygun and n.gun in izinli[t]:
            atama[t] = n.gun
    sayac = Counter(atama.values())
    rapor = []
    # yeni gelenler: izinli günlerden en az nöbetçisi olana (seçeneği az olan önce)
    for t in sorted((t for t in uygun if t not in atama), key=lambda t: len(izinli[t])):
        if not izinli[t]:
            rapor.append(f"{t}: nöbet tutabileceği gün yok")
            continue
        g = min(izinli[t], key=lambda g: (k(t, g), sayac[g], tercih(t, g) if tercih else 0, calisma.gunler.index(g)))
        atama[t] = g
        sayac[g] += 1
    once = NY.ozet(yogunluk, {t: n.gun for t, n in mevcut.items() if t in uygun}, na.min_ders, na.max_ders,
                   na.en_az_bos, saat_bazli) if yogunluk else None
    tasimalar, saglanamayan = gunleri_dengele(atama, izinli, calisma.gunler, na.gunluk_nobetci, tercih)
    # taşınan öğretmene yeni gününde boş kalan bir yer (herhangi bir günde kullanılan yerlerden) verilir
    tum_yerler = sorted({n.yer for n in mevcut.values() if n.yer}, key=tr_sira)
    yer = {t: (mevcut[t].yer if t in mevcut else "") for t in atama}
    tasinan = {t for t, _, _ in tasimalar}
    for g in calisma.gunler:
        dolu = {yer[t] for t, x in atama.items() if x == g and t not in tasinan}
        for t in sorted(u for u, x in atama.items() if x == g and u in tasinan):
            bos = [y for y in tum_yerler if y not in dolu]
            yer[t] = bos[0] if bos else ""
            dolu.add(yer[t])
    eski = [NG(gun=g, ogretmen=t, yer=yer[t]) for t, g in atama.items()]
    sonuc = dagit(veri, eski, en_az_bos=na.en_az_bos, ek_yasak=yasak, tekrar=tekrar, ek_ceza=ek_ceza,
                  sabit_kapali=namaz_kapalilari(calisma))
    liste = yerleri_ata(eski, sonuc.atama)
    calisma.nobet_gorevleri.all().delete()
    NobetGorevi.objects.bulk_create(NobetGorevi(calisma=calisma, ogretmen=uygun[n.ogretmen], gun=n.gun, yer=n.yer)
                                    for n in liste)
    yer_rapor = yerleri_duzelt(calisma)
    if yer_rapor:
        rapor.append("Nöbet yerleri düzeltildi: " + "; ".join(yer_rapor))
    gunluk = Counter(n.gun for n in liste)
    rapor.insert(0, f"{len(liste)} nöbetçi dağıtıldı: " + ", ".join(f"{g} {gunluk[g]}" for g in calisma.gunler)
                 + f"; {len(sonuc.degisenler)} öğretmenin günü iyileştirmede değişti.")
    if yogunluk:
        sonra = NY.ozet(yogunluk, sonuc.atama, na.min_ders, na.max_ders, na.en_az_bos, saat_bazli)
        rapor.insert(1, f"Ders yoğunluğu ({yogunluk.kaynak}): nöbet günü {na.min_ders}–{na.max_ders} derse uyan "
                     f"nöbetçi {once['uyan']}/{once['toplam']} → {sonra['uyan']}/{sonra['toplam']}; nöbet günü "
                     f"ortalama ders {once['ortalama']} → {sonra['ortalama']}; boş nöbetçisi yetersiz saat "
                     f"{once['eksik_saat']} → {sonra['eksik_saat']}.")
    kacan = sorted(t for t, g in sonuc.atama.items() if k(t, g))
    if kacan:
        rapor.insert(1, f"Cuma namazına gidip {calisma.cuma_ayari.gun} nöbetçisi olan (yumuşak kural, başka gün "
                     f"bulunamadı; namaz saatleri kapalı kalır): {', '.join(kacan)}")
    if tasimalar:
        rapor.insert(1, f"Günlük en az {na.gunluk_nobetci} nöbetçi için taşınan: "
                     + ", ".join(f"{t} ({x}→{y})" for t, x, y in tasimalar))
    if saglanamayan:
        rapor.insert(1, f"UYARI: {', '.join(saglanamayan)} günlerine {na.gunluk_nobetci} nöbetçi sağlanamadı "
                     f"(o güne izinli öğretmen yetmiyor; yasak günleri gözden geçirin).")
    return rapor


@transaction.atomic
def uymayanlari_tasi(calisma: Calisma, yogunluk=None) -> list[str]:
    """Tam yeniden dağıtım yapmadan yalnız izin verilmeyen günde nöbetçi olanları izinli güne taşır.
    Öğretmen izinli günlerinden (yoğunluk verilirse nöbet günü ders sayısı min–max'a en uygun, eşitse en az
    nöbetçili olana) gider. Günlük hedefin altına düşen gün zincirleme taşımayla (gunleri_dengele) tamamlanır.
    Diğer öğretmenlere en az dokunur; yerler yerleri_duzelt ile tekilleştirilir."""
    from . import nobet_yogunluk as NY
    na = calisma.nobet_ayari
    with tempfile.TemporaryDirectory() as d:
        veri = oku(disa_aktar(calisma, d, "nobet").fet)
    tam = tam_kapali_gunler(veri)
    yasak = yasaklar(calisma)
    gorevler = {n.ogretmen.ad: n for n in calisma.nobet_gorevleri.select_related("ogretmen")}
    izinli = {t: [g for g in calisma.gunler if g not in tam.get(t, set()) and g not in yasak.get(t, set())]
              for t in gorevler}
    atama = {t: n.gun for t, n in gorevler.items()}

    k = _kacinma(kacinilanlar(calisma))

    def tercih(t, g):
        return KACINMA_CEZASI * k(t, g) + (NY.uzaklik(yogunluk.beklenen(t, g), na.min_ders, na.max_ders)
                                           if yogunluk else 0)

    rapor = []
    sabit: set[str] = set()
    sayac = Counter(atama.values())
    for t in sorted(t for t in atama if atama[t] not in izinli[t]):
        if not izinli[t]:
            rapor.append(f"UYARI: {t} için izinli gün yok; {atama[t]} nöbeti bırakıldı.")
            continue
        yeni = min(izinli[t], key=lambda g: (tercih(t, g), sayac[g], calisma.gunler.index(g)))
        sayac[atama[t]] -= 1
        sayac[yeni] += 1
        rapor.append(f"{t}: {atama[t]} → {yeni}")
        atama[t] = yeni
        sabit.add(t)
    if not sabit:
        return rapor or ["İzin verilmeyen günde nöbetçi yok; değişiklik yapılmadı."]
    # taşınan öğretmenler dengelemede yerinden oynatılmasın: izinli listelerini yeni günle sınırla
    izinli_d = {t: ([atama[t]] if t in sabit else izinli[t]) for t in atama}
    tasimalar, saglanamayan = gunleri_dengele(atama, izinli_d, calisma.gunler, na.gunluk_nobetci, tercih)
    rapor += [f"denge için: {t} {x} → {y}" for t, x, y in tasimalar]
    if saglanamayan:
        rapor.append(f"UYARI: {', '.join(saglanamayan)} günlerine {na.gunluk_nobetci} nöbetçi sağlanamadı.")
    tum_yerler = sorted({n.yer.strip() for n in gorevler.values() if n.yer.strip()}, key=tr_sira)
    for t, g in atama.items():
        n = gorevler[t]
        if n.gun != g:
            # taşınan kişi eski gününün yerini yeni güne taşımaz: o günün boş yerini alır (yoksa yersiz kalır)
            n.gun, n.yer = g, ""
            n.save(update_fields=["gun", "yer"])
    yer = yerleri_duzelt(calisma, tum_yerler)
    if yer:
        rapor.append("Nöbet yerleri: " + "; ".join(yer))
    gunluk = Counter(atama.values())
    rapor.insert(0, "Yalnız uymayanlar taşındı. Günler: " + ", ".join(f"{g} {gunluk[g]}" for g in calisma.gunler))
    if yogunluk:
        kw = dict(min_ders=na.min_ders, max_ders=na.max_ders, en_az_bos=na.en_az_bos)
        o = NY.ozet(yogunluk, {t: n.gun for t, n in gorevler.items()}, **kw)
        rapor.append(f"Ders yoğunluğu ({yogunluk.kaynak}): 3–4 derse uyan nöbetçi {o['uyan']}/{o['toplam']}, "
                     f"boş nöbetçisi yetersiz saat {o['eksik_saat']}.")
    return rapor


def ortak_paylar(calisma: Calisma, atama: dict[str, str] | None = None, veri=None) -> dict[str, int]:
    """Gün -> ortak ders payı (aynı derse birlikte giren nöbetçilerin hazırlamada boş nöbetçi sınırından düşürdüğü)."""
    from timetableprogram.timetable.nobet import ortak_fazlalik, ortak_kumeler
    if atama is None:
        atama = {n.ogretmen.ad: n.gun for n in calisma.nobet_gorevleri.select_related("ogretmen")}
    if veri is not None:
        kumeler = ortak_kumeler(e for e in veri.aktif_etkinlikler if e.ogrenciler)
    else:                                   # .fet dışa aktarmadan: etkinlik planından (sayfa yüklemesi için ucuz)
        from .timetable_disa import etkinlik_plani
        kumeler = {frozenset(g["ogretmenler"]) for g in etkinlik_plani(calisma)
                   if g["sube"] and len(set(g["ogretmenler"])) > 1}
    return {g: ortak_fazlalik(kumeler, {t for t, x in atama.items() if x == g}) for g in calisma.gunler}


@transaction.atomic
def ortak_payi_azalt(calisma: Calisma, yogunluk=None) -> list[str]:
    """Aynı derse birlikte giren nöbetçileri (BE/GS ekipleri) en az değişiklikle ayrı günlere ayırır.

    Ortak pay, hazırlamada o günün "aynı anda derste en çok nöbetçi" sınırını günün bütün saatlerinde düşürür
    (FET etkinlik sayar); ekip dersinin olmadığı saatlerde kural gereğinden sıkı olur. Her adımda toplam payı
    düşüren tek takas ya da taşıma seçilir. Şartlar: en kötü saatin kullanılabilir öğretmeni kötüleşmez, gün
    hedefi korunur, yasak günlere girilmez. Eşitlerde ders yoğunluğu cezası (varsa) ve müsaitlik vektörü belirler.
    """
    from timetableprogram.timetable.nobet_dagitim import _Musaitlik, musait_olmayanlar
    from . import nobet_yogunluk as NY
    na = calisma.nobet_ayari
    with tempfile.TemporaryDirectory() as d:
        veri = oku(disa_aktar(calisma, d, "nobet").fet)
    mna = musait_olmayanlar(veri)
    tam = tam_kapali_gunler(veri, mna)
    yasak = yasaklar(calisma)
    gorevler = {n.ogretmen.ad: n for n in calisma.nobet_gorevleri.select_related("ogretmen")}
    atama = {t: n.gun for t, n in gorevler.items()}
    izinli = {t: {g for g in calisma.gunler if g not in tam.get(t, set()) and g not in yasak.get(t, set())}
              for t in atama}
    ogretmenler = {t for e in veri.aktif_etkinlikler if e.ogrenciler for t in e.ogretmenler}
    sabit_kapali = namaz_kapalilari(calisma)
    for t, s in sabit_kapali.items():
        mna[t] |= s
    ms = _Musaitlik(veri, mna, ogretmenler, na.en_az_bos, sabit_kapali)
    k = _kacinma(kacinilanlar(calisma))

    def kac(a):
        return sum(k(t, g) for t, g in a.items())
    saat_bazli = {int(k): v for k, v in (na.en_az_bos_saat or {}).items() if str(k).isdigit()}
    ceza = NY.ceza_fonksiyonu(yogunluk, calisma.gunler, na.min_ders, na.max_ders, na.en_az_bos, saat_bazli) \
        if yogunluk else (lambda a: 0.0)
    ekipli = {t for k in ms.kumeler for t in k}

    def deger(a):
        m = ms.hesapla(a)
        return sum(ms.fazla(a).values()), -min(m.values()), round(ceza(a), 6), tuple(-x for x in sorted(m.values()))

    once = ms.fazla(atama)
    simdi = deger(atama)
    hamleler = []
    while simdi[0] > 0:
        fazla = ms.fazla(atama)
        sayac = Counter(atama.values())
        adaylar = []
        for a in sorted(t for t in atama if t in ekipli and fazla[atama[t]] > 0):
            for g in sorted(izinli[a] - {atama[a]}):
                if sayac[atama[a]] > na.gunluk_nobetci:              # taşıma: eski gün hedefin üstünde
                    adaylar.append(((a, atama[a], g),))
                for b in sorted(t for t, x in atama.items() if x == g and atama[a] in izinli[t]):
                    adaylar.append(((a, atama[a], g), (b, g, atama[a])))
        en_iyi = None
        for h in adaylar:
            dene = dict(atama)
            for t, _, y in h:
                dene[t] = y
            d = deger(dene)
            if d[0] < simdi[0] and d[1] <= simdi[1] and kac(dene) <= kac(atama) and (en_iyi is None or d < en_iyi[0]):
                en_iyi = (d, h, dene)
        if en_iyi is None:
            break
        simdi, h, atama = en_iyi
        hamleler += h
    sonra = ms.fazla(atama)
    rapor = [f"Ortak ders payı: " + ", ".join(f"{g} {once.get(g, 0)}→{sonra.get(g, 0)}" for g in calisma.gunler
                                         if once.get(g) or sonra.get(g))
             if any(once.values()) else "Ortak ders payı yok; değişiklik yapılmadı."]
    if not hamleler:
        if any(once.values()):
            rapor.append("Payı düşüren takas bulunamadı (ekip öğretmenlerinin izinli günleri buna izin vermiyor).")
        return rapor
    rapor += [f"{t}: {x} → {y}" for t, x, y in hamleler]
    tum_yerler = sorted({n.yer.strip() for n in gorevler.values() if n.yer.strip()}, key=tr_sira)
    for t, g in atama.items():
        n = gorevler[t]
        if n.gun != g:
            n.gun, n.yer = g, ""
            n.save(update_fields=["gun", "yer"])
    yer = yerleri_duzelt(calisma, tum_yerler)
    if yer:
        rapor.append("Nöbet yerleri: " + "; ".join(yer))
    if yogunluk:
        o = NY.ozet(yogunluk, atama, na.min_ders, na.max_ders, na.en_az_bos, saat_bazli)
        rapor.append(f"Ders yoğunluğu ({yogunluk.kaynak}): {na.min_ders}–{na.max_ders} derse uyan nöbetçi "
                     f"{o['uyan']}/{o['toplam']}, boş nöbetçisi yetersiz saat {o['eksik_saat']}.")
    return rapor
