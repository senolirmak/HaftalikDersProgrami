"""Tekil (1 saatlik) ders darboğazı: analiz ve "art arda çift" önerisi (Özel Ayarlar, adım 6).

Neden: haftası tam dolu (boş saatsiz) bir şubede tekil parçalar dışındaki bütün dersler 2 saatlik blok ise
her günün tekil ders sayısı çift olmak zorundadır. Tekiller ikişer ikişer, uygun saatlere düşmelidir.
FET bu "çift sayı" şartını bilmez. Sona kalan tekil ders, öğretmeninin o gün uygun saati yoksa yerleşmez.
run_14–29 denemelerinde hep aynı tekil dersler bu yüzden takıldı (Rehberlik, HTDE 1 saatlik parçası…).

Çözüm: tekilleri önceden ikişer bağlamak. FET'te ConstraintTwoActivitiesGrouped kullanılır: aynı gün,
art arda, sıra serbest. Böylece çift FET için tek bir 2 saatlik blok gibi davranır.

Öneri algoritması (şube başına):
  1. Riskli şube: haftası tam dolu, 3 saatlik parçası yok ve en az iki tekili var.
     3 saatlik parçası olan şubede tekiller blok günlerine tek tek düşer; o şubeler yalnız bilgi olarak
     gösterilir.
  2. Her tekil için "takılma oranı" hesaplanır: son üretimlerde (simülasyon hariç) yerleşemediği
     denemelerin oranı.
  3. Her tekil çifti için uyum puanı hesaplanır. Ölçü, iki dersin art arda konabileceği (gün, saat)
     sayısı ve kaç günde böyle bir yer olduğudur. Sabit kapalı saatler ve Cuma namazı hesaba katılır.
     Aynı öğretmenin çifti doğal bloktur (öğretmen çakışması yok), büyük ek puan alır.
  4. Ağırlıklı en iyi eşleştirme kaba kuvvetle bulunur (şubede ≤ 10 tekil var).
     Ağırlık: uyum + 60 × iki dersin takılma oranları toplamı. Hiç ortak günü olmayan çift aday sayılmaz.
  5. "Önerilir" sayılan çiftler: takılan bir tekil içeren çiftler ve takılan dersi olan şubede aynı
     öğretmenin iki tekili. Diğerleri isteğe bağlıdır. Hiç takılmayan şubeye kısıt eklemek FET'in
     serbestliğini gereksiz yere daraltır.

Çift kaydı Kisit(tur="tekil_ardisik") satırıdır, tek satırda bir çift. Kapsam:
  {"a": {"ogretmen", "ders", "sube", "sira"}, "b": {...}, "kaynak": "oneri" | "elle"}
`sira`, aynı etkinlik grubunda birden çok 1 saatlik parça varsa kaçıncısı olduğunu verir (çoğunlukla 0).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..models import Calisma, Kisit
from .kisitlar import ogretmen_kapali

TUR = "tekil_ardisik"
TAKILMA_ESIK = 0.2       # bu orandan sık takılan tekil "darboğaz" sayılır
SON_URETIM = 10          # takılma geçmişi için bakılan son üretim çalıştırması


@dataclass
class Tekil:
    ogretmenler: list[str]
    ders: str
    sube: str
    sira: int = 0
    takilma: float = 0.0          # 0–1
    takilma_metin: str = ""

    @property
    def anahtar(self) -> tuple:
        return (self.ogretmenler[0], self.ders, self.sube, self.sira)

    def kapsam(self) -> dict:
        return {"ogretmen": self.ogretmenler[0], "ders": self.ders, "sube": self.sube, "sira": self.sira}

    @property
    def etiket(self) -> str:
        return f"{', '.join(self.ogretmenler)} · {self.ders}"

    @property
    def deger(self) -> str:
        """Form değeri (şube içinde benzersiz)."""
        return f"{self.ogretmenler[0]}|{self.ders}|{self.sira}"


@dataclass
class Cift:
    a: Tekil
    b: Tekil
    ayni_ogretmen: bool
    ortak_gun: int
    konum: int
    puan: float
    onerilir: bool = False
    kisit: Kisit | None = None    # kayıtlıysa

    @property
    def deger(self) -> str:
        return f"{self.a.sube}#{self.a.deger}#{self.b.deger}"

    @property
    def neden(self) -> str:
        n = [t for t in (self.a, self.b) if t.takilma >= TAKILMA_ESIK]
        parca = []
        if n:
            parca.append(f"takılan ders: {', '.join(dict.fromkeys(t.ogretmenler[0] for t in n))}")
        if self.ayni_ogretmen:
            parca.append("aynı öğretmen, doğal 2 saatlik blok")
        else:
            parca.append("farklı öğretmen: iki programı birbirine bağlar")
        if not self.onerilir:
            parca.append("isteğe bağlı")
        return "; ".join(parca + [f"{self.ortak_gun} günde art arda yer var"])


@dataclass
class SubeAnalizi:
    sube: str
    tekiller: list[Tekil]
    uclu: int                      # 3 saatlik parça sayısı
    dolu: bool
    kayitli: list[Cift] = field(default_factory=list)
    oneriler: list[Cift] = field(default_factory=list)

    @property
    def riskli(self) -> bool:
        return self.dolu and not self.uclu and len(self.tekiller) >= 2

    @property
    def en_cok_takilma(self) -> float:
        return max((t.takilma for t in self.tekiller), default=0.0)

    @property
    def eslesmemis(self) -> list[Tekil]:
        bagli = {t.anahtar for c in self.kayitli for t in (c.a, c.b)}
        return [t for t in self.tekiller if t.anahtar not in bagli]


# ------------------------------------------------------------------ yardımcılar

def _kapali_saatler(calisma: Calisma) -> dict[str, dict[str, set[int]]]:
    """öğretmen -> gün -> kapalı saat no (sabit kapalı + Cuma namazı)."""
    kisitlar = list(calisma.kisitlar.filter(tur="ogretmen_uygun_degil", aktif=True))
    out = {o.ad: ogretmen_kapali(kisitlar, o.ad) for o in calisma.ogretmenler.all()}
    ca = getattr(calisma, "cuma_ayari", None)
    if ca and ca.aktif and ca.kapali_saatler:
        for p in ca.personel.all():
            out.setdefault(p.ad, {}).setdefault(ca.gun, set()).update(int(x) for x in ca.kapali_saatler)
    return out


def _cift_sayisi(r) -> int:
    """Üretimde kullanılan tekil çift sayısı: hazırlamada kaydedilir; eski üretimlerde .fet'ten sayılır."""
    hz = (r.metrikler or {}).get("hazirlama") or {}
    if "tekil_cift" in hz:
        return hz["tekil_cift"]
    from pathlib import Path
    for f in sorted(Path(r.cikti_klasoru or "/yok").glob("*.fet")):
        try:
            return f.read_text(encoding="utf-8").count("<ConstraintTwoActivitiesGrouped>")
        except OSError:
            pass
    return 0


def takilma_gecmisi(calisma: Calisma, son: int = SON_URETIM) -> tuple[Counter, int]:
    """(öğretmen, ders, şube) -> yerleşemediği deneme sayısı; toplam deneme.

    Yalnız tekil eşleştirmesi olmadan yapılmış üretimler sayılır (nöbet simülasyonları da sayılmaz):
    çift sayısı sorunu kuralsız problemde tanımlıdır. Çiftli üretimlerde takılmalar çiftlerin yan etkisiyle
    başka derslere kayar; bunları darboğaz saymak her üretimden sonra yeni çift önerip kısıtları biriktirirdi.
    """
    say: Counter = Counter()
    toplam = 0
    runs = [r for r in calisma.calistirmalar.order_by("-no")
            if r.durum not in ("bekliyor", "suruyor") and not (r.parametreler or {}).get("nobetsiz")
            and _cift_sayisi(r) == 0][:son]
    for r in runs:
        for d in ((r.metrikler or {}).get("denemeler") or {}).values():
            if not d.get("toplam"):
                continue
            toplam += 1
            for y in d.get("yerlesmeyen") or []:
                p = [x.strip() for x in y.split("|")]
                if len(p) >= 3:
                    ogretmen = p[0].split(" ", 1)[-1].split(",")[0].strip()
                    say[(ogretmen, p[1], p[2])] += 1
    return say, toplam


def _plan_tekilleri(calisma: Calisma):
    """Şube -> (tekiller, 3 saatlik parça sayısı, toplam saat)."""
    from .timetable_disa import etkinlik_plani
    out: dict[str, list] = defaultdict(lambda: [[], 0, 0])
    for g in etkinlik_plani(calisma):
        if not g["sube"]:
            continue
        kayit = out[g["sube"]]
        sira = 0
        for sure in g["parcalar"]:
            kayit[2] += sure
            if sure == 1:
                kayit[0].append(Tekil(ogretmenler=list(g["ogretmenler"]), ders=g["ders"], sube=g["sube"], sira=sira))
                sira += 1
            elif sure % 2:
                kayit[1] += 1
    return out


def _uyum(a: Tekil, b: Tekil, kapali: dict, gunler: list[str], saat_nolari: list[int]) -> tuple[int, int]:
    """(art arda konabilecek gün sayısı, konum sayısı) — iki sıralama da sayılır."""
    def bos(ts, g, h):
        return all(h not in kapali.get(t, {}).get(g, set()) for t in ts)
    ayni = set(a.ogretmenler) & set(b.ogretmenler)
    gun = konum = 0
    for g in gunler:
        n = 0
        for i in range(len(saat_nolari) - 1):
            h1, h2 = saat_nolari[i], saat_nolari[i + 1]
            if ayni:
                n += bos(a.ogretmenler, g, h1) and bos(a.ogretmenler, g, h2) and bos(b.ogretmenler, g, h1) \
                     and bos(b.ogretmenler, g, h2)
            else:
                n += (bos(a.ogretmenler, g, h1) and bos(b.ogretmenler, g, h2)) \
                     + (bos(b.ogretmenler, g, h1) and bos(a.ogretmenler, g, h2))
        konum += n
        gun += n > 0
    return gun, konum


def _cift(a, b, kapali, gunler, saat_nolari, sube_darbogaz: bool) -> Cift | None:
    ayni = bool(set(a.ogretmenler) & set(b.ogretmenler))
    gun, konum = _uyum(a, b, kapali, gunler, saat_nolari)
    if not gun:
        return None
    puan = (100 if ayni else 0) + 10 * gun + konum / 4 + 60 * (a.takilma + b.takilma)
    # Yalnız aynı öğretmenin iki tekili önerilir: farklı öğretmenleri bağlamak iki programı aynı iki saate kilitler
    # (run_31–39: bu çiftler takılmayı başka derslere kaydırdı). Farklı öğretmenli eşleşmeler isteğe bağlıdır.
    onerilir = ayni and (a.takilma >= TAKILMA_ESIK or b.takilma >= TAKILMA_ESIK or sube_darbogaz)
    return Cift(a=a, b=b, ayni_ogretmen=ayni, ortak_gun=gun, konum=konum, puan=round(puan, 1), onerilir=onerilir)


def _en_iyi_eslesme(tekiller: list[Tekil], adaylar: dict[tuple, Cift]) -> list[Cift]:
    """Ağırlığı en büyük eşleştirme (tekil boşta kalabilir)."""
    en_iyi: tuple[float, list] = (0.0, [])

    def ara(kalan: list[int], secili: list[Cift], toplam: float):
        nonlocal en_iyi
        if toplam > en_iyi[0]:
            en_iyi = (toplam, list(secili))
        if len(kalan) < 2:
            return
        i, rest = kalan[0], kalan[1:]
        ara(rest, secili, toplam)                       # i boşta
        for j in rest:
            c = adaylar.get((i, j))
            if c:
                secili.append(c)
                ara([k for k in rest if k != j], secili, toplam + c.puan)
                secili.pop()

    ara(list(range(len(tekiller))), [], 0.0)
    return en_iyi[1]


def kayitli_ciftler(calisma: Calisma) -> list[Kisit]:
    return list(calisma.kisitlar.filter(tur=TUR).order_by("id"))


# ------------------------------------------------------------------ analiz

def analiz(calisma: Calisma) -> list[SubeAnalizi]:
    gunler, saat_nolari = calisma.gunler, calisma.saat_nolari
    kapali = _kapali_saatler(calisma)
    gecmis, deneme = takilma_gecmisi(calisma)
    plan = _plan_tekilleri(calisma)
    kayitlar = kayitli_ciftler(calisma)
    sonuc = []
    for sube, (tekiller, uclu, toplam) in plan.items():
        if not tekiller:
            continue
        for t in tekiller:
            n = gecmis.get((t.ogretmenler[0], t.ders, t.sube), 0)
            t.takilma = n / deneme if deneme else 0.0
            t.takilma_metin = f"{n}/{deneme}" if deneme else ""
        s = SubeAnalizi(sube=sube, tekiller=tekiller, uclu=uclu, dolu=toplam >= calisma.slot_sayisi)
        dizin = {t.anahtar: t for t in tekiller}
        for k in kayitlar:
            kp = k.kapsam or {}
            a, b = kp.get("a") or {}, kp.get("b") or {}
            if a.get("sube") != sube:
                continue
            ta = dizin.get((a.get("ogretmen"), a.get("ders"), sube, int(a.get("sira", 0))))
            tb = dizin.get((b.get("ogretmen"), b.get("ders"), sube, int(b.get("sira", 0))))
            if ta and tb:
                c = _cift(ta, tb, kapali, gunler, saat_nolari, False) or Cift(ta, tb, False, 0, 0, 0)
                c.kisit = k
                s.kayitli.append(c)
        if s.riskli:
            bos = s.eslesmemis
            darbogaz = any(t.takilma >= TAKILMA_ESIK for t in tekiller)
            adaylar = {}
            for i, a in enumerate(bos):
                for j in range(i + 1, len(bos)):
                    c = _cift(a, bos[j], kapali, gunler, saat_nolari, darbogaz)
                    if c:
                        adaylar[(i, j)] = c
            s.oneriler = sorted(_en_iyi_eslesme(bos, adaylar), key=lambda c: (not c.onerilir, -c.puan))
        sonuc.append(s)
    sonuc.sort(key=lambda s: (not s.riskli, not any(c.onerilir for c in s.oneriler), -s.en_cok_takilma, s.sube))
    return sonuc


def ozet(analizler: list[SubeAnalizi]) -> dict:
    riskli = [s for s in analizler if s.riskli]
    return {
        "riskli": len(riskli),
        "kayitli": sum(len(s.kayitli) for s in analizler),
        "bekleyen": sum(1 for s in riskli for c in s.oneriler if c.onerilir),
        "darbogaz": sum(1 for s in analizler for t in s.eslesmemis if t.takilma >= TAKILMA_ESIK),
    }


# ------------------------------------------------------------------ kayıt

def cift_ekle(calisma: Calisma, a: Tekil, b: Tekil, kaynak: str = "oneri", agirlik: float = 100) -> Kisit | None:
    """Çifti kaydeder. Tekillerden biri başka bir çiftte ise eklenmez (None)."""
    bagli = set()
    for k in kayitli_ciftler(calisma):
        for x in ((k.kapsam or {}).get("a") or {}, (k.kapsam or {}).get("b") or {}):
            bagli.add((x.get("ogretmen"), x.get("ders"), x.get("sube"), int(x.get("sira", 0))))
    if a.anahtar in bagli or b.anahtar in bagli or a.anahtar == b.anahtar:
        return None
    return Kisit.objects.create(calisma=calisma, kategori="ders", tur=TUR, agirlik=agirlik, aktif=True,
                                kapsam={"a": a.kapsam(), "b": b.kapsam(), "kaynak": kaynak},
                                aciklama="Tekil dersler art arda (Özel Ayarlar · tekil ders eşleştirme)")


def tekil_bul(analizler: list[SubeAnalizi], sube: str, deger: str) -> Tekil | None:
    for s in analizler:
        if s.sube == sube:
            return next((t for t in s.tekiller if t.deger == deger), None)
    return None


def cift_metni(kp: dict) -> str:
    a, b = (kp or {}).get("a") or {}, (kp or {}).get("b") or {}
    return (f"{a.get('sube', '?')}: {a.get('ogretmen', '?')} · {a.get('ders', '?')} + "
            f"{b.get('ogretmen', '?')} · {b.get('ders', '?')} — aynı gün art arda (1+1 saat)")
