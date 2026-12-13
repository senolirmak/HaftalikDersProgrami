"""
Öğretmenlerin günlük ders yükü sınırı (ConstraintTeacherMaxHoursDaily, öğretmen bazlı, %100).

Yapılandırma (kurallar.json "gunluk_yuk"):
  en_fazla : günde en fazla ders saati (ör. 6)
  dengeli  : true ise her öğretmen için sınır = min(en_fazla, ⌈yük / çalışma günü⌉ + 1)
             (ör. 20 saat / 5 gün → günde en fazla 5) — günlere daha eşit dağılım
  gruplar  : ör. [4, 6, 8] — her öğretmen yükünün sığdığı en küçük gruba atanır (istisnalar hariç)
  istisnalar: {"AD SOYAD": sınır}
  agirlik  : kısıt ağırlığı (varsayılan 100; ör. 90 → FET gerektiğinde ihlal edebilir)
  tolerans : agirlik < 100 iken ayrıca %100'lük 'sınır + tolerans' sert tavanı eklenir (varsayılan 1)

Sınır, öğretmenin yükünü taşıyamıyorsa (müsait saatler, en fazla gün, nöbet günü en fazla ders,
ders blokları dikkate alınarak) en küçük yeterli değere otomatik yükseltilir ve raporlanır.
"""

from __future__ import annotations

import math

from .donusum import DonusumRaporu, _kisit_ekle
from .nobet import NobetGorevi
from .nobet_dagitim import musait_olmayanlar
from .veri import TimetableVeri

ETIKET_GY = "günlük yük"


def _bloklar(veri: TimetableVeri) -> dict[str, list[int]]:
    b: dict[str, list[int]] = {}
    for e in veri.aktif_etkinlikler:
        for t in e.ogretmenler:
            b.setdefault(t, []).append(e.sure)
    return b


def _en_fazla_gun(veri: TimetableVeri, t: str) -> int:
    degerler = [int(k.deger("Max_Days_Per_Week")) for k in veri.kisitlar("ConstraintTeacherMaxDaysPerWeek")
                if k.agirlik >= 100 and k.deger("Teacher") == t]
    return min(degerler + [len(veri.gunler)])


def _en_az_gun(veri: TimetableVeri, t: str) -> int:
    degerler = [int(k.deger("Minimum_Days_Per_Week")) for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek")
                if k.agirlik >= 100 and k.deger("Teacher") == t]
    return max(degerler + [0])


def sigar_mi(veri: TimetableVeri, ogretmenler: list[str], sinir: int, bloklar: list[int], na,
             nobet_gunu: dict[str, str], nobet_aralik: dict[str, tuple[int, int]], tam_yuk: bool = True) -> bool:
    """Bloklar (ders süreleri) günlük sınır, müsait saat, nöbet günü (en az/en fazla ders),
    en az/en fazla gün kısıtlarıyla günlere dağıtılabilir mi? (kesin, blok duyarlı)

    `ogretmenler` birden fazlaysa bloklar ortak derslerdir: hepsinin müsait olduğu saatler,
    en küçük 'en fazla gün' ve her birinin nöbet günü üst sınırı uygulanır. tam_yuk=False ise
    (yükün bir parçası) nöbet günü alt sınırı ve 'en az gün' aranmaz.
    """
    from functools import lru_cache
    from itertools import product

    boyutlar = sorted(set(bloklar))
    say0 = tuple(bloklar.count(b) for b in boyutlar)
    araliklar = []                                   # her gün (alt, üst, boş kalabilir mi)
    for g in veri.gunler:
        musait = sum(1 for h in veri.saatler
                     if all((g, h) not in na[t] or nobet_gunu.get(t) == g for t in ogretmenler))
        ust, alt, bos_olur = min(sinir, musait), 1, True
        for t in ogretmenler:
            if nobet_gunu.get(t) == g and t in nobet_aralik:
                ust = min(ust, nobet_aralik[t][1])
                if tam_yuk:
                    alt, bos_olur = nobet_aralik[t][0], False
        araliklar.append((alt, ust, bos_olur))
    en_az = max(_en_az_gun(veri, t) for t in ogretmenler) if tam_yuk else 0
    en_fazla = min(_en_fazla_gun(veri, t) for t in ogretmenler)

    @lru_cache(maxsize=None)
    def ara(i: int, kalan: tuple[int, ...], gun: int) -> bool:
        if i == len(araliklar):
            return not any(kalan) and en_az <= gun <= en_fazla
        alt, ust, bos_olur = araliklar[i]
        if bos_olur and ara(i + 1, kalan, gun):
            return True
        if gun >= en_fazla:
            return False
        for secim in product(*(range(k + 1) for k in kalan)):
            top = sum(n * b for n, b in zip(secim, boyutlar))
            if top and alt <= top <= ust and ara(i + 1, tuple(k - n for k, n in zip(kalan, secim)), gun + 1):
                return True
        return False

    return ara(0, say0, 0)


def gunluk_yuk_uygula(veri: TimetableVeri, yap: dict, nobet: list[NobetGorevi], nobet_min_ders: int, nobet_max_ders: int,
                      nobet_istisna: dict[str, tuple[int, int]], rapor: DonusumRaporu) -> dict[str, int]:
    en_fazla = int(yap.get("en_fazla", 6))
    dengeli = bool(yap.get("dengeli", False))
    agirlik = str(yap.get("agirlik", 100))
    tolerans = int(yap.get("tolerans", 1))
    istisnalar = {k: int(v) for k, v in yap.get("istisnalar", {}).items() if not k.startswith("_")}
    gruplar = sorted(int(x) for x in yap.get("gruplar", []))

    def gruba_yuvarla(n: int) -> int:
        return next((g for g in gruplar if g >= n), n)

    na = musait_olmayanlar(veri)
    bloklar = _bloklar(veri)
    nobet_gunu = {n.ogretmen: n.gun for n in nobet}

    aralik = {n.ogretmen: nobet_istisna.get(n.ogretmen, (nobet_min_ders, nobet_max_ders)) for n in nobet}

    sinirlar: dict[str, int] = {}
    hedefler: dict[str, int] = {}
    yukler: dict[str, int] = {}
    for t in veri.ogretmenler:
        b = bloklar.get(t, [])
        yuk = sum(b)
        if not yuk:
            continue
        hedef = istisnalar.get(t, en_fazla)
        if gruplar and t not in istisnalar:
            hedef = gruplar[0]                               # sığan en küçük grup aşağıda bulunur
        if dengeli and t not in istisnalar:
            hedef = min(hedef, math.ceil(yuk / _en_fazla_gun(veri, t)) + 1)
        hedef = max(hedef, max(b))                           # en uzun blok sığmalı
        sinir = hedef
        while sinir < len(veri.saatler) and not sigar_mi(veri, [t], sinir, b, na, nobet_gunu, aralik):
            sinir += 1
        if gruplar and t not in istisnalar:
            sinir = hedef = gruba_yuvarla(sinir)
        sinirlar[t], hedefler[t], yukler[t] = sinir, hedef, yuk

    # Ortak dersler: iki öğretmenin birlikte girdiği bloklar, ikisinin kısıtlarıyla da sığmalı
    ortak: dict[tuple[str, str], list[int]] = {}
    for e in veri.aktif_etkinlikler:
        ts = sorted(set(e.ogretmenler))
        for i in range(len(ts)):
            for j in range(i + 1, len(ts)):
                ortak.setdefault((ts[i], ts[j]), []).append(e.sure)
    degisti = True
    while degisti:
        degisti = False
        for (t1, t2), b in ortak.items():
            if t1 not in sinirlar or t2 not in sinirlar:
                continue
            ust = min(sinirlar[t1], sinirlar[t2])
            if ust >= len(veri.saatler) or sigar_mi(veri, [t1, t2], ust, b, na, nobet_gunu, aralik, tam_yuk=False):
                continue
            dusuk = t1 if sinirlar[t1] <= sinirlar[t2] else t2
            sinirlar[dusuk] = gruba_yuvarla(sinirlar[dusuk] + 1) if gruplar else sinirlar[dusuk] + 1
            degisti = True

    yukseltilen = []
    for t, sinir in sinirlar.items():
        if sinir > hedefler[t]:
            yukseltilen.append(f"{t} ({yukler[t]} saat): {hedefler[t]} → {sinir}")
        if sinir < len(veri.saatler):
            k = _kisit_ekle(veri, "ConstraintTeacherMaxHoursDaily",
                            [("Teacher_Name", t), ("Maximum_Hours_Daily", str(sinir))],
                            f"{ETIKET_GY}: günde en fazla {sinir} (yük {yukler[t]})")
            k.find("Weight_Percentage").text = agirlik
            if int(agirlik) < 100 and sinir + tolerans < len(veri.saatler):
                _kisit_ekle(veri, "ConstraintTeacherMaxHoursDaily",
                            [("Teacher_Name", t), ("Maximum_Hours_Daily", str(sinir + tolerans))],
                            f"{ETIKET_GY}: sert tavan {sinir + tolerans} (esnek sınır {sinir} %{agirlik})")

    dagilim = {}
    for s in sinirlar.values():
        dagilim[s] = dagilim.get(s, 0) + 1
    tur = f"gruplar {gruplar}" if gruplar else f"{'dengeli, ' if dengeli else ''}en fazla {en_fazla}"
    if int(agirlik) < 100:
        tur += f", %{agirlik} esnek, sert tavan +{tolerans}"
    rapor.ekle(f"Günlük yük sınırı ({tur}): "
               + ", ".join(f"{s} saat: {n} öğretmen" for s, n in sorted(dagilim.items())))
    if gruplar:
        for g in sorted(set(sinirlar.values())):
            rapor.ekle(f"  Grup {g}: " + ", ".join(sorted(t for t, x in sinirlar.items() if x == g)))
    for y in yukseltilen:
        rapor.ekle(f"  UYARI: kapasite için sınır yükseltildi: {y}")
    return sinirlar


def ogretmen_bos_gun(veri: TimetableVeri, ogretmen: str, bos_gun: int, rapor: DonusumRaporu) -> None:
    """Öğretmenin haftada en az `bos_gun` boş günü olsun (en fazla gün = gün sayısı − bos_gun)."""
    hedef = len(veri.gunler) - bos_gun
    for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek"):
        if k.deger("Teacher") == ogretmen and int(k.deger("Minimum_Days_Per_Week")) > hedef:
            raise ValueError(f"{ogretmen}: 'en az {k.deger('Minimum_Days_Per_Week')} gün' kısıtı boş gün ile çelişiyor")
    for k in veri.kisitlar("ConstraintTeacherMaxDaysPerWeek"):
        if k.deger("Teacher") == ogretmen:
            if int(k.deger("Max_Days_Per_Week")) > hedef:
                k.eleman.find("Max_Days_Per_Week").text = str(hedef)
            rapor.ekle(f"  {ogretmen}: haftada en fazla {k.eleman.findtext('Max_Days_Per_Week')} gün (mevcut kısıt güncellendi).")
            return
    _kisit_ekle(veri, "ConstraintTeacherMaxDaysPerWeek",
                [("Teacher", ogretmen), ("Max_Days_Per_Week", str(hedef))], f"{bos_gun} boş gün")
    rapor.ekle(f"  {ogretmen}: haftada en fazla {hedef} gün ({bos_gun} boş gün).")
