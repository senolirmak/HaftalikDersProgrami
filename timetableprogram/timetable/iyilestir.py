"""
Geçerli (tam) bir programı yerel aramayla iyileştirme.

FET'in sıfırdan bulmakta zorlandığı 'dengeli günlük yük' hedefini, elde zaten bulunan geçerli bir
çözümden yola çıkarak sağlamaya çalışır: aynı sınıfın (öğrenci kümesinin) aynı süreli iki dersinin
yerini değiştirir. Sınıf programları her zaman dolu kalır; öğretmen tarafındaki tüm zorunlu kurallar
(çakışma, kapalı saat, derslik, en az/en fazla gün, %100 günlük sınır, haftalık boşluk, nöbet günü
3-4 ders, saat başına boş nöbetçi) her adımda artımlı olarak denetlenir. Sonuç ayrıca
dogrulama.denetle ile baştan doğrulanmalıdır.

Puan (küçük daha iyi):
  zorunlu ihlal × 10000
  + 'farklı günlerde' ihlali × 200
  + esnek günlük sınır aşımı (saat) × 50
  + Σ öğretmen (en yoğun gün − en hafif çalışılan gün) × denge
  + Σ günlük yük² × 0.1   (eşit dağılıma doğru iter)
  + 7-8 saatlik öğretmen-gün × uzun
  + öğle arasına bitişik pencere × ogle_agirlik (öğle arası ayarlıysa)
  + toplam pencere × pencere

denge / pencere / uzun ağırlıkları amaca göre AMACLAR'dan gelir (elle de verilebilir).
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass

from .nobet import NobetGorevi
from .nobet_dagitim import musait_olmayanlar, pencere_kapalilari
from .veri import TimetableVeri


PENCERE_AGIRLIK = 5
VARSAYILAN_AGIRLIK = {"denge": 5.0, "pencere": PENCERE_AGIRLIK, "uzun": 0.0}

# amaç -> (ad, açıklama, ağırlıklar, öğle penceresi: "gerekli" | "varsa" | None)
AMACLAR = {
    "denge": ("Günlük yük dengesi",
              "En yoğun ve en hafif gün farkını ve 7-8 saatlik günleri azaltır.",
              {"denge": 5.0, "pencere": 5.0, "uzun": 0.0}, None),
    "pencere": ("Pencere (boş saat) azaltma",
                "Öğretmenlerin gün içindeki iki dersi arasındaki boş saatleri azaltır; dengeyi bozmamaya çalışır.",
                {"denge": 2.0, "pencere": 40.0, "uzun": 0.0}, None),
    "ogle": ("Öğle penceresi",
             "Öğle arasına bitişik boş saatleri azaltır (dengeyi de gözetir).",
             {"denge": 5.0, "pencere": 5.0, "uzun": 0.0}, "gerekli"),
    "tumu": ("Dengeli program (önerilen)",
             "Pencere, öğle penceresi (ayarlıysa), günlük denge ve 7-8 saatlik günler birlikte.",
             {"denge": 5.0, "pencere": 20.0, "uzun": 10.0}, "varsa"),
}


def amac_agirliklari(amac: str, ozel: dict | None = None) -> dict:
    """Amacın ağırlıkları; ozel'deki None olmayan değerler üzerine yazılır."""
    w = dict(AMACLAR.get(amac, AMACLAR["denge"])[2])
    w.update({k: float(v) for k, v in (ozel or {}).items() if v is not None and k in w})
    return w


@dataclass
class IyilestirmeSonucu:
    yer: dict
    baslangic: float
    bitis: float
    adim: int
    kabul: int


TAVAN = 2      # 'tavan' ölçütü: öğretmen başına hedeflenen en çok haftalık pencere


class _Durum:
    def __init__(self, veri: TimetableVeri, yer: dict, nobet: list[NobetGorevi], min_ders: int, max_ders: int,
                 en_az_bos: int, saat_bazli_bos: dict[int, int], ogle_sonra: int | None = None,
                 ogle_agirlik: float = 300, agirlik: dict | None = None, seviye: dict | None = None,
                 nobet_gunu_haric: bool = False, tavan: int = TAVAN):
        self.v = veri
        # nobet_gunu_haric: True ise 'pencere', 'tavan', 'tavan_kare' ölçütleri (ve yumuşak pencere puanı) öğretmenin nöbet
        # günündeki boşlukları saymaz (pencere_sayisi ile aynı tanım). Zorunlu kurallar (FET boşluk sınırları dahil,
        # self.na) ve 'ogle_once' değişmez. Varsayılan False: eski davranış.
        self.nobet_gunu_haric = nobet_gunu_haric
        # seviye: aşamalı (sözlük sıralı) puan; {ölçüt: ağırlık} (bkz. asamali.py). Verilirse yumuşak puan
        # yalnız bu ölçütlerden oluşur; zorunlu ve korunan ('farklı günlerde', esnek günlük sınır) çok daha ağırdır.
        self.seviye = seviye
        self.tavan = tavan          # 'tavan' ölçütü: öğretmen başına izin verilen haftalık pencere
        self.Z = 1e15 if seviye else 10000          # zorunlu ihlal başına
        self.M = 1e12 if seviye else 200            # 'farklı günlerde' ihlali başına
        self.E = 1e12 if seviye else 50             # esnek günlük sınır aşımı (saat) başına
        w = {**VARSAYILAN_AGIRLIK, **(agirlik or {})}
        self.w_denge, self.w_pencere, self.w_uzun = w["denge"], w["pencere"], w["uzun"]
        self.ogle = (ogle_sonra - 1, ogle_sonra) if ogle_sonra else ()   # öğle arasına bitişik saatler (0 tabanlı)
        self.ogle_agirlik = ogle_agirlik
        self.G = list(veri.gunler)
        self.H = {h: i for i, h in enumerate(veri.saatler)}
        self.ns = len(veri.saatler)
        self.na = defaultdict(set, {t: {(g, self.H[h]) for (g, h) in s} for t, s in musait_olmayanlar(veri).items()})
        # pencere sayımı: nöbet gününde açılan kapalı saatler de boş sayılmaz (yerleşim için self.na)
        self.pk = defaultdict(set, {t: {(g, self.H[h]) for (g, h) in s if h in self.H}
                                    for t, s in pencere_kapalilari(veri).items()})
        self.akt = {e.id: e for e in veri.aktif_etkinlikler}
        # yerleşim: id -> [gün, başlangıç indeksi, odalar]
        self.yer = {i: [g, self.H[h], list(r)] for i, (g, h, r) in yer.items() if i in self.akt and g}
        self.ogr = defaultdict(dict)    # öğretmen -> {(g, i): id}
        self.oda = defaultdict(dict)    # oda -> {(g, i): id}
        self.sube = defaultdict(dict)   # öğrenci kümesi -> {(g, i): id}  (Kempe zinciri için)
        for i, (g, b, rr) in self.yer.items():
            e = self.akt[i]
            for k in range(e.sure):
                for t in e.ogretmenler:
                    self.ogr[t][(g, b + k)] = i
                for r in rr:
                    self.oda[r][(g, b + k)] = i
                for o in e.ogrenciler:
                    self.sube[o][(g, b + k)] = i
        # kurallar
        self.max_gun = defaultdict(lambda: len(self.G))
        self.min_gun = defaultdict(int)
        self.sert = {}
        self.esnek = {}
        self.bosluk = None
        for k in veri.kisitlar("ConstraintTeacherMaxDaysPerWeek"):
            if k.agirlik >= 100:
                t = k.deger("Teacher")
                self.max_gun[t] = min(self.max_gun[t], int(k.deger("Max_Days_Per_Week")))
        for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek"):
            if k.agirlik >= 100:
                t = k.deger("Teacher")
                self.min_gun[t] = max(self.min_gun[t], int(k.deger("Minimum_Days_Per_Week")))
        for k in veri.kisitlar("ConstraintTeacherMaxHoursDaily"):
            t, n = k.deger("Teacher_Name"), int(k.deger("Maximum_Hours_Daily"))
            hedef = self.sert if k.agirlik >= 100 else self.esnek
            hedef[t] = min(hedef.get(t, 99), n)
        # günlük en az ders (%100): öğretmen -> (en az, boş gün serbest mi); genel kısıt herkese, özel kısıt biriktirilir
        self.min_saat = {}
        self.min_saat_genel = None
        for k in veri.kisitlar("ConstraintTeachersMinHoursDaily"):
            if k.agirlik >= 100:
                self.min_saat_genel = (int(k.deger("Minimum_Hours_Daily")), k.deger("Allow_Empty_Days") != "false")
        for k in veri.kisitlar("ConstraintTeacherMinHoursDaily"):
            if k.agirlik >= 100:
                t = k.deger("Teacher")
                yeni = (int(k.deger("Minimum_Hours_Daily")), k.deger("Allow_Empty_Days") != "false")
                eski = self.min_saat.get(t)
                self.min_saat[t] = yeni if eski is None else (max(eski[0], yeni[0]), eski[1] and yeni[1])
        for k in veri.kisitlar("ConstraintTeachersMaxGapsPerWeek"):
            if k.agirlik >= 100:
                self.bosluk = int(k.deger("Max_Gaps"))
        self.bosluk_t = {}                # öğretmene özel haftalık boşluk sınırı (genelle birlikte en küçüğü geçerli)
        for k in veri.kisitlar("ConstraintTeacherMaxGapsPerWeek"):
            if k.agirlik >= 100:
                t = k.deger("Teacher_Name")
                self.bosluk_t[t] = min(self.bosluk_t.get(t, 99), int(k.deger("Max_Gaps")))
        self.gunluk_bosluk = {}           # öğretmen -> günlük en fazla boşluk (%100)
        for k in veri.kisitlar("ConstraintTeachersMaxGapsPerDay"):
            if k.agirlik >= 100:
                for t in veri.ogretmenler:
                    self.gunluk_bosluk[t] = min(self.gunluk_bosluk.get(t, 99), int(k.deger("Max_Gaps")))
        for k in veri.kisitlar("ConstraintTeacherMaxGapsPerDay"):
            if k.agirlik >= 100:
                t = k.deger("Teacher_Name")
                self.gunluk_bosluk[t] = min(self.gunluk_bosluk.get(t, 99), int(k.deger("Max_Gaps")))
        self.aralik = defaultdict(list)   # öğretmen -> [(başlangıç saati, en fazla gün)]
        for k in veri.kisitlar("ConstraintTeacherIntervalMaxDaysPerWeek"):
            if k.agirlik >= 100 and k.deger("Interval_Start_Hour") in self.H:
                self.aralik[k.deger("Teacher_Name")].append((self.H[k.deger("Interval_Start_Hour")],
                                                             int(k.deger("Max_Days_Per_Week"))))
        # Öğretmenin belli gün en az n saati (boş gün olamaz): yalnız tek öğretmenli, tek günlük seçimler
        from .dogrulama import secim_alt_sinirlari
        self.gelmeli = defaultdict(list)  # öğretmen -> [(gün, {saat sırası}, en az)]
        for ids, slot, n, agirlik, _y in secim_alt_sinirlari(veri):
            gunler = {g for g, _ in slot}
            etk = [veri.etkinlik(i) for i in ids if veri.etkinlik(i)]
            if agirlik < 100 or len(gunler) != 1 or not etk:
                continue
            # seçim öğretmenin etkinlikleriyse (timetablekopru öğretmenin tüm etkinliklerini yazar) slotları ogr[t]'den sayılır
            ortak = set(etk[0].ogretmenler).intersection(*(e.ogretmenler for e in etk[1:]))
            if len(ortak) == 1:
                self.gelmeli[ortak.pop()].append((next(iter(gunler)), {self.H[h] for _, h in slot if h in self.H}, n))
        self.grup = []                    # (id1, id2): aynı gün art arda, sıra serbest (tekil çiftler)
        self.akt_grup = defaultdict(list)
        for k in veri.kisitlar("ConstraintTwoActivitiesGrouped"):
            if k.agirlik >= 100:
                a, b = int(k.deger("First_Activity_Id")), int(k.deger("Second_Activity_Id"))
                if a in self.akt and b in self.akt:
                    for i in (a, b):
                        self.akt_grup[i].append(len(self.grup))
                    self.grup.append((a, b))
        self.mindays = []                 # (ids, min gün farkı)
        self.akt_mindays = defaultdict(list)
        self.ardisik = []                 # 'aynı güne düşerse ardışık olsun' (FET bunu kesin uygular)
        for k in veri.kisitlar("ConstraintMinDaysBetweenActivities"):
            ids = [int(x.text) for x in k.eleman.findall("Activity_Id")]
            n = len(self.mindays)
            self.mindays.append(ids)
            self.ardisik.append((k.deger("Consecutive_If_Same_Day") or "").strip().lower() == "true")
            for i in ids:
                self.akt_mindays[i].append(n)
        # FET'in 'etkinlikler seçili saatlerde en fazla eşzamanlı' kısıtları (nöbetçi boşluğu FET'te böyle uygulanır):
        # gün -> [(etkinlik kümesi, o günün seçili saat indeksleri, en fazla)]
        self.eszaman = defaultdict(list)
        for k in veri.kisitlar("ConstraintActivitiesMaxSimultaneousInSelectedTimeSlots"):
            if k.agirlik < 100:
                continue
            ids = frozenset(int(x.text) for x in k.eleman.findall("Activity_Id"))
            enfazla = int(k.deger("Max_Number_of_Simultaneous_Activities"))
            gunler = defaultdict(set)
            for x in k.eleman.findall("Selected_Time_Slot"):
                g, h = x.findtext("Selected_Day", "").strip(), x.findtext("Selected_Hour", "").strip()
                if h in self.H:
                    gunler[g].add(self.H[h])
            for g, saatler in gunler.items():
                self.eszaman[g].append((ids, saatler, enfazla))
        self.nobet_gunu = {n.ogretmen: n.gun for n in nobet}
        self.gun_nobetci = defaultdict(list)
        for n in nobet:
            self.gun_nobetci[n.gun].append(n.ogretmen)
        self.nmin, self.nmax = min_ders, max_ders
        self.esik = [saat_bazli_bos.get(i + 1, en_az_bos) for i in range(self.ns)]
        # gün+saat istisnası: saat_bazli_bos içinde (gün, saat no) anahtarlar
        self.esik_gs = {(k[0], k[1] - 1): v for k, v in saat_bazli_bos.items() if isinstance(k, tuple)}
        # sınıf (öğrenci kümesi) + süre -> etkinlikler (takas adayları)
        self.takas_kume = defaultdict(list)
        for i, e in self.akt.items():
            if i in self.yer:
                self.takas_kume[(tuple(sorted(e.ogrenciler)), e.sure)].append(i)
        self.kumeler = [v for v in self.takas_kume.values() if len(v) > 1]

    # --- öğretmen puanı -----------------------------------------------------
    def gunluk(self, t):
        d = dict.fromkeys(self.G, 0)
        for (g, _) in self.ogr[t]:
            d[g] += 1
        return d

    def pencere_sayisi(self, t) -> int:
        """Öğretmenin haftalık pencere (gün içi boş saat) sayısı; kapalı saatler (self.pk) ve nöbet günü sayılmaz
        (nöbet gününde açılan saatler boş sayılır ama pencere sayılmaz; odaklı iyileştirme bunları işleme katmaz)."""
        sl = self.ogr[t]
        n = 0
        for g in self.G:
            if g == self.nobet_gunu.get(t):
                continue
            ii = [i for (gg, i) in sl if gg == g]
            if ii:
                n += sum(1 for i in range(min(ii), max(ii) + 1) if (g, i) not in sl and (g, i) not in self.pk[t])
        return n

    def timetable_bosluk(self, t) -> int:
        """Öğretmenin FET'in saydığı haftalık boşluk sayısı (nöbet günü açılan saatler boşluk sayılır; self.na)."""
        sl = self.ogr[t]
        n = 0
        for g in self.G:
            ii = [i for (gg, i) in sl if gg == g]
            if ii:
                n += sum(1 for i in range(min(ii), max(ii) + 1) if (g, i) not in sl and (g, i) not in self.na[t])
        return n

    def ogretmen_puani(self, t) -> tuple[int, float]:
        """(zorunlu ihlal sayısı, yumuşak puan)"""
        sl = self.ogr[t]
        d = self.gunluk(t)
        zor = 0
        calisilan = [x for x in d.values() if x]
        if len(calisilan) > self.max_gun[t]:
            zor += len(calisilan) - self.max_gun[t]
        if len(calisilan) < self.min_gun[t]:
            zor += self.min_gun[t] - len(calisilan)
        if t in self.sert:
            zor += sum(max(0, x - self.sert[t]) for x in d.values())
        ms = self.min_saat.get(t) or self.min_saat_genel
        if ms:
            n, bos_izin = ms
            zor += sum(max(0, n - x) for x in d.values() if x or not bos_izin)
        sinirlar = [x for x in (self.bosluk, self.bosluk_t.get(t)) if x is not None]
        ogle = bos = bos_fet = 0
        ng_haric = self.nobet_gunu.get(t) if self.nobet_gunu_haric else None
        for g in self.G:
            ii = [i for (gg, i) in sl if gg == g]
            if ii:
                ilk, son = min(ii), max(ii)
                if g != ng_haric:
                    bos += sum(1 for i in range(ilk, son + 1) if (g, i) not in sl and (g, i) not in self.pk[t])
                bos_fet += sum(1 for i in range(ilk, son + 1) if (g, i) not in sl and (g, i) not in self.na[t])
                ogle += sum(1 for i in self.ogle if ilk < i < son and (g, i) not in sl and (g, i) not in self.pk[t])
        # Zorunlu boşluk sınırları FET'in saydığı gibi (self.na: nöbet günü açılan saatler boşluktur);
        # pencere ölçütü (bos) ise kısıta göre kapalı saatleri saymaz (self.pk).
        if sinirlar:
            zor += max(0, bos_fet - min(sinirlar))
        if t in self.gunluk_bosluk:
            zor += sum(max(0, n - self.gunluk_bosluk[t]) for n in self._gun_bosluklari(t, self.na).values())
        for bas, n in self.aralik.get(t, ()):
            zor += max(0, len({g for (g, i) in sl if i >= bas}) - n)
        for g, saatler, n in self.gelmeli.get(t, ()):
            zor += max(0, n - sum(1 for i in saatler if (g, i) in sl))
        ng = self.nobet_gunu.get(t)
        if ng:
            x = d[ng]
            zor += max(0, self.nmin - x) + max(0, x - self.nmax)
        yum = 0.0
        if t in self.esnek:
            yum += self.E * sum(max(0, x - self.esnek[t]) for x in d.values())
        if self.seviye:
            o = self.ogretmen_olcutleri(t, d, bos)
            return zor, yum + sum(w * o[m] for m, w in self.seviye.items())
        if calisilan:
            yum += self.w_denge * (max(calisilan) - min(calisilan))
        yum += 0.1 * sum(x * x for x in d.values())
        if self.w_uzun:
            yum += self.w_uzun * sum(1 for x in d.values() if x >= 7)
        yum += self.ogle_agirlik * ogle
        yum += self.w_pencere * bos           # pencereyi artırarak denge kurmasın
        return zor, yum

    def _gun_bosluklari(self, t, kapali=None) -> dict:
        """Gün -> boşluk. kapali: boş sayılmayan saatler (varsayılan self.pk: pencere ölçütü; FET sınırı için self.na).
        Pencere ölçütünde (kapali verilmemiş) nobet_gunu_haric açıksa öğretmenin nöbet günü hiç yazılmaz."""
        sl = self.ogr[t]
        kp = (kapali if kapali is not None else self.pk)[t]
        atla = self.nobet_gunu.get(t) if (kapali is None and self.nobet_gunu_haric) else None
        out = {}
        for g in self.G:
            ii = [i for (gg, i) in sl if gg == g]
            if ii and g != atla:
                out[g] = sum(1 for i in range(min(ii), max(ii) + 1) if (g, i) not in sl and (g, i) not in kp)
        return out

    def ogretmen_olcutleri(self, t, d: dict | None = None, bos: int | None = None) -> dict:
        """Aşamalı iyileştirmenin öğretmen ölçütleri (asamali.OLCUTLER):
          tek      : yalnız 1 saatlik dersi olan gün sayısı
          denge    : nöbet günü dışındaki çalışılan günlerde (en yoğun − en hafif) ders saati
          kare     : aynı günlerin ders saati kareleri toplamı (dengeye doğru iten ikincil ölçüt)
          ogle_once: öğle arasından hemen önceki saatin pencere olduğu gün sayısı
          pencere  : haftalık pencere (gün içi iki ders arası boş saat; kapalı saat sayılmaz)
          tavan    : pencerenin TAVAN'ı aşan kısmı (öğretmen başına max(0, pencere − TAVAN))
          tavan_kare: aynı fazlanın karesi (en kötü öğretmenleri önce çekmeye iten ikincil ölçüt)"""
        sl = self.ogr[t]
        d = d if d is not None else self.gunluk(t)
        if bos is None:
            bos = sum(self._gun_bosluklari(t).values())
        ng = self.nobet_gunu.get(t)
        gunler = [x for g, x in d.items() if x and g != ng]
        ogle_once = 0
        if self.ogle:
            i = self.ogle[0]
            for g in self.G:
                ii = [k for (gg, k) in sl if gg == g]
                if ii and min(ii) < i < max(ii) and (g, i) not in sl and (g, i) not in self.pk[t]:
                    ogle_once += 1
        fazla = max(0, bos - self.tavan)
        return {"tek": sum(1 for x in d.values() if x == 1),
                "denge": (max(gunler) - min(gunler)) if gunler else 0,
                "kare": sum(x * x for x in gunler),
                "ogle_once": ogle_once, "pencere": bos, "tavan": fazla, "tavan_kare": fazla * fazla}

    def grup_ihlali(self, n) -> int:
        a, b = self.grup[n]
        ya, yb = self.yer.get(a), self.yer.get(b)
        if not ya or not yb:
            return 0
        if ya[0] != yb[0]:
            return 1
        return 0 if ya[1] + self.akt[a].sure == yb[1] or yb[1] + self.akt[b].sure == ya[1] else 1

    def _md_ceza(self, n) -> float:
        x = self.mindays_ihlali(n)
        return self.Z if x == 50 and self.seviye else self.M * x

    def nobet_ihlali(self, g) -> int:
        top = 0
        for i in range(self.ns):
            bos = sum(1 for t in self.gun_nobetci.get(g, []) if (g, i) not in self.ogr[t] and (g, i) not in self.na[t])
            top += max(0, self.esik_gs.get((g, i), self.esik[i]) - bos)
        for ids, saatler, enfazla in self.eszaman.get(g, ()):
            say = defaultdict(int)
            for a in ids:
                y = self.yer.get(a)
                if y and y[0] == g:
                    for k in range(self.akt[a].sure):
                        if y[1] + k in saatler:
                            say[y[1] + k] += 1
            top += sum(max(0, n - enfazla) for n in say.values())
        return top

    def mindays_ihlali(self, n) -> int:
        """0: uygun; 1: parçalar aynı günde (yumuşak); 50: aynı günde ve ardışık değil — 'ardışık olsun' açıksa
        FET bunu kesin uygular (× 200 = 10000, zorunlu ihlal düzeyi)."""
        if self.ardisik[n]:
            gunler = defaultdict(list)
            for i in self.mindays[n]:
                if i in self.yer:
                    gunler[self.yer[i][0]].append((self.yer[i][1], self.akt[i].sure))
            for parcalar in gunler.values():
                parcalar.sort()
                if any(b2 != b1 + s1 for (b1, s1), (b2, _) in zip(parcalar, parcalar[1:])):
                    return 50
        gs = [self.yer[i][0] for i in self.mindays[n] if i in self.yer]
        return 1 if len(gs) != len(set(gs)) else 0

    def toplam(self) -> float:
        z, y = 0, 0.0
        for t in self.v.ogretmenler:
            a, b = self.ogretmen_puani(t)
            z, y = z + a, y + b
        z += sum(self.nobet_ihlali(g) for g in self.G)
        z += sum(self.grup_ihlali(n) for n in range(len(self.grup)))
        y += sum(self._md_ceza(n) for n in range(len(self.mindays)))
        return self.Z * z + y

    # --- hareket --------------------------------------------------------------
    def _kaldir(self, i):
        g, b, rr = self.yer[i]
        e = self.akt[i]
        for k in range(e.sure):
            for t in e.ogretmenler:
                del self.ogr[t][(g, b + k)]
            for r in rr:
                del self.oda[r][(g, b + k)]
            for o in e.ogrenciler:
                if self.sube[o].get((g, b + k)) == i:
                    del self.sube[o][(g, b + k)]

    def _bos_mu(self, i, g, b) -> bool:
        e = self.akt[i]
        for k in range(e.sure):
            s = (g, b + k)
            if any(s in self.ogr[t] or s in self.na[t] for t in e.ogretmenler):
                return False
            if any(s in self.oda[r] for r in self.yer[i][2]):
                return False
        return True

    def _koy(self, i, g, b) -> None:
        e = self.akt[i]
        for k in range(e.sure):
            for t in e.ogretmenler:
                self.ogr[t][(g, b + k)] = i
            for r in self.yer[i][2]:
                self.oda[r][(g, b + k)] = i
            for o in e.ogrenciler:
                self.sube[o][(g, b + k)] = i
        self.yer[i][0], self.yer[i][1] = g, b

    def yerel_puan(self, ids) -> float:
        ts = {t for i in ids for t in self.akt[i].ogretmenler}
        gunler = {self.yer[i][0] for i in ids}
        z, y = 0, 0.0
        for t in ts:
            a, b = self.ogretmen_puani(t)
            z, y = z + a, y + b
        z += sum(self.nobet_ihlali(g) for g in gunler)
        z += sum(self.grup_ihlali(n) for n in {n for i in ids for n in self.akt_grup[i]})
        md = {n for i in ids for n in self.akt_mindays[i]}
        y += sum(self._md_ceza(n) for n in md)
        return self.Z * z + y

    def takas(self, a, b) -> float | None:
        """a ile b'nin yerini değiştir; puan farkını döndür (geçersizse geri alır, None)."""
        ga, ba, _ = self.yer[a]
        gb, bb, _ = self.yer[b]
        if (ga, ba) == (gb, bb):
            return None
        # önceki puan: etkilenen günleri iki tarafta da kapsa
        once_g = {ga, gb}
        once = self._yerel_with_days((a, b), once_g)
        self._kaldir(a)
        self._kaldir(b)
        if not self._bos_mu(a, gb, bb):
            self._koy(a, ga, ba)
            self._koy(b, gb, bb)
            return None
        self._koy(a, gb, bb)
        if not self._bos_mu(b, ga, ba):
            self._kaldir(a)
            self._koy(a, ga, ba)
            self._koy(b, gb, bb)
            return None
        self._koy(b, ga, ba)
        sonra = self._yerel_with_days((a, b), once_g)
        return sonra - once

    def _yerel_with_days(self, ids, gunler) -> float:
        ts = {t for i in ids for t in self.akt[i].ogretmenler}
        z, y = 0, 0.0
        for t in ts:
            p, q = self.ogretmen_puani(t)
            z, y = z + p, y + q
        z += sum(self.nobet_ihlali(g) for g in gunler)
        z += sum(self.grup_ihlali(n) for n in {n for i in ids for n in self.akt_grup[i]})
        md = {n for i in ids for n in self.akt_mindays[i]}
        y += sum(self._md_ceza(n) for n in md)
        return self.Z * z + y

    def kempe(self, a, b, sinir: int = 40) -> float | None:
        """a ile b'nin zaman dilimleri arasında Kempe zinciri: a'nın dilimindeki ve b'nin dilimindeki, öğretmen ya da
        şube üzerinden bağlı bütün dersler yer değiştirir (yalnız dilimlere tam oturan, aynı süreli dersler).
        Takasın yol açacağı öğretmen/şube çakışması böylece zincirle çözülür. Puan farkını döndürür; geçersizse
        hiçbir şey değişmez (None). Geri almak için geri_al_kempe()."""
        ga, ba, _ = self.yer[a]
        gb, bb, _ = self.yer[b]
        d = self.akt[a].sure
        if self.akt[b].sure != d or (ga == gb and abs(ba - bb) < d):
            return None
        dilim = ((ga, ba), (gb, bb))
        bilesen = {a: 0, b: 1}
        kuyruk = [a, b]
        while kuyruk:
            i = kuyruk.pop()
            g, h = dilim[1 - bilesen[i]]
            e = self.akt[i]
            haritalar = [self.ogr[t] for t in e.ogretmenler] + [self.sube[o] for o in e.ogrenciler]
            for harita in haritalar:
                for k in range(d):
                    j = harita.get((g, h + k))
                    if j is None or j in bilesen:
                        if j is not None and bilesen[j] == bilesen[i]:
                            return None
                        continue
                    yj = self.yer[j]
                    if self.akt[j].sure != d or yj[0] != g or yj[1] != h:
                        return None
                    bilesen[j] = 1 - bilesen[i]
                    kuyruk.append(j)
                    if len(bilesen) > sinir:
                        return None
        ids = list(bilesen)
        gunler = {ga, gb}
        once = self._yerel_with_days(ids, gunler)
        for i in ids:
            self._kaldir(i)
        konan = []
        for i in ids:
            g, h = dilim[1 - bilesen[i]]
            if not self._bos_mu(i, g, h):
                for x in konan:
                    self._kaldir(x)
                for x in ids:
                    g0, h0 = dilim[bilesen[x]]
                    self._koy(x, g0, h0)
                return None
            self._koy(i, g, h)
            konan.append(i)
        self._son_kempe = (ids, bilesen, dilim)
        return self._yerel_with_days(ids, gunler) - once

    def geri_al_kempe(self):
        ids, bilesen, dilim = self._son_kempe
        for i in ids:
            self._kaldir(i)
        for i in ids:
            g, h = dilim[bilesen[i]]
            self._koy(i, g, h)

    def geri_al(self, a, b):
        """Geçerli bir takası geri al (takas simetrik)."""
        ga, ba, _ = self.yer[a]
        gb, bb, _ = self.yer[b]
        self._kaldir(a)
        self._kaldir(b)
        self._koy(a, gb, bb)
        self._koy(b, ga, ba)

    def cikti(self) -> dict:
        return {i: (g, self.v.saatler[b], list(rr)) for i, (g, b, rr) in self.yer.items()}


def iyilestir(veri: TimetableVeri, yer: dict, nobet: list[NobetGorevi], min_ders=3, max_ders=4, en_az_bos=4,
              saat_bazli_bos=None, adim=200000, sicaklik=20.0, tohum=1, ilerleme=None,
              ogle_sonra: int | None = None, ogle_agirlik: float = 300,
              agirlik: dict | None = None, seviye: dict | None = None, kempe: float = 0.0,
              odak_pencere: float = 0.0, odak_tavan: int = 0, nobet_gunu_haric: bool = False,
              tavan: int = TAVAN) -> IyilestirmeSonucu:
    """Benzetimli tavlama ile takas araması. En iyi (en düşük puanlı) durumu döndürür.
    kempe: hamlelerin bu oranı ikili takas yerine Kempe zinciridir (0: yalnız takas).
    odak_pencere: hamlelerin bu oranında takasın bir tarafı, haftalık penceresi (boş saati) olan bir öğretmenin dersidir;
    öğretmen pencere sayısının karesiyle orantılı çekilir, yani en çok boşluğu olanlara odaklanılır (0: tamamen rastgele).
    odak_tavan: verilirse yalnız bu sayıdan fazla penceresi olanlar, aşan kısmın karesiyle orantılı çekilir."""
    rnd = random.Random(tohum)
    d = _Durum(veri, yer, nobet, min_ders, max_ders, en_az_bos, saat_bazli_bos or {}, ogle_sonra, ogle_agirlik, agirlik,
               seviye, nobet_gunu_haric, tavan)
    puan = d.toplam()
    baslangic = puan
    en_iyi, en_iyi_yer = puan, d.cikti()
    kabul = 0
    kume_of = {i: k for k in d.kumeler for i in k}
    odak_ids: list = []
    odak_w: list = []
    for n in range(adim):
        T = sicaklik * (1 - n / adim) + 0.01
        if odak_pencere and n % 500 == 0:       # pencere sayıları hamlelerle değişir: ağırlıklar düzenli tazelenir
            odak_ids, odak_w = [], []
            for t in veri.ogretmenler:
                pen = d.pencere_sayisi(t) if d.ogr[t] else 0
                pen = max(0, pen - odak_tavan)      # odak_tavan 0 ise pencere sayısının kendisi
                if not pen:
                    continue
                for i in {x for x in d.ogr[t].values() if x in kume_of}:
                    odak_ids.append(i)
                    odak_w.append(pen * pen)
        if odak_ids and rnd.random() < odak_pencere:
            a = rnd.choices(odak_ids, weights=odak_w)[0]
            b = rnd.choice([x for x in kume_of[a] if x != a])
        else:
            kume = rnd.choice(d.kumeler)
            a, b = rnd.sample(kume, 2)
        zincir = kempe and rnd.random() < kempe
        fark = d.kempe(a, b) if zincir else d.takas(a, b)
        if fark is None:
            continue
        if fark <= 0 or rnd.random() < math.exp(-fark / T):
            puan += fark
            kabul += 1
            if puan < en_iyi - 1e-9:
                en_iyi, en_iyi_yer = puan, d.cikti()
        elif zincir:
            d.geri_al_kempe()
        else:
            d.geri_al(a, b)
        if ilerleme and n % 20000 == 0:
            ilerleme(n, puan, en_iyi)
    return IyilestirmeSonucu(en_iyi_yer, baslangic, en_iyi, adim, kabul)
