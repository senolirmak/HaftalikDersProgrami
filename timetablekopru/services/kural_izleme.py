"""Kısıt, nöbet ve Cuma namazı ayarlarının değişiklik zamanını Calisma.kural_degisiklik alanında tutar.

İyileştirme işi başlarken kurallarını kendi dizinine kopyalar; sonradan yapılan kural değişikliği çalışan işe
yansımaz. Bu zaman damgası, kullanıcıyı bu konuda uyarmak için işin başlangıcıyla karşılaştırılır.
"""
from django.db.models.signals import post_delete, post_save
from django.utils import timezone


def _isaretle(sender, instance, **kwargs):
    from timetablekopru.models import Calisma
    Calisma.objects.filter(pk=instance.calisma_id).update(kural_degisiklik=timezone.now())


def baglan():
    from timetablekopru.models import CumaNamaziAyari, Kisit, NobetAyari, NobetGorevi
    for m in (Kisit, NobetAyari, NobetGorevi, CumaNamaziAyari):
        post_save.connect(_isaretle, sender=m, dispatch_uid=f"kural_izleme_kaydet_{m.__name__}")
        post_delete.connect(_isaretle, sender=m, dispatch_uid=f"kural_izleme_sil_{m.__name__}")
