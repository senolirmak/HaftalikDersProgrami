"""
fet-cl'in ürettiği tam çözümleri bulma ve öğretmen haftalık programına dönüştürme.

Başarılı bir çalıştırma şu dosyaları bırakır (bkz. calistirici.py):
    .../timetables/<ad>/<ad>_activities.xml            -> yerleşimler (gün, saat, derslik)
    .../timetables/<ad>/<ad>_data_and_timetable.fet    -> tüm veri (öğretmen, ders, sınıf, kısıtlar)
Süre dolan çalıştırmaların "<ad>-highest" / "<ad>-current" dizinleri eksik çözüm olduğundan alınmaz.
"""

from __future__ import annotations

import colorsys
import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from django.conf import settings

from .nobet import NobetGorevi, nobet_oku
from .nobet_dagitim import pencere_kapalilari
from .veri import TimetableVeri, oku

# Öğretmen programında birlikte girilen öğretmenlerin ("+ ...") gösterilmeyeceği dersler
ORTAK_OGRETMEN_GIZLI_DERSLER = {"BEDEN EĞİTİMİ VE SPOR/GÖRSEL SANATLAR/MÜZİK", "GÖRSEL SANATLAR/MÜZİK"}


def cikti_koku() -> Path:
    """Kabul edilmiş çözümlerin kökü (proje içinde)."""
    return Path(getattr(settings, "TIMETABLE_CIKTI_DIZINI", Path.cwd() / "timetable_ciktilar")).resolve()


def calisma_koku() -> Path:
    """Yeni çalıştırmaların ve kabul görmemiş çalışmaların bekleme kökü (proje dışında)."""
    return Path(getattr(settings, "TIMETABLE_CALISMA_DIZINI", Path.home() / "tmp" / "timetable_calismalar")).resolve()


BEKLEYEN_ONEKI = "bekleyen/"   # bekleme kökündeki çözümlerin kimlik öneki (URL'de iki kök karışmasın)
DENEME_DIZINI = "ayarlar_denemeleri"   # ayarlar app'inin kısa denemeleri: <kök>/ayarlar_denemeleri/<deneme>/cozum/p<n>/timetables/<ad>


# --------------------------------------------------------------------------- çözüm bulma

@dataclass
class Cozum:
    kimlik: str            # köke göre timetables/<ad> dizininin göreli yolu; bekleyenlerde "bekleyen/" önekli
    dizin: Path
    ad: str
    tarih: datetime
    kok: Path              # cikti_koku() ya da calisma_koku()

    @property
    def kabul_edildi(self) -> bool:
        return self.kok == cikti_koku()

    @property
    def goreli(self) -> str:
        """Köke göre yol (önek olmadan)."""
        return self.kimlik.removeprefix(BEKLEYEN_ONEKI)

    @property
    def deneme(self) -> bool:
        """Ayarlar'daki kısa denemelerden birinin çözümü mü (bekleme kökünde)?"""
        return not self.kabul_edildi and self.goreli.startswith(DENEME_DIZINI + "/")

    @property
    def calisma(self) -> str:
        """Çalıştırmanın köke göre en üst dizini (<kök>/<calisma>/...). Deneme çözümlerinde bir ad
        (deneme_<zaman>_<p>); kabulde bu adla ayrı bir çalışma dizinine çıkarılır."""
        parcalar = self.goreli.split("/")
        if self.deneme:
            return "_".join(["deneme", parcalar[1]] + [x for x in parcalar[3:-2] if x != "timetables"])
        return parcalar[0]

    @property
    def gecersiz(self) -> bool:
        return "GECERSIZ" in self.kimlik.upper()

    @property
    def xml(self) -> Path:
        return self.dizin / f"{self.ad}_activities.xml"

    @property
    def fet(self) -> Path:
        return self.dizin / f"{self.ad}_data_and_timetable.fet"

    @property
    def yumusak_catismalar(self) -> Path:
        return self.dizin / f"{self.ad}_soft_conflicts.txt"

    def nobet_dosyasi(self) -> Path | None:
        """Çözüm dizininden yukarı doğru (kendi köküne kadar) ilk NobetciListesi*.xlsx."""
        d = self.dizin
        while d != self.kok and self.kok in d.parents:
            adaylar = sorted(d.glob("NobetciListesi*.xlsx"))
            if adaylar:
                return adaylar[0]
            d = d.parent
        return None


def _kokte_bul(kok: Path, onek: str) -> list[Cozum]:
    if not kok.is_dir():
        return []
    cozumler = []
    for xml in kok.rglob("*_activities.xml"):
        dizin = xml.parent
        ad = dizin.name
        if xml.name != f"{ad}_activities.xml" or dizin.parent.name != "timetables":
            continue
        if not (dizin / f"{ad}_data_and_timetable.fet").exists():
            continue
        # İyileştirme (LNS) aramalarının ara çalışma dizinleri (…_calisma/) alt problem çözümleridir
        if any(p.endswith("_calisma") for p in dizin.relative_to(kok).parts):
            continue
        cozumler.append(Cozum(
            kimlik=onek + dizin.relative_to(kok).as_posix(),
            dizin=dizin,
            ad=ad,
            tarih=datetime.fromtimestamp(xml.stat().st_mtime),
            kok=kok,
        ))
    return sorted(cozumler, key=lambda c: c.tarih, reverse=True)


def cozumleri_bul(bekleyenler: bool = False) -> list[Cozum]:
    """Kabul edilmiş çözümler; bekleyenler=True ise bekleme kökündekiler de (sonda)."""
    sonuc = _kokte_bul(cikti_koku(), "")
    if bekleyenler:
        sonuc += _kokte_bul(calisma_koku(), BEKLEYEN_ONEKI)
    return sonuc


def bekleyen_cozumler() -> list[Cozum]:
    return _kokte_bul(calisma_koku(), BEKLEYEN_ONEKI)


def cozum_getir(kimlik: str) -> Cozum | None:
    """Yalnızca bulunan çözümler arasından seçer (URL'den gelen yolun dışarı taşmasını engeller)."""
    liste = bekleyen_cozumler() if kimlik.startswith(BEKLEYEN_ONEKI) else cozumleri_bul()
    return next((c for c in liste if c.kimlik == kimlik), None)


class KabulHatasi(Exception):
    pass


def kabul_et(c: Cozum) -> Path:
    """Bekleyen çözümün bütün çalışmasını (<bekleme kökü>/<calisma>/) proje içine taşır.
    Deneme çözümü önce kendi kuralları ve nöbet listesiyle ayrı bir çalışmaya çıkarılır."""
    import shutil

    if c.kabul_edildi:
        raise KabulHatasi("Bu çözüm zaten kabul edilmiş.")
    if c.deneme:
        c = deneme_cozumunu_cikar(c)
    kaynak = calisma_koku() / c.calisma
    hedef = cikti_koku() / c.calisma
    if not kaynak.is_dir():
        raise KabulHatasi(f"{c.calisma} bir çalışma dizini değil (bekleme kökünde tek dosya).")
    if hedef.exists():
        raise KabulHatasi(f"Proje dizininde aynı adlı çalışma zaten var: {hedef.name}")
    hedef.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(kaynak), str(hedef))
    return hedef


def deneme_cozumunu_cikar(c: Cozum) -> Cozum:
    """Kısa deneme çözümünü bekleme kökünde kendi çalışmasına taşır (kabul edilmiş v2 düzeni):
    cozum_<tarih>_deneme_<saat>[_p<n>]/ içinde kurallar.json, nöbet listesi, derslikler.json,
    <ad>_kullanilan.fet (FET'e verilen hazır dosya), deneme.log ve timetables/<ad>/ (+ logs/)."""
    import json
    import shutil

    parcalar = c.goreli.split("/")
    deneme = calisma_koku() / parcalar[0] / parcalar[1]
    bilgi_yolu = deneme / "deneme.json"
    pid = json.loads(bilgi_yolu.read_text(encoding="utf-8")).get("pid") if bilgi_yolu.exists() else None
    if pid:
        from .. import surec
        if surec.canli(pid):
            raise KabulHatasi("Deneme hâlâ çalışıyor; bitince kabul edin.")
    calistirma = c.dizin.parent.parent                    # .../cozum/p<n>  (ya da .../cozum)
    p = calistirma.name if calistirma.name != "cozum" else ""
    zaman = parcalar[1].split("_")
    tur = zaman[2] if len(zaman) > 2 and zaman[2] in ("ogle", "iyi") else "deneme"   # iyileştirme işi mi
    ad = f"cozum_{zaman[0]}_{tur}_{zaman[1] if len(zaman) > 1 else 'x'}" + (f"_{p}" if p else "")
    hedef = calisma_koku() / ad
    if hedef.exists() or (cikti_koku() / ad).exists():
        raise KabulHatasi(f"{ad} zaten var.")
    hedef.mkdir(parents=True)
    for dosya in ["kurallar.json", "derslikler.json", "deneme.log", *[x.name for x in deneme.glob("NobetciListesi*.xlsx")]]:
        if (deneme / dosya).exists():
            shutil.copy2(deneme / dosya, hedef / dosya)
    hazir = next(iter(sorted(deneme.glob("*_hazir.fet"))), None) or (deneme / "hazir.fet")
    if hazir.exists():
        shutil.copy2(hazir, hedef / f"{hazir.stem}_kullanilan.fet")
    for alt in ("timetables", "logs"):
        if (calistirma / alt).exists():
            shutil.move(str(calistirma / alt), str(hedef / alt))
    if bilgi_yolu.exists():
        bilgi = json.loads(bilgi_yolu.read_text(encoding="utf-8"))
        bilgi.setdefault("kabul", {})[p or "cozum"] = ad
        bilgi_yolu.write_text(json.dumps(bilgi, ensure_ascii=False), encoding="utf-8")
    dizin = hedef / "timetables" / c.ad
    return Cozum(kimlik=BEKLEYEN_ONEKI + dizin.relative_to(calisma_koku()).as_posix(), dizin=dizin, ad=c.ad,
                 tarih=c.tarih, kok=calisma_koku())


# --------------------------------------------------------------------------- yükleme

TURLER = {   # tür -> (tekil, çoğul)
    "ogretmen": ("Öğretmen", "Öğretmenler"),
    "sinif": ("Sınıf", "Sınıflar"),
    "derslik": ("Derslik", "Derslikler"),
}


@dataclass
class Yer:
    gun: str
    saat: str
    odalar: list[str]


@dataclass
class YukluCozum:
    cozum: Cozum
    veri: TimetableVeri
    yerlesimler: dict[int, Yer]
    nobet: dict[str, list[NobetGorevi]]                        # öğretmen -> görevler
    kapali: dict[str, dict[str, set[tuple[str, str]]]]         # tür -> ad -> {(gün, saat)}
    siniflar: list[str]                                        # sınıf (grup) adları, .fet sırasıyla
    derslikler: list[str]                                      # gerçek (sanal olmayan) derslikler
    yumusak_catismalar: str
    ogle: dict | None = None                                   # {"sonra": 6, "agirlik": ...} (çözümün kurallarından)

    @property
    def yerlesen(self) -> int:
        return sum(1 for e in self.veri.aktif_etkinlikler if e.id in self.yerlesimler)

    @property
    def toplam(self) -> int:
        return len(self.veri.aktif_etkinlikler)

    def adlar(self, tur: str) -> list[str]:
        if tur == "ogretmen":
            return sorted(self.veri.ogretmenler, key=_tr_sira)
        if tur == "sinif":
            return list(self.siniflar)
        return list(self.derslikler)


def _yerlesimleri_oku(xml: Path) -> dict[int, Yer]:
    sonuc = {}
    for a in ET.parse(xml).getroot().findall("Activity"):
        gun, saat = (a.findtext("Day") or "").strip(), (a.findtext("Hour") or "").strip()
        if not gun:
            continue
        gercek = [r.text.strip() for r in a.findall("Real_Room") if r.text and r.text.strip()]
        oda = (a.findtext("Room") or "").strip()
        sonuc[int(a.findtext("Id", "0"))] = Yer(gun, saat, gercek or ([oda] if oda else []))
    return sonuc


def _kapali_saatler(veri: TimetableVeri, tur: str, ad_etiketi: str) -> dict[str, set[tuple[str, str]]]:
    na: dict[str, set[tuple[str, str]]] = {}
    for k in veri.kisitlar(tur):
        if k.agirlik >= 100:
            for x in k.eleman.findall("Not_Available_Time"):
                na.setdefault(k.deger(ad_etiketi), set()).add(
                    (x.findtext("Day", "").strip(), x.findtext("Hour", "").strip()))
    return na


@lru_cache(maxsize=8)
def _yukle(kimlik: str, _surum: float) -> YukluCozum:
    c = cozum_getir(kimlik)
    veri = oku(c.fet)
    nobet: dict[str, list[NobetGorevi]] = {}
    nd = c.nobet_dosyasi()
    if nd:
        try:
            for n in nobet_oku(nd):
                nobet.setdefault(n.ogretmen, []).append(n)
        except (ValueError, OSError):
            pass

    siniflar = []
    for yil, gruplar in veri.yillar.items():
        siniflar.extend(gruplar or [yil])

    yerlesimler = _yerlesimleri_oku(c.xml)
    sanal = {r.findtext("Name", "").strip() for r in veri.kok.findall("Rooms_List/Room")
             if (r.findtext("Virtual") or "").strip() == "true"}
    tanimli = [r.findtext("Name", "").strip() for r in veri.kok.findall("Rooms_List/Room")]
    kullanilan = {o for y in yerlesimler.values() for o in y.odalar}
    derslikler = sorted(({o for o in tanimli if o not in sanal} | kullanilan) - sanal, key=_tr_sira)

    sinif_kapali: dict[str, set] = {}
    for ad, slotlar in _kapali_saatler(veri, "ConstraintStudentsSetNotAvailableTimes", "Students").items():
        for s in veri.ogrenci_siniflari(ad):
            sinif_kapali.setdefault(s, set()).update(slotlar)

    from .ogle import cozum_ogle_ayari

    yc = c.yumusak_catismalar
    return YukluCozum(
        ogle=cozum_ogle_ayari(c.dizin, c.kok),
        cozum=c,
        veri=veri,
        yerlesimler=yerlesimler,
        nobet=nobet,
        kapali={
            "ogretmen": pencere_kapalilari(veri),   # nöbet günü açılan kapalı saatler de kapalı görünür
            "sinif": sinif_kapali,
            "derslik": _kapali_saatler(veri, "ConstraintRoomNotAvailableTimes", "Room"),
        },
        siniflar=siniflar,
        derslikler=derslikler,
        yumusak_catismalar=yc.read_text(encoding="utf-8-sig", errors="replace") if yc.exists() else "",
    )


def yukle(c: Cozum) -> YukluCozum:
    """Ayrıştırılmış çözümü önbellekten verir; dosya değişirse yeniden okunur."""
    return _yukle(c.kimlik, max(c.xml.stat().st_mtime, c.fet.stat().st_mtime))


# --------------------------------------------------------------------------- haftalık program

def ders_rengi(ders: str) -> str:
    """Ders adından kararlı, açık tonlu bir arka plan rengi."""
    h = int(hashlib.md5(ders.encode("utf-8")).hexdigest()[:6], 16) / 0xFFFFFF
    r, g, b = colorsys.hls_to_rgb(h, 0.88, 0.55)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


@dataclass
class Hucre:
    durum: str = "bos"            # "ders" | "bos" | "kapali" | "cakisma"
    ders: str = ""
    kisa: str = ""                # Okul Yönetim'den alınan kısa ad (yoksa boş; şablon tam adı gösterir)
    ogretmenler: list[str] = field(default_factory=list)
    siniflar: list[str] = field(default_factory=list)
    odalar: list[str] = field(default_factory=list)
    diger_ogretmenler: list[str] = field(default_factory=list)   # öğretmen görünümünde: ortak öğretmenler
    etkinlik_id: int = 0
    sure: int = 1
    devam: bool = False           # çok saatlik bloğun ilk saatinden sonraki saat
    nobet: bool = False           # öğretmenin nöbet günü
    ogle_pencere: bool = False    # öğretmen programında öğle arasına bitişik pencere
    renk: str = ""
    ekler: list["Hucre"] = field(default_factory=list)  # aynı saate düşen diğer etkinlikler


@dataclass
class Program:
    tur: str                                   # "ogretmen" | "sinif" | "derslik"
    ad: str
    gunler: list[str]
    satirlar: list[tuple[str, list[Hucre]]]   # (saat adı, gün başına hücre)
    haftalik_saat: int
    gun_sayisi: int
    bosluk: int                                # gün içi pencere (iki ders arası boş saat) toplamı; öğretmende nöbet günü sayılmaz
    gunluk: list[int]                          # gün başına ders saati
    slot_sayisi: int
    nobet: list[NobetGorevi]
    dersler: list[tuple[str, int, str]]        # (ders, saat, renk)
    ogle_sonra: int | None = None              # öğle arası bu ders saatinden sonra (tablo ayırıcısı)
    ogle_pencere: int = 0                      # öğle arasına bitişik pencere sayısı (öğretmen)

    @property
    def ogretmen(self) -> str:                 # geriye uyumluluk
        return self.ad

    @property
    def tur_adi(self) -> str:
        return TURLER[self.tur][0]

    @property
    def doluluk(self) -> int:
        return round(100 * sum(self.gunluk) / self.slot_sayisi) if self.slot_sayisi else 0

    @property
    def gun_ozeti(self) -> list[tuple[str, int, bool]]:
        """(gün, o günkü ders saati, nöbet günü mü) — tablo başlığı için."""
        nobet_gunleri = {n.gun for n in self.nobet}
        return [(g, n, g in nobet_gunleri) for g, n in zip(self.gunler, self.gunluk)]

    @property
    def nobet_metni(self) -> str:
        return ", ".join(f"{n.gun}" + (f" ({n.yer})" if n.yer else "") for n in self.nobet)


def _ilgili_mi(y: YukluCozum, tur: str, ad: str, e, yer: Yer) -> bool:
    if tur == "ogretmen":
        return ad in e.ogretmenler
    if tur == "sinif":
        return any(ad in y.veri.ogrenci_siniflari(o) for o in e.ogrenciler)
    return ad in yer.odalar


def program_kur(y: YukluCozum, tur: str, ad: str) -> Program:
    v = y.veri
    H = {h: i for i, h in enumerate(v.saatler)}
    tablo = {(g, h): Hucre() for g in v.gunler for h in range(len(v.saatler))}
    nobet = y.nobet.get(ad, []) if tur == "ogretmen" else []
    nobet_gunleri = {n.gun for n in nobet}
    kapali = y.kapali[tur].get(ad, set())

    for (g, h), hucre in tablo.items():
        if (g, v.saatler[h]) in kapali:
            hucre.durum = "kapali"
        hucre.nobet = g in nobet_gunleri

    ders_saatleri: dict[str, int] = {}
    for e in v.aktif_etkinlikler:
        yer = y.yerlesimler.get(e.id)
        if not yer or yer.saat not in H or not _ilgili_mi(y, tur, ad, e, yer):
            continue
        ders_saatleri[e.ders] = ders_saatleri.get(e.ders, 0) + e.sure
        for k in range(e.sure):
            anahtar = (yer.gun, H[yer.saat] + k)
            if anahtar not in tablo:
                continue
            yeni = Hucre(
                durum="ders", ders=e.ders, ogretmenler=e.ogretmenler, siniflar=e.ogrenciler,
                odalar=yer.odalar,
                diger_ogretmenler=[t for t in e.ogretmenler if t != ad]
                if tur == "ogretmen" and e.ders not in ORTAK_OGRETMEN_GIZLI_DERSLER else [],
                etkinlik_id=e.id, sure=e.sure, devam=k > 0,
                nobet=tablo[anahtar].nobet, renk=ders_rengi(e.ders),
            )
            eski = tablo[anahtar]
            if eski.durum in ("ders", "cakisma"):
                eski.durum = "cakisma"
                eski.ekler.append(yeni)
            else:
                tablo[anahtar] = yeni

    from .ogle import gun_ogle_pencereleri

    gunluk, bosluk, ogle_pencere = [], 0, 0
    ogle_sonra = y.ogle["sonra"] if y.ogle else None
    for g in v.gunler:
        dolu = [h for h in range(len(v.saatler)) if tablo[(g, h)].durum in ("ders", "cakisma")]
        gunluk.append(len(dolu))
        if dolu and g not in nobet_gunleri:   # pencere: iki ders arası boş saat; kapalı saat sayılmaz, nöbet günü sayılmaz
            bosluk += sum(1 for h in range(dolu[0], dolu[-1] + 1) if tablo[(g, h)].durum not in ("ders", "cakisma", "kapali"))
        if tur == "ogretmen" and ogle_sonra:
            kapali_g = {h for h in range(len(v.saatler)) if tablo[(g, h)].durum == "kapali"}
            for h in gun_ogle_pencereleri(set(dolu), kapali_g, ogle_sonra):
                tablo[(g, h)].ogle_pencere = True
                ogle_pencere += 1

    return Program(
        tur=tur,
        ad=ad,
        gunler=v.gunler,
        satirlar=[(saat, [tablo[(g, h)] for g in v.gunler]) for h, saat in enumerate(v.saatler)],
        haftalik_saat=sum(gunluk),
        gun_sayisi=sum(1 for n in gunluk if n),
        bosluk=bosluk,
        gunluk=gunluk,
        slot_sayisi=v.slot_sayisi,
        ogle_sonra=ogle_sonra,
        ogle_pencere=ogle_pencere,
        nobet=nobet,
        dersler=sorted(((d, s, ders_rengi(d))
                        for d, s in ders_saatleri.items()), key=lambda x: (-x[1], x[0])),
    )


def tum_programlar(y: YukluCozum, tur: str) -> list[Program]:
    return [program_kur(y, tur, ad) for ad in y.adlar(tur)]


def ogretmen_programi(y: YukluCozum, ogretmen: str) -> Program:
    return program_kur(y, "ogretmen", ogretmen)


def tum_ogretmenler(y: YukluCozum) -> list[Program]:
    return tum_programlar(y, "ogretmen")


_ALFABE = "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"


def _tr_sira(s: str) -> list[int]:
    """Türkçe alfabe sırası (A B C Ç D E F G Ğ H I İ J ... Ö ... Ş ... Ü ...)."""
    s = s.replace("i", "İ").replace("ı", "I").upper()
    return [_ALFABE.index(ch) if ch in _ALFABE else 100 + ord(ch) for ch in s]
