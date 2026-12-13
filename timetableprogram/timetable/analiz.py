"""
FET'e göndermeden önce .fet verisinin hızlı tutarlılık / kapasite analizi.

Amaç: FET'in saatlerce arayıp bulamayacağı durumları (matematiksel olarak
imkânsız veya çok sıkışık) önceden yakalamak. Kontroller kasıtlı olarak basit ve
"gerekli koşul" niteliğindedir: burada HATA çıkıyorsa çözüm kesinlikle yoktur;
HATA çıkmaması ise çözümün var olduğunu garanti etmez.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .veri import TimetableVeri

HATA, UYARI, BILGI = "HATA", "UYARI", "BİLGİ"


@dataclass
class Bulgu:
    seviye: str
    konu: str
    mesaj: str


@dataclass
class OgretmenDurumu:
    ad: str
    yuk: int = 0                                   # toplam ders saati
    musait_gun_saat: dict[str, int] = field(default_factory=dict)  # gün -> müsait saat
    max_gun: int | None = None
    min_gun: int | None = None
    min_gunluk_saat: int | None = None
    en_uzun_etkinlik: int = 0
    etkinlik_sayisi: int = 0
    bloklar: list[int] = field(default_factory=list)   # etkinlik süreleri

    @property
    def musait_toplam(self) -> int:
        return sum(self.musait_gun_saat.values())

    def kullanilabilir_gunler(self) -> dict[str, int]:
        """Günlük asgari saati karşılayabilecek günler (diğerleri boş kalmak zorunda)."""
        esik = max(self.min_gunluk_saat or 1, 1)
        return {g: s for g, s in self.musait_gun_saat.items() if s >= esik}

    def kapasite(self) -> int:
        """Gün kısıtları dikkate alınarak yerleştirilebilecek en fazla saat."""
        gunler = sorted(self.kullanilabilir_gunler().values(), reverse=True)
        if self.max_gun is not None:
            gunler = gunler[: self.max_gun]
        return sum(gunler)

    @property
    def doluluk(self) -> float:
        k = self.kapasite()
        return self.yuk / k if k else float("inf")


@dataclass
class AnalizSonucu:
    bulgular: list[Bulgu]
    ogretmenler: dict[str, OgretmenDurumu]
    sinif_yukleri: dict[str, int]

    def say(self, seviye: str) -> int:
        return sum(1 for b in self.bulgular if b.seviye == seviye)


def gun_dagilimlari(sureler: list[int], gun_sayisi: int, gunluk_kapasite: int,
                    en_fazla_blok: int = 10):
    """Blokları (ders sürelerini) günlere dağıtmanın tüm yollarındaki günlük toplamları üretir.

    Simetri kırılmış (günler etiketsiz) arama; yalnızca az bloklu öğretmenler için
    çağrılmalıdır. Blok sayısı en_fazla_blok'u aşarsa None döner (kontrol atlanır).
    """
    if len(sureler) > en_fazla_blok:
        return None
    sureler = sorted(sureler, reverse=True)
    sonuc: set[tuple[int, ...]] = set()

    def ara(i: int, gunler: list[int]):
        if i == len(sureler):
            sonuc.add(tuple(sorted(gunler)))
            return
        for j in range(len(gunler)):
            if gunler[j] + sureler[i] <= gunluk_kapasite:
                gunler[j] += sureler[i]
                ara(i + 1, gunler)
                gunler[j] -= sureler[i]
        if len(gunler) < gun_sayisi:
            gunler.append(sureler[i])
            ara(i + 1, gunler)
            gunler.pop()

    ara(0, [])
    return sonuc


def gun_saat_mumkun_mu(sureler: list[int], min_gun: int | None, min_saat: int | None,
                       gun_sayisi: int, gunluk_kapasite: int) -> bool | None:
    """'En az min_gun gün' ve 'dolu günlerde en az min_saat saat' blok yapısıyla sağlanabilir mi?
    None: blok sayısı fazla, kontrol yapılmadı."""
    dagilimlar = gun_dagilimlari(sureler, gun_sayisi, gunluk_kapasite)
    if dagilimlar is None:
        return None
    return any(len(d) >= (min_gun or 0) and min(d) >= (min_saat or 0) for d in dagilimlar)


def _int(s: str, varsayilan: int | None = None) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return varsayilan


def analiz_et(veri: TimetableVeri) -> AnalizSonucu:
    bulgular: list[Bulgu] = []
    gun_sayisi, saat_sayisi = len(veri.gunler), len(veri.saatler)

    # --- Öğretmen durumları -------------------------------------------------
    od: dict[str, OgretmenDurumu] = {
        t: OgretmenDurumu(t, musait_gun_saat={g: saat_sayisi for g in veri.gunler})
        for t in veri.ogretmenler
    }
    musait_degil: dict[str, set[tuple[str, str]]] = defaultdict(set)

    for k in veri.kisitlar("ConstraintTeacherNotAvailableTimes"):
        if k.agirlik < 100:
            continue
        t = k.deger("Teacher")
        for na in k.eleman.findall("Not_Available_Time"):
            musait_degil[t].add((na.findtext("Day", "").strip(), na.findtext("Hour", "").strip()))
    for t, slotlar in musait_degil.items():
        if t in od:
            for g in veri.gunler:
                od[t].musait_gun_saat[g] = saat_sayisi - sum(1 for (d, _) in slotlar if d == g)

    # Genel (tüm öğretmenler) kısıtlar
    genel_min_gun = genel_max_gun = genel_min_saat = None
    for k in veri.kisitlar("ConstraintTeachersMinDaysPerWeek"):
        if k.agirlik >= 100:
            genel_min_gun = _int(k.deger("Minimum_Days_Per_Week"))
    for k in veri.kisitlar("ConstraintTeachersMaxDaysPerWeek"):
        if k.agirlik >= 100:
            genel_max_gun = _int(k.deger("Max_Days_Per_Week"))
    for k in veri.kisitlar("ConstraintTeachersMinHoursDaily"):
        if k.agirlik >= 100:
            genel_min_saat = _int(k.deger("Minimum_Hours_Daily"))
            if k.deger("Allow_Empty_Days", "true") != "true":
                bulgular.append(Bulgu(UYARI, "Genel", "TeachersMinHoursDaily boş güne izin vermiyor."))
    for o in od.values():
        o.min_gun, o.max_gun, o.min_gunluk_saat = genel_min_gun, genel_max_gun, genel_min_saat

    # Öğretmene özel kısıtlar (genel kısıttan daha sıkı olan geçerli)
    for k in veri.kisitlar("ConstraintTeacherMinDaysPerWeek"):
        if k.agirlik >= 100 and (o := od.get(k.deger("Teacher"))):
            v = _int(k.deger("Minimum_Days_Per_Week"))
            o.min_gun = max(filter(None, [o.min_gun, v]), default=None)
    for k in veri.kisitlar("ConstraintTeacherMaxDaysPerWeek"):
        if k.agirlik >= 100 and (o := od.get(k.deger("Teacher"))):
            v = _int(k.deger("Max_Days_Per_Week"))
            o.max_gun = min(filter(None, [o.max_gun, v]), default=None)
    for k in veri.kisitlar("ConstraintTeacherMinHoursDaily"):
        if k.agirlik >= 100 and (o := od.get(k.deger("Teacher"))):
            v = _int(k.deger("Minimum_Hours_Daily"))
            o.min_gunluk_saat = max(filter(None, [o.min_gunluk_saat, v]), default=None)

    # --- Yükler ----------------------------------------------------------------
    sinif_yukleri: dict[str, int] = defaultdict(int)
    for e in veri.aktif_etkinlikler:
        for t in e.ogretmenler:
            if t not in od:
                bulgular.append(Bulgu(HATA, t, f"Tanımsız öğretmen: {e.kisa()}"))
                continue
            od[t].yuk += e.sure
            od[t].etkinlik_sayisi += 1
            od[t].bloklar.append(e.sure)
            od[t].en_uzun_etkinlik = max(od[t].en_uzun_etkinlik, e.sure)
        siniflar = {s for ad in e.ogrenciler for s in veri.ogrenci_siniflari(ad)}
        for s in siniflar:
            sinif_yukleri[s] += e.sure
        if not e.ogretmenler:
            bulgular.append(Bulgu(BILGI, "Etkinlik", f"Öğretmensiz etkinlik: {e.kisa()}"))

    # --- Öğretmen kontrolleri -------------------------------------------------
    for o in od.values():
        if o.yuk == 0:
            continue
        kullanilabilir = o.kullanilabilir_gunler()
        if o.yuk > o.musait_toplam:
            bulgular.append(Bulgu(HATA, o.ad,
                f"Ders yükü {o.yuk} saat, müsait saat yalnızca {o.musait_toplam}."))
        elif o.yuk > o.kapasite():
            bulgular.append(Bulgu(HATA, o.ad,
                f"Ders yükü {o.yuk} saat; gün kısıtlarıyla (en fazla {o.max_gun or gun_sayisi} gün, "
                f"günde en az {o.min_gunluk_saat or 1} saat) kapasite {o.kapasite()} saat."))
        if o.min_gun:
            if o.min_gun > len(kullanilabilir):
                bulgular.append(Bulgu(HATA, o.ad,
                    f"En az {o.min_gun} gün gelmeli ama günlük en az {o.min_gunluk_saat} saat "
                    f"müsait olduğu gün sayısı {len(kullanilabilir)}."))
            if o.min_gunluk_saat and o.yuk < o.min_gun * o.min_gunluk_saat:
                bulgular.append(Bulgu(HATA, o.ad,
                    f"Ders yükü {o.yuk} saat < en az {o.min_gun} gün × günde en az "
                    f"{o.min_gunluk_saat} saat = {o.min_gun * o.min_gunluk_saat}."))
            if o.yuk < o.min_gun:
                bulgular.append(Bulgu(HATA, o.ad,
                    f"Ders yükü {o.yuk} saat, en az {o.min_gun} gün gelmesi imkânsız."))
        if (o.min_gun or o.min_gunluk_saat) and o.yuk >= (o.min_gun or 1) * (o.min_gunluk_saat or 1) \
                and o.yuk <= o.kapasite():
            mumkun = gun_saat_mumkun_mu(o.bloklar, o.min_gun, o.min_gunluk_saat,
                                        min(gun_sayisi, o.max_gun or gun_sayisi),
                                        max(o.musait_gun_saat.values(), default=saat_sayisi))
            if mumkun is False:
                bulgular.append(Bulgu(HATA, o.ad,
                    f"Ders blokları {sorted(o.bloklar, reverse=True)} ile 'en az {o.min_gun or 1} gün, "
                    f"günde en az {o.min_gunluk_saat or 1} saat' dağılımı yapılamaz."))
        if o.max_gun and o.min_gun and o.min_gun > o.max_gun:
            bulgular.append(Bulgu(HATA, o.ad, f"En az gün ({o.min_gun}) > en fazla gün ({o.max_gun})."))
        if o.en_uzun_etkinlik > max(o.musait_gun_saat.values(), default=0):
            bulgular.append(Bulgu(HATA, o.ad,
                f"{o.en_uzun_etkinlik} saatlik blok ders var ama hiçbir günde bu kadar müsait saat yok."))
        if o.kapasite() and o.yuk <= o.kapasite() and o.doluluk >= 0.9:
            bulgular.append(Bulgu(UYARI, o.ad,
                f"Çok sıkışık: yük {o.yuk} / kullanılabilir kapasite {o.kapasite()} "
                f"(%{o.doluluk * 100:.0f})."))

    # --- Sınıf kontrolleri ------------------------------------------------------
    for s, yuk in sorted(sinif_yukleri.items()):
        if yuk > veri.slot_sayisi:
            bulgular.append(Bulgu(HATA, s, f"Haftalık {yuk} saat ders var, haftada {veri.slot_sayisi} saat mevcut."))

    # --- Bölünmüş dersler: farklı gün kısıtı vs öğretmenin gün sınırı ----------
    for k in veri.kisitlar("ConstraintMinDaysBetweenActivities"):
        ids = [_int(x.text) for x in k.eleman.findall("Activity_Id")]
        min_gun = _int(k.deger("MinDays"), 1) or 1
        gereken_gun = 1 + (len(ids) - 1) * min_gun
        etk = [veri.etkinlik(i) for i in ids if veri.etkinlik(i)]
        if gereken_gun > gun_sayisi:
            bulgular.append(Bulgu(UYARI if k.agirlik < 100 else HATA, "MinDaysBetween",
                f"{len(ids)} parça, aralarında {min_gun} gün: {gereken_gun} gün gerekir "
                f"(ağırlık %{k.agirlik:g}). Etkinlikler: {ids}"))
        for t in {t for e in etk for t in e.ogretmenler}:
            o = od.get(t)
            if o and o.max_gun and len(ids) > o.max_gun:
                bulgular.append(Bulgu(UYARI, t,
                    f"{len(ids)} parçaya bölünmüş ders farklı günler istiyor ama öğretmen en fazla "
                    f"{o.max_gun} gün geliyor (ağırlık %{k.agirlik:g}). Etkinlikler: {ids}"))

    sira = {HATA: 0, UYARI: 1, BILGI: 2}
    bulgular.sort(key=lambda b: (sira[b.seviye], b.konu))
    return AnalizSonucu(bulgular=bulgular, ogretmenler=od, sinif_yukleri=dict(sinif_yukleri))
