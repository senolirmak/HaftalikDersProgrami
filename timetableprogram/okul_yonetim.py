"""
Okul Yönetim Sisteminden (nobet_proje) öğretmen görevlerini alır.

Veri, Okul Yönetim'in kendi ortamında (kendi venv'i ve ayarlarıyla) çalışan, yalnızca OKUYAN
kısa bir betikle JSON olarak çekilir; böylece bu projeye veritabanı bilgisi girmez.
Alınanlar (aktif eğitim-öğretim yılı): okul adı, aktif dönem, sosyal kulüp danışmanları,
sınıf rehber öğretmenleri, ders saatleri (başlangıç-bitiş), öğretmen branşları.
Ders kısa adları Okul Yönetim'de yoktur; bu projede (DersKisaAdi, yönetim paneli) tutulur.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from datetime import time
from pathlib import Path

from django.conf import settings
from django.db import transaction

from .models import DersKisaAdi, DersSaati, OgretmenBransi, OkulVeriAktarimi, SinifRehberOgretmeni, SosyalKulupDanismani

DISA_AKTARIM = r'''
import json
from okul.utils import get_aktif_egitim_yili, get_aktif_donem
from okul.models import DersSaatleri, OkulBilgi, Personel, SinifRehberOgretmeni
from sosyalkulup.models import KulupDanisman
y = get_aktif_egitim_yili()
d = get_aktif_donem()
o = OkulBilgi.objects.first()
print("TIMETABLEOKUL_JSON=" + json.dumps({
    "egitim_yili": str(y) if y else None,
    "okul_adi": (o.okul_adi if o else "") or "",
    "donem": d.get_donem_display() if d else "",
    "kulupler": [{"ogretmen": k.ogretmen.adi_soyadi, "kulup": k.kulup.ad}
                 for k in KulupDanisman.objects.filter(egitim_yili=y).select_related("kulup", "ogretmen")],
    "rehberler": [{"ogretmen": r.personel.adi_soyadi, "sinif": r.sinif_sube.sinif_sube}
                  for r in SinifRehberOgretmeni.objects.filter(egitim_yili=y).select_related("personel", "sinif_sube")],
    "branslar": [{"ogretmen": p.adi_soyadi, "brans": p.brans.ad}
                 for p in Personel.objects.filter(brans__isnull=False).select_related("brans")],
    "ders_saatleri": [{"no": s.derssaati_no, "baslangic": s.derssaati_baslangic.strftime("%H:%M"),
                       "bitis": s.derssaati_bitis.strftime("%H:%M")} for s in DersSaatleri.objects.all()],
}, ensure_ascii=False))
'''


# Branşa özel derslikler: derslik adı bu önekle başlıyorsa yalnızca o branşın öğretmeninin programında gösterilir.
# Diğer öğretmenlerde (ör. BEDEN/GÖRSEL/MÜZİK'teki beden öğretmeni) gizlenir; önek eşleşmeyen derslikler herkese görünür.
BRANS_DERSLIKLERI = {"GS-": "Görsel Sanatlar", "MZ-": "Müzik"}


class AktarimHatasi(Exception):
    pass


def okul_yonetim_dizini() -> Path:
    return Path(getattr(settings, "OKUL_YONETIM_DIZINI", Path(settings.BASE_DIR).parent / "nobet_proje"))


def betik_calistir(betik: str, onek: str = "TIMETABLEOKUL_JSON=") -> dict | list:
    """Okul Yönetim'in kendi ortamında salt okuyan bir betik çalıştırır; `onek` ile başlayan satırdaki JSON'u döndürür."""
    kok = okul_yonetim_dizini()
    python = Path(getattr(settings, "OKUL_YONETIM_PYTHON", kok / "venv" / "bin" / "python"))
    if not (kok / "manage.py").exists() or not python.exists():
        raise AktarimHatasi(f"Okul Yönetim projesi bulunamadı: {kok} (python: {python})")
    # Bu projenin ayar modülü (config.settings) Okul Yönetim'e sızmasın: o kendi varsayılanını kullansın
    ortam = {k: v for k, v in os.environ.items() if k not in ("DJANGO_SETTINGS_MODULE", "PYTHONPATH")}
    try:
        p = subprocess.run([str(python), "manage.py", "shell", "-c", betik], cwd=kok,
                           capture_output=True, text=True, timeout=120, env=ortam)
    except subprocess.TimeoutExpired:
        raise AktarimHatasi("Okul Yönetim 120 sn içinde yanıt vermedi.") from None
    satir = next((s for s in p.stdout.splitlines() if s.startswith(onek)), None)
    if p.returncode != 0 or satir is None:
        son = (p.stderr or p.stdout).strip().splitlines()[-3:]
        raise AktarimHatasi("Okul Yönetim'den veri alınamadı (veritabanı çalışıyor mu?): " + " | ".join(son))
    return json.loads(satir.split("=", 1)[1])


def disa_aktar() -> dict:
    veri = betik_calistir(DISA_AKTARIM)
    if not veri.get("egitim_yili"):
        raise AktarimHatasi("Okul Yönetim'de aktif eğitim-öğretim yılı tanımlı değil.")
    return veri


@transaction.atomic
def ice_aktar(veri: dict) -> OkulVeriAktarimi:
    """Verilen yılın kayıtlarını Okul Yönetim'deki hâliyle değiştirir."""
    yil = veri["egitim_yili"]
    SosyalKulupDanismani.objects.filter(egitim_yili=yil).delete()
    SinifRehberOgretmeni.objects.filter(egitim_yili=yil).delete()
    kulupler = {(k["ogretmen"].strip(), k["kulup"].strip()) for k in veri.get("kulupler", [])}
    SosyalKulupDanismani.objects.bulk_create(
        SosyalKulupDanismani(egitim_yili=yil, ogretmen=o, kulup=k) for o, k in sorted(kulupler))
    rehberler = {r["sinif"].strip(): r["ogretmen"].strip() for r in veri.get("rehberler", [])}
    SinifRehberOgretmeni.objects.bulk_create(
        SinifRehberOgretmeni(egitim_yili=yil, sinif=s, ogretmen=o) for s, o in sorted(rehberler.items()))
    branslar = {b["ogretmen"].strip(): b["brans"].strip()[:50]
                for b in veri.get("branslar", []) if b.get("ogretmen") and b.get("brans")}
    if "branslar" in veri:
        OgretmenBransi.objects.all().delete()
        OgretmenBransi.objects.bulk_create(OgretmenBransi(ogretmen=o, brans=b) for o, b in sorted(branslar.items()))
    saatler = {int(s["no"]): (time.fromisoformat(s["baslangic"]), time.fromisoformat(s["bitis"]))
               for s in veri.get("ders_saatleri", [])}
    if "ders_saatleri" in veri:
        DersSaati.objects.all().delete()
        DersSaati.objects.bulk_create(DersSaati(no=n, baslangic=b, bitis=e) for n, (b, e) in sorted(saatler.items()))
    return OkulVeriAktarimi.objects.create(egitim_yili=yil, kulup_sayisi=len(kulupler),
                                           rehber_sayisi=len(rehberler),
                                           ders_saati_sayisi=len(saatler), brans_sayisi=len(branslar),
                                           okul_adi=(veri.get("okul_adi") or "").strip(),
                                           donem=(veri.get("donem") or "").strip())


def guncelle() -> OkulVeriAktarimi:
    return ice_aktar(disa_aktar())


def _ders_anahtari(ad: str) -> str:
    """Yazım farklarını (Â/Î/Û, fazla boşluk) eşleşmede yok sayar."""
    return " ".join(ad.translate(str.maketrans("ÂâÎîÛû", "AaİiUu")).split()).upper()


class OgretmenGorevleri:
    """Son aktarılan eğitim yılının görevleri: öğretmen -> rehber sınıflar / kulüpler; sınıf -> rehber.
    Ayrıca ders adı -> kısa ad (bu projedeki DersKisaAdi) ve ders no -> saat aralığı."""

    def __init__(self):
        self.aktarim = OkulVeriAktarimi.son()
        self.egitim_yili = self.aktarim.egitim_yili if self.aktarim else None
        self.rehber_siniflari: dict[str, list[str]] = defaultdict(list)
        self.sinif_rehberi: dict[str, str] = {}
        self.kulupler: dict[str, list[str]] = defaultdict(list)
        if self.egitim_yili:
            for r in SinifRehberOgretmeni.objects.filter(egitim_yili=self.egitim_yili):
                self.rehber_siniflari[r.ogretmen].append(r.sinif)
                self.sinif_rehberi[r.sinif] = r.ogretmen
            for k in SosyalKulupDanismani.objects.filter(egitim_yili=self.egitim_yili):
                self.kulupler[k.ogretmen].append(k.kulup)
        self._kisa_adlar = {_ders_anahtari(d.ders_adi): d.kisa_ad for d in DersKisaAdi.objects.all()}
        self.branslar = {_ders_anahtari(b.ogretmen): b.brans for b in OgretmenBransi.objects.all()}
        self._saat_araliklari = {s.no: (f"{s.baslangic:%H.%M}", f"{s.bitis:%H.%M}") for s in DersSaati.objects.all()}

    def ogretmen_derslikleri(self, ogretmen: str, odalar: list[str]) -> list[str]:
        """Başka branşa ait derslikleri (BRANS_DERSLIKLERI) çıkarır; branşı bilinmiyorsa hepsini bırakır."""
        brans = self.branslar.get(_ders_anahtari(ogretmen))
        if not brans:
            return odalar
        return [o for o in odalar
                if next((b for onek, b in BRANS_DERSLIKLERI.items() if o.upper().startswith(onek)), brans) == brans]

    def saat_bilgisi(self, saat: str) -> tuple[str, str, str]:
        """FET saat adı ("1. Ders") -> ("1", "08.00", "08.40"); numara yoksa ya da saat tanımsızsa boş değerler."""
        m = re.match(r"\s*(\d+)", saat or "")
        if not m:
            return "", "", ""
        return (m.group(1), *self._saat_araliklari.get(int(m.group(1)), ("", "")))

    def kisa_ad(self, ders: str) -> str:
        """Dersin kısa adı; tanımlı değilse tam adı."""
        return self._kisa_adlar.get(_ders_anahtari(ders), ders) if ders else ders

    def isle(self, programlar):
        """Program nesnelerine `rehberlik`, `kulupler` (öğretmen) ya da `rehber_ogretmen` (sınıf) ekler;
        hücrelere kısa ders adını (`kisa`), programa lejant satırlarını (`lejant`: ders, kısa ad, saat, renk) ve
        saatli tablo satırlarını (`saat_satirlari`: saat adı, (no, başlangıç, bitiş), hücreler) yazar."""
        for p in programlar:
            for _, hucreler in p.satirlar:
                for h in hucreler:
                    for x in (h, *h.ekler):
                        x.kisa = self.kisa_ad(x.ders)
                        if p.tur == "ogretmen" and x.odalar:
                            x.odalar = self.ogretmen_derslikleri(p.ad, x.odalar)
            p.lejant = [(d, self.kisa_ad(d), s, r) for d, s, r in p.dersler]
            p.saat_satirlari = [(saat, self.saat_bilgisi(saat), hucreler) for saat, hucreler in p.satirlar]
            if p.tur == "ogretmen":
                p.rehberlik = self.rehber_siniflari.get(p.ad, [])
                p.kulupler = self.kulupler.get(p.ad, [])
            elif p.tur == "sinif":
                p.rehber_ogretmen = self.sinif_rehberi.get(p.ad, "")
        return programlar
