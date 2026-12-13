"""'Önceki çalışmadan kopyala': seçilen bölümleri kaynak çalışmadan yeni çalışmaya kopyalar.

Bölümler: ogretmenler, dersler, atamalar, kisitlar, ozel. Şubeler, derslikler, gün/saat düzeni her zaman
kopyalanır. Ders atamaları öğretmen ve ders gerektirdiğinden, seçilince bu ikisi de kopyalanır.
"""

from __future__ import annotations

from django.db import transaction

from ..models import (Calisma, CalismaDers, CalismaOgretmen, CumaNamaziAyari, DersAtama, DersDuzeySaati, Derslik,
                      Kisit, NobetAyari, NobetGorevi, OgretmenDersYetkisi, Sube)

BOLUMLER = [("ogretmenler", "Öğretmenler"), ("dersler", "Dersler"), ("atamalar", "Ders atamaları"),
            ("kisitlar", "Kısıtlar"), ("ozel", "Özel ayarlar")]


def _kopya(obj, **degis):
    obj.pk = None
    obj.id = None
    for k, v in degis.items():
        setattr(obj, k, v)
    obj.save()
    return obj


@transaction.atomic
def kopyala(kaynak: Calisma, hedef: Calisma, bolumler: set[str]) -> list[str]:
    if "atamalar" in bolumler:
        bolumler = bolumler | {"ogretmenler", "dersler"}
    hedef.gunler, hedef.saatler, hedef.kurum_adi = kaynak.gunler, kaynak.saatler, kaynak.kurum_adi
    hedef.kaynak_calisma = kaynak
    hedef.save()
    rapor = []
    subeler = {s.id: _kopya(s, calisma=hedef) for s in list(kaynak.subeler.all())}
    derslikler = {d.id: _kopya(d, calisma=hedef) for d in list(kaynak.derslikler.all())}
    ogretmenler: dict[int, CalismaOgretmen] = {}
    dersler: dict[int, CalismaDers] = {}
    if "ogretmenler" in bolumler:
        ogretmenler = {o.id: _kopya(o, calisma=hedef, derslik=derslikler.get(o.derslik_id))
                       for o in list(kaynak.ogretmenler.all())}
        rapor.append(f"{len(ogretmenler)} öğretmen")
    if "dersler" in bolumler:
        for d in list(kaynak.dersler.all()):
            eski_id = d.id
            duzeyler = list(d.duzeyler.all())
            dersler[eski_id] = _kopya(d, calisma=hedef, derslik=derslikler.get(d.derslik_id))
            for z in duzeyler:
                _kopya(z, ders=dersler[eski_id])
        rapor.append(f"{len(dersler)} ders")
    if ogretmenler and dersler:
        for y in OgretmenDersYetkisi.objects.filter(ogretmen__calisma=kaynak):
            _kopya(y, ogretmen=ogretmenler[y.ogretmen_id], ders=dersler[y.ders_id])
    if "atamalar" in bolumler:
        n = 0
        for a in list(kaynak.atamalar.all()):
            _kopya(a, calisma=hedef, ogretmen=ogretmenler[a.ogretmen_id], ders=dersler[a.ders_id],
                   sube=subeler.get(a.sube_id), derslik=derslikler.get(a.derslik_id))
            n += 1
        rapor.append(f"{n} ders ataması")
        for x in list(kaynak.atanmamislar.all()):
            _kopya(x, calisma=hedef, ders=dersler[x.ders_id], sube=subeler[x.sube_id],
                   derslik=derslikler.get(x.derslik_id))
    if "kisitlar" in bolumler:
        n = 0
        for k in list(kaynak.kisitlar.all()):
            _kopya(k, calisma=hedef)
            n += 1
        rapor.append(f"{n} kısıt")
    if "ozel" in bolumler:
        na = NobetAyari.objects.filter(calisma=kaynak).first()
        if na:
            _kopya(na, calisma=hedef)
        if ogretmenler:
            for g in list(kaynak.nobet_gorevleri.all()):
                _kopya(g, calisma=hedef, ogretmen=ogretmenler[g.ogretmen_id])
        ca = CumaNamaziAyari.objects.filter(calisma=kaynak).first()
        if ca:
            kisiler = [ogretmenler[p.id] for p in ca.personel.all() if p.id in ogretmenler]
            yeni = _kopya(ca, calisma=hedef)
            yeni.personel.set(kisiler)
        rapor.append("özel ayarlar")
    NobetAyari.objects.get_or_create(calisma=hedef)
    CumaNamaziAyari.objects.get_or_create(calisma=hedef, defaults={"kapali_saatler": [5, 6]})
    return rapor


# Modelleri dışarıdan kullananlar için (kopyalanan türlerin listesi)
KOPYALANAN = (Sube, Derslik, CalismaOgretmen, CalismaDers, DersDuzeySaati, OgretmenDersYetkisi, DersAtama, Kisit,
              NobetAyari, NobetGorevi, CumaNamaziAyari)
