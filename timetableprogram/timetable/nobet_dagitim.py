"""
Nöbet günlerinin yeniden dağıtımı.

Nöbetçinin nöbet gününde "müsait değil" saatleri kalkar. Bu yüzden nöbet günü seçimi, okulun
hangi saatte kaç öğretmene sahip olduğunu değiştirir. Bütün sınıflar her saat dolu olduğundan
her (gün, saat) için yeterli müsait öğretmen gerekir; en sıkışık saatler genellikle 7-8. saatlerdir.

Amaç (sözlük sırasıyla):
  1. Her (gün, saat) için "kullanılabilir öğretmen" sayılarının artan sıralı vektörünü büyütmek
     (önce en kötü saat, sonra ikinci en kötü...). Kullanılabilir = müsait öğretmen − o gün boşta
     tutulması gereken nöbetçi sayısı (en_az_bos) − o günün ortak ders payı. Ortak pay: aynı derse birlikte
     giren nöbetçiler (BE/GS ekipleri) aynı güne düşerse hazırlama, FET etkinlik saydığı için boş nöbetçi
     sınırını günün bütün saatlerinde düşürür. Bu yüzden ekipler mümkünse ayrı günlere dağıtılır.
  2. Nöbet günü değişen öğretmen sayısını azaltmak.

`ek_ceza` verilirse (ör. FET simülasyonundan ders yoğunluğu): önce en kötü saatin kullanılabilir öğretmen
sayısı korunur/büyütülür, sonra ek ceza en aza indirilir, sonra yukarıdaki vektör ve değişen sayısı.

Kısıtlar: gün başına nöbetçi kotası; öğretmenin yasak günleri (tam kapalı gün + elle verilenler).
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .nobet import NobetGorevi, ortak_fazlalik, ortak_kumeler
from .veri import TimetableVeri


@dataclass
class DagitimSonucu:
    atama: dict[str, str]                      # öğretmen -> gün
    eski: dict[str, str]
    musait: dict[tuple[str, int], int]          # (gün, saat no) -> kullanılabilir öğretmen
    eski_musait: dict[tuple[str, int], int]
    yasak: dict[str, set[str]] = field(default_factory=dict)

    @property
    def degisenler(self) -> list[str]:
        return [t for t in self.atama if self.atama[t] != self.eski[t]]


def musait_olmayanlar(veri: TimetableVeri) -> dict[str, set[tuple[str, str]]]:
    na: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for k in veri.kisitlar("ConstraintTeacherNotAvailableTimes"):
        if k.agirlik >= 100:
            for x in k.eleman.findall("Not_Available_Time"):
                na[k.deger("Teacher")].add((x.findtext("Day", "").strip(), x.findtext("Hour", "").strip()))
    return na


def pencere_kapalilari(veri: TimetableVeri, na=None) -> dict[str, set[tuple[str, str]]]:
    """Pencere (boş saat) sayımında boş sayılmayacak saatler: kapalı saatler + hazırlamanın nöbet gününde FET için
    açtığı kapalı saatler (nöbet izinden). Öğretmenin kısıtına göre kapalı olan saat, nöbet günü açılmış olsa da
    boş kaldığında pencere değildir. Yerleşim geçerliliği için musait_olmayanlar kullanılmalı."""
    from .nobet import onceki_nobet_bilgisi
    na = na if na is not None else musait_olmayanlar(veri)
    out: dict[str, set[tuple[str, str]]] = defaultdict(set, {t: set(s) for t, s in na.items()})
    for t, (gun, saatler) in onceki_nobet_bilgisi(veri.kok).items():
        out[t].update((gun, h) for h in saatler or [])
    return out


def tam_kapali_gunler(veri: TimetableVeri, na=None) -> dict[str, set[str]]:
    na = na if na is not None else musait_olmayanlar(veri)
    return {t: {g for g in veri.gunler if all((g, h) in na[t] for h in veri.saatler)} for t in veri.ogretmenler}


class _Musaitlik:
    """(gün, saat) başına kullanılabilir öğretmen sayısı; nöbet kazancı önceden hesaplanır."""

    def __init__(self, veri: TimetableVeri, na, ogretmenler, en_az_bos: int, sabit_kapali=None):
        self.anahtarlar = [(g, i) for g in veri.gunler for i in range(1, len(veri.saatler) + 1)]
        self.taban = {(g, i): sum(1 for t in ogretmenler if (g, h) not in na[t])
                      for g in veri.gunler for i, h in enumerate(veri.saatler, 1)}
        # Öğretmen t, g gününde nöbetçi olursa kapalı saatleri açılır: o saatlere +1 (sabit kapalılar hariç)
        sabit_kapali = sabit_kapali or {}
        self.kazanc = {t: {g: [(g, i) for i, h in enumerate(veri.saatler, 1)
                               if (g, h) in na[t] and (g, h) not in sabit_kapali.get(t, ())]
                           for g in veri.gunler} for t in ogretmenler | set(na)}
        self.en_az_bos = en_az_bos
        self.kumeler = ortak_kumeler(e for e in veri.aktif_etkinlikler if e.ogrenciler)

    def fazla(self, atama: dict[str, str]) -> dict[str, int]:
        """Gün -> ortak ders payı (hazırlamada o günün boş nöbetçi sınırı bu kadar daha düşer)."""
        gunluk: dict[str, set[str]] = defaultdict(set)
        for t, g in atama.items():
            gunluk[g].add(t)
        return {g: ortak_fazlalik(self.kumeler, ts) for g, ts in gunluk.items()}

    def hesapla(self, atama: dict[str, str]) -> dict[tuple[str, int], int]:
        m = dict(self.taban)
        for t, g in atama.items():
            for k in self.kazanc.get(t, {}).get(g, []):
                m[k] += 1
        fazla = self.fazla(atama)
        for g in set(atama.values()):
            for k in self.anahtarlar:
                if k[0] == g:
                    m[k] -= self.en_az_bos + fazla[g]
        return m


def _puan(m, atama, eski, ek_ceza=None):
    degisen = -sum(1 for t in atama if atama[t] != eski[t])
    if ek_ceza is None:
        return (tuple(sorted(m.values())), degisen)
    return (min(m.values()), -round(ek_ceza(atama), 6), tuple(sorted(m.values())), degisen)


def dagit(veri: TimetableVeri, nobet: list[NobetGorevi], en_az_bos: int = 4,
          ek_yasak: dict[str, set[str]] | None = None,
          tekrar: int = 30, tohum: int = 1, ek_ceza=None,
          sabit_kapali: dict[str, set[tuple[str, str]]] | None = None) -> DagitimSonucu:
    """Takas tabanlı tepe tırmanma; her tekrarda başlangıç rastgele birkaç takasla bozulur.
    Takaslar gün başına nöbetçi sayılarını (kotaları) korur.
    sabit_kapali: nöbet günü de açılmayan kapalı saatler (ör. Cuma namazı; .fet'e hazırlamada eklenir)."""
    rnd = random.Random(tohum)
    na = musait_olmayanlar(veri)
    if sabit_kapali:
        na = defaultdict(set, {t: set(s) for t, s in na.items()})
        for t, s in sabit_kapali.items():
            na[t] |= s
    ogretmenler = {t for e in veri.aktif_etkinlikler if e.ogrenciler for t in e.ogretmenler}
    eski = {n.ogretmen: n.gun for n in nobet}
    tam = tam_kapali_gunler(veri, na)
    yasak = {t: set(tam.get(t, set())) | set((ek_yasak or {}).get(t, set())) for t in eski}
    for t, g in eski.items():
        if g in yasak[t]:
            raise ValueError(f"{t}: mevcut nöbet günü {g} yasak günlerinde ({sorted(yasak[t])})")
    ms = _Musaitlik(veri, na, ogretmenler, en_az_bos, sabit_kapali)

    def puanla(a):
        return _puan(ms.hesapla(a), a, eski, ek_ceza)

    def izinli_takas(a, b, atama):
        return atama[a] != atama[b] and atama[b] not in yasak[a] and atama[a] not in yasak[b]

    def tirman(atama):
        puan = puanla(atama)
        while True:
            ciftler = [(a, b) for a in atama for b in atama if a < b and izinli_takas(a, b, atama)]
            rnd.shuffle(ciftler)
            for a, b in ciftler:
                atama[a], atama[b] = atama[b], atama[a]
                p = puanla(atama)
                if p > puan:
                    puan = p
                    break
                atama[a], atama[b] = atama[b], atama[a]
            else:
                return atama, puan

    en_iyi, en_iyi_puan = tirman(dict(eski))
    for _ in range(tekrar if len(eski) >= 2 else 0):
        baslangic = dict(eski)
        for _ in range(rnd.randint(2, 10)):
            a, b = rnd.sample(list(baslangic), 2)
            if izinli_takas(a, b, baslangic):
                baslangic[a], baslangic[b] = baslangic[b], baslangic[a]
        atama, puan = tirman(baslangic)
        if puan > en_iyi_puan:
            en_iyi, en_iyi_puan = atama, puan

    return DagitimSonucu(atama=en_iyi, eski=eski, musait=ms.hesapla(en_iyi),
                         eski_musait=ms.hesapla(eski), yasak=yasak)


def yerleri_ata(nobet: list[NobetGorevi], atama: dict[str, str]) -> list[NobetGorevi]:
    """Yeni günlere nöbet yeri dağıtır: öğretmen mümkünse eski yerini korur."""
    gun_yerleri: dict[str, list[str]] = defaultdict(list)
    for n in nobet:
        gun_yerleri[n.gun].append(n.yer)
    eski_yer = {n.ogretmen: n.yer for n in nobet}
    sonuc: list[NobetGorevi] = []
    for gun in gun_yerleri:
        bos = list(gun_yerleri[gun])
        eski_gun = {n.ogretmen: n.gun for n in nobet}
        # Önce günü değişmeyenler yerini korur, sonra gelenler eski yeri boşsa onu alır
        ogretmenler = sorted((n.ogretmen for n in nobet if atama[n.ogretmen] == gun),
                             key=lambda t: eski_gun[t] != gun)
        bekleyen = []
        for t in ogretmenler:
            if eski_yer[t] in bos:
                bos.remove(eski_yer[t])
                sonuc.append(NobetGorevi(gun, t, eski_yer[t]))
            else:
                bekleyen.append(t)
        for t in bekleyen:
            sonuc.append(NobetGorevi(gun, t, bos.pop(0)))
    sira = {g: i for i, g in enumerate(gun_yerleri)}
    yer_sira = {(n.gun, n.yer): i for i, n in enumerate(nobet)}
    return sorted(sonuc, key=lambda n: (sira[n.gun], yer_sira.get((n.gun, n.yer), 999)))


def excel_yaz(nobet: list[NobetGorevi], yol: str | Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Öğretmen Bazlı"
    ws.append(["Gün", "Adı Soyadı", "Nöbet Yeri"])
    for n in nobet:
        ws.append([n.gun, n.ogretmen, n.yer])
    for kol, gen in zip("ABC", (12, 28, 20)):
        ws.column_dimensions[kol].width = gen
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    wb.save(yol)
    return yol


def onar(veri: TimetableVeri, nobet: list[NobetGorevi], en_az_bos: int = 4,
         ek_yasak: dict[str, set[str]] | None = None) -> DagitimSonucu:
    """Yalnızca yasak güne düşen nöbetçileri düzeltir: her biri için kotaları koruyan, yasakları
    çiğnemeyen ve kullanılabilirlik puanını en çok artıran TEK takas seçilir. Liste başka değişmez."""
    na = musait_olmayanlar(veri)
    ogretmenler = {t for e in veri.aktif_etkinlikler if e.ogrenciler for t in e.ogretmenler}
    eski = {n.ogretmen: n.gun for n in nobet}
    tam = tam_kapali_gunler(veri, na)
    yasak = {t: set(tam.get(t, set())) | set((ek_yasak or {}).get(t, set())) for t in eski}
    ms = _Musaitlik(veri, na, ogretmenler, en_az_bos)
    atama = dict(eski)
    for a in [t for t in atama if atama[t] in yasak[t]]:
        if atama[a] not in yasak[a]:
            continue                       # önceki bir takasla zaten düzeldi
        adaylar = [b for b in atama if atama[b] != atama[a]
                   and atama[b] not in yasak[a] and atama[a] not in yasak[b]]
        if not adaylar:
            raise ValueError(f"{a}: yasak günden çıkarmak için uygun takas yok")

        def puan(b):
            atama[a], atama[b] = atama[b], atama[a]
            p = tuple(sorted(ms.hesapla(atama).values()))
            atama[a], atama[b] = atama[b], atama[a]
            return p
        b = max(adaylar, key=puan)
        atama[a], atama[b] = atama[b], atama[a]
    return DagitimSonucu(atama=atama, eski=eski, musait=ms.hesapla(atama),
                         eski_musait=ms.hesapla(eski), yasak=yasak)
