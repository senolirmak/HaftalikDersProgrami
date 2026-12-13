"""Okul kaydı: Okul Yönetim'deki OkulBilgi'den (salt okuma) yerel Okul tablosunu kurar ve eşitler."""

from __future__ import annotations

from ..models import Okul

BETIK = r'''
import json
from okul.models import OkulBilgi
print("OKULLAR_JSON=" + json.dumps([{
    "okul_kodu": o.okul_kodu, "ad": o.okul_adi, "mudur": o.okul_muduru,
    "egitim_yili": str(o.okul_egtyil) if o.okul_egtyil_id else "",
    "donem": o.okul_donem.get_donem_display() if o.okul_donem_id else "",
} for o in OkulBilgi.objects.select_related("okul_egtyil", "okul_donem")], ensure_ascii=False))
'''


def okul_aktar() -> list[tuple[Okul, bool]]:
    """OkulBilgi kayıtlarını Okul'a aktarır (okul adına göre günceller); okul kodu, müdür, aktif eğitim yılı ve
    dönem gelir. Okul Yönetim'e ulaşılamazsa AktarimHatasi yükselir."""
    from timetableprogram.okul_yonetim import betik_calistir
    sonuc = []
    for r in betik_calistir(BETIK, onek="OKULLAR_JSON="):
        if not r["ad"].strip():
            continue
        varsayilan = {"okul_kodu": r["okul_kodu"], "mudur": r["mudur"]}
        if r["egitim_yili"]:   # Okul Yönetim'de tanımlı değilse eldeki değer silinmez
            varsayilan["egitim_yili"] = r["egitim_yili"][:9]
        if r["donem"]:
            varsayilan["donem"] = r["donem"]
        sonuc.append(Okul.objects.update_or_create(ad=r["ad"].strip(), defaults=varsayilan))
    return sonuc
