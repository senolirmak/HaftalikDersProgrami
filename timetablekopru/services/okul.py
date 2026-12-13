"""
Okul Yönetim (nobet_proje) ile bağlantı: personel bilgileri ve TTKB ders okutma yetkileri.

Veri Okul Yönetim'in kendi ortamında çalışan salt-okur bir betikle çekilir (timetableprogram.okul_yonetim).
TTKB çizelgesi (okul.OgretmenlikAlanCizelgesi) metin listesidir ("▪ Felsefe ▪ Mantık ..."); maddeler bu
çalışmanın ders adlarıyla yazım farkları gözetilerek eşleştirilir.
"""

from __future__ import annotations

import re

from django.db import transaction

from ..models import Calisma, CalismaDers, CalismaOgretmen, OgretmenDersYetkisi, Sube, TTKEslesme

PERSONEL_BETIK = r'''
import json
from okul.models import Personel, SinifSube, DersHavuzu, OgretmenlikAlanCizelgesi
from okul.utils import get_aktif_egitim_yili, get_aktif_donem
from okul.services.ogretmenlik_alani import brans_adaylari, okuttugu_dersler
y = get_aktif_egitim_yili()
d = get_aktif_donem()
kisiler = []
for p in Personel.objects.select_related("brans", "ogretmenlik_alani").all():
    alan = p.ogretmenlik_alani
    ttk = okuttugu_dersler(p)
    kaynak = f"TTKB çizelgesi sıra {alan.sira_no}" + (f", s. {alan.kaynak_sayfa}" if alan.kaynak_sayfa else "") if alan else ""
    if not ttk and p.brans_id:
        adaylar = list(brans_adaylari(p))
        ttk = "\n".join(a.dersler for a in adaylar)
        kaynak = "TTKB çizelgesi (branşın tüm satırları; mezuniyet eşleşmesi belirsiz)" if adaylar else ""
    elif ttk and not kaynak:
        kaynak = "TTKB çizelgesi (branş + mezuniyet eşleşmesi)"
    kisiler.append({"ad": p.adi_soyadi, "gorev": p.gorev_tipi or "", "durum": p.durum, "nobeti_var": p.nobeti_var,
                    "brans": p.brans.ad if p.brans_id else "", "cinsiyet": "E" if p.cinsiyet else "K",
                    "ttk": ttk, "ttk_kaynak": kaynak})
print("TIMETABLEKOPRU_JSON=" + json.dumps({
    "egitim_yili": str(y) if y else "", "donem": d.get_donem_display() if d else "",
    "personel": kisiler,
    "subeler": [{"sinif": s.sinif, "sube": s.sube} for s in SinifSube.objects.all()],
    "dersler": list(DersHavuzu.objects.values_list("ders_adi", flat=True)),
}, ensure_ascii=False))
'''

GOREV_HARITASI = {"Müdür": "mudur", "Okul Müdürü": "mudur", "Müdür Yardımcısı": "mudur_yrd",
                  "Ücretli Öğretmen": "ucretli", "Görevlendirme": "gorevlendirme"}
AKTIF_DURUMLAR = {"Görevde", "Dış Görevde"}
OGRETMEN_GOREVLERI = {"Öğretmen", "Ücretli Öğretmen", "Görevlendirme", "Rehberlik", "Müdür Yardımcısı",
                      "Müdür", "Okul Müdürü", ""}

# Her branşın okutabildiği sayılan dersler (TTKB'de branş adıyla geçmezler)
TUM_BRANSLAR = {"REHBERLIK VE YONLENDIRME", "HEDEF TEMELLI DESTEK EGITIMI", "PROJE TASARIMI VE UYGULAMALARI"}
ES_ANLAMLI = {   # TTKB maddesi -> okul dersi
    "INGILIZCE": ["YABANCI DIL"], "ALMANCA": ["YABANCI DIL", "IKINCI YABANCI DIL"],
    "FRANSIZCA": ["YABANCI DIL", "IKINCI YABANCI DIL"], "ARAPCA": ["YABANCI DIL", "IKINCI YABANCI DIL"],
    "RUSCA": ["IKINCI YABANCI DIL"], "ISPANYOLCA": ["IKINCI YABANCI DIL"],
    "BEDEN EGITIMI": ["BEDEN EGITIMI VE SPOR"], "SPOR EGITIMI": ["SPOR EGITIMI"],
}


def norm(ad: str) -> str:
    """Karşılaştırma anahtarı: Türkçe büyük harf, şapkasız, noktalamasız, 'SEÇMELİ ' öneki yok."""
    tr = str.maketrans("çğıöşüÇĞİÖŞÜâÂîÎûÛ", "cgiosuCGIOSUaAiIuU")
    s = ad.translate(tr).upper()
    s = re.sub(r"[^A-Z0-9/ ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.removeprefix("SECMELI ").strip()


def ttk_maddeleri(metin: str) -> list[str]:
    """'▪ A\n▪ B devam\nsatırı' -> ['A', 'B devam satırı']"""
    maddeler: list[str] = []
    for satir in (metin or "").splitlines():
        satir = satir.strip()
        if not satir:
            continue
        if satir.startswith("▪"):
            maddeler.append(satir.lstrip("▪").strip())
        elif maddeler:
            maddeler[-1] += " " + satir
        else:
            maddeler.append(satir)
    return [m.rstrip(" .") for m in maddeler if m]


def ttk_ders_eslestir(maddeler: list[str], brans: str, dersler: list[str]) -> dict[str, tuple[str, str]]:
    """TTKB maddelerini ders adlarına eşler: ders -> (tür 'asil'|'ek', not)."""
    sonuc: dict[str, tuple[str, str]] = {}
    nb = norm(brans)
    anahtarlar = {d: norm(d) for d in dersler}
    for i, m in enumerate(maddeler):
        nm = norm(m)
        if not nm or len(nm) > 80:
            continue
        asil = i == 0 or nm == nb
        hedefler = {nm, *ES_ANLAMLI.get(nm, [])}
        for d, nd in anahtarlar.items():
            parcalar = set(nd.split("/"))
            if nd in hedefler or parcalar & hedefler:
                if sonuc.get(d, ("ek",))[0] != "asil":
                    sonuc[d] = ("asil" if asil else "ek", m)
            elif d not in sonuc and len(nm) >= 6 and re.search(rf"(^| ){re.escape(nm)}( |$)", nd):
                sonuc[d] = ("ek", f"{m} (benzer ad)")
    for d, nd in anahtarlar.items():
        if nd in TUM_BRANSLAR and d not in sonuc:
            sonuc[d] = ("ek", "tüm branşlar")
    return sonuc


def personel_cek() -> dict:
    from timetableprogram.okul_yonetim import betik_calistir
    return betik_calistir(PERSONEL_BETIK, "TIMETABLEKOPRU_JSON=")


def _anahtar(ad: str) -> str:
    from timetableprogram.okul_yonetim import _ders_anahtari
    return _ders_anahtari(ad)


@transaction.atomic
def personeli_uygula(calisma: Calisma, veri: dict, yeni_ekle: bool = False) -> list[str]:
    """Okul Yönetim personel bilgilerini çalışmanın öğretmenlerine yazar; TTK eşleştirmesini yeniler.
    yeni_ekle=True: çalışmada olmayan, görevdeki öğretmenleri de ekler (boş başlarken)."""
    rapor: list[str] = []
    kisiler = {_anahtar(p["ad"]): p for p in veri.get("personel", [])}
    guncel = 0
    mevcut = {_anahtar(o.ad): o for o in calisma.ogretmenler.all()}
    for k, o in mevcut.items():
        p = kisiler.get(k)
        if not p:
            o.okul_yonetimde = False
            o.save(update_fields=["okul_yonetimde"])
            continue
        _yaz(o, p)
        guncel += 1
    rapor.append(f"{guncel} öğretmen Okul Yönetim'den güncellendi")
    eksik = [o.ad for k, o in mevcut.items() if k not in kisiler]
    if eksik:
        rapor.append(f"Okul Yönetim'de bulunamayan: {', '.join(eksik)}")
    if yeni_ekle:
        n = 0
        for k, p in kisiler.items():
            if k in mevcut or p.get("durum") not in AKTIF_DURUMLAR or p.get("gorev") not in OGRETMEN_GOREVLERI:
                continue
            o = CalismaOgretmen(calisma=calisma, ad=p["ad"])
            _yaz(o, p)
            n += 1
        rapor.append(f"{n} öğretmen eklendi")
    TTKB_KARAR = "TTKB Öğretmenlik Alanları, Atama ve Ders Okutma Esasları"
    dersler = [d.ad for d in calisma.dersler.all()]
    for p in veri.get("personel", []):
        if not p.get("brans") or not p.get("ttk"):
            continue
        for ders, (tur, notu) in ttk_ders_eslestir(ttk_maddeleri(p["ttk"]), p["brans"], dersler).items():
            TTKEslesme.objects.update_or_create(brans=p["brans"], ders=ders,
                                                defaults={"tur": tur, "karar_no": TTKB_KARAR,
                                                          "kaynak": (p.get("ttk_kaynak") or "")[:150] + f" · {notu}"[:50]})
    rapor.append(yetkileri_yenile(calisma))
    return rapor


def _yaz(o: CalismaOgretmen, p: dict) -> None:
    o.gorev = GOREV_HARITASI.get(p.get("gorev") or "", "kadrolu")
    o.brans = (p.get("brans") or o.brans)[:100]
    o.cinsiyet = p.get("cinsiyet", "")
    o.personel_durum = p.get("durum", "")[:40]
    o.okul_yonetimde = True
    if o.gorev not in CalismaOgretmen.NOBET_TUTMAZ_GOREVLER:
        o.nobet_muaf = not p.get("nobeti_var", True)
    o.save()


def yetkileri_yenile(calisma: Calisma, ogretmen: CalismaOgretmen | None = None) -> str:
    """Öğretmenlerin okutabildiği dersleri TTK eşleştirmesinden ve mevcut atamalardan yeniden kurar.
    Elle eklenenler ve işaret (seçili/değil) kararları korunur."""
    dersler = {d.ad: d for d in calisma.dersler.all()}
    tablo: dict[str, dict[str, TTKEslesme]] = {}
    for e in TTKEslesme.objects.all():
        tablo.setdefault(_anahtar(e.brans), {})[e.ders] = e
    ogretmenler = [ogretmen] if ogretmen else list(calisma.ogretmenler.all())
    n_ttk = n_atama = 0
    for o in ogretmenler:
        eski = {y.ders_id: y for y in o.yetkiler.all()}
        istenen: dict[int, tuple[str, str, str]] = {}
        for ders, e in tablo.get(_anahtar(o.brans), {}).items():
            if ders in dersler:
                istenen[dersler[ders].id] = (e.tur, "ttk", f"{e.karar_no} · {e.kaynak}"[:200])
        for a in o.atamalar.all():
            if a.ders_id not in istenen:
                istenen[a.ders_id] = ("ek", "atama", "TTK eşleşmesi yok; mevcut atamadan")
        for ders_id, (tur, kaynak, karar) in istenen.items():
            y = eski.pop(ders_id, None)
            if y is None:
                OgretmenDersYetkisi.objects.create(ogretmen=o, ders_id=ders_id, tur=tur, kaynak=kaynak, karar=karar)
            elif y.kaynak != "elle":
                y.tur, y.kaynak, y.karar = tur, kaynak, karar
                y.save()
            n_ttk += kaynak == "ttk"
            n_atama += kaynak == "atama"
        for y in eski.values():
            if y.kaynak != "elle":
                y.delete()
    return f"Okutabildiği dersler: {n_ttk} TTK, {n_atama} yalnız mevcut atamadan"


def bos_calisma_kur(calisma: Calisma, veri: dict) -> list[str]:
    """'Boş başla': öğretmen, şube ve dersler Okul Yönetim'den; atamalar boş."""
    from .timetable_ice import ders_turu
    for s in veri.get("subeler", []):
        ad = f"{s['sinif']}/{s['sube']}"
        Sube.objects.get_or_create(calisma=calisma, ad=ad, defaults={"duzey": int(s["sinif"]),
                                                                     "yil_adi": f"{s['sinif']}. Sınıf"})
    for d in veri.get("dersler", []):
        CalismaDers.objects.get_or_create(calisma=calisma, ad=d, defaults={"tur": ders_turu(d)})
    rapor = [f"{calisma.subeler.count()} şube, {calisma.dersler.count()} ders Okul Yönetim'den alındı"]
    return rapor + personeli_uygula(calisma, veri, yeni_ekle=True)
