"""Çalışma yaşam döngüsünün son adımı: onaylanan çözümü 'uygula' (okulda geçerli program yap) ve geri al.

Akış: hazırlık (Ayarlar) → üretim/iyileştirme → onaylanmış çözüm (run.kabul_cozum) → Uygulama.
Uygulanan çalışma kilitlenir (bkz. middleware.UygulamaKilidi)."""

from __future__ import annotations

from django.db import transaction

from ..models import Calisma, UretimCalistirmasi, UygulananCalisma
from . import durum as D


class UygulamaHatasi(Exception):
    pass


@transaction.atomic
def uygula(calisma: Calisma, calistirma: UretimCalistirmasi, not_metni: str = "") -> UygulananCalisma:
    from timetableprogram.timetable.sonuclar import cozum_getir
    if calistirma.calisma_id != calisma.pk:
        raise UygulamaHatasi("Bu üretim bu çalışmaya ait değil.")
    if calistirma.rol != "asil":
        raise UygulamaHatasi("Yalnız asıl üretim uygulanabilir. Çatalın çözümü önce onaylanıp asıl üretimin yerine geçmelidir.")
    if not calistirma.kabul_cozum or not cozum_getir(calistirma.kabul_cozum):
        raise UygulamaHatasi("Yalnızca onaylanmış (kabul edilmiş) çözüm uygulanabilir. Önce üretim ekranından onaylayın.")
    # Aynı eğitim yılı + dönemdeki önceki aktif uygulamalar pasife düşer
    onceki = UygulananCalisma.objects.filter(aktif=True, calisma__egitim_yili=calisma.egitim_yili,
                                             calisma__donem=calisma.donem).exclude(calisma=calisma)
    Calisma.objects.filter(uygulama__in=onceki).update(durum="arsiv")
    onceki.update(aktif=False)
    u, _ = UygulananCalisma.objects.update_or_create(calisma=calisma, defaults={
        "calistirma": calistirma, "cozum_kimlik": calistirma.kabul_cozum, "aktif": True,
        "ozet": {k: v for k, v in D.calisma_bilgileri([calisma])[calisma.pk].items()},
        "not_metni": not_metni[:200]})
    calisma.durum = "yayinda"
    calisma.not_metni = f"run_{calistirma.no} uygulandı"
    calisma.save()
    return u


@transaction.atomic
def geri_al(calisma: Calisma) -> None:
    UygulananCalisma.objects.filter(calisma=calisma).delete()
    calisma.durum = "taslak"
    calisma.save(update_fields=["durum", "degisiklik"])
