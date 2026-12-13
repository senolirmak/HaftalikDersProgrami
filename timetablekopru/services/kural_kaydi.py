"""Üretimin başladığı andaki kısıt / nöbet / Cuma namazı ayarlarının DB kaydı (UretimCalistirmasi.kural_kaydi).

Çözümün kuralları dosyada (kurallar.json) vardır ama çalışma sonradan değişince DB'deki hâl yenisidir. Bu kayıt,
çözümün hangi kurallarla üretildiğini DB'den okumayı, güncel kurallarla farkını göstermeyi ve çözümden yeni bir
çalışma açarken o kuralları geri koymayı sağlar. Öğretmenler adıyla tutulur (kopya çalışmada kimlikleri değişir).
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from ..models import Calisma, CalismaOgretmen, CumaNamaziAyari, Kisit, NobetAyari, NobetGorevi

_KISIT = ("kategori", "tur", "kapsam", "agirlik", "aktif", "aciklama")
_NOBET = ("gunluk_nobetci", "min_ders", "max_ders", "en_az_bos", "en_az_bos_saat", "en_az_bos_gun_saat", "yasak_gunler", "istisnalar",
          "namaza_gidene_cuma_yok", "namaz_cuma_yumusak", "otomatik_dagit", "aktif")
_CUMA = ("aktif", "gun", "kapali_saatler", "gecerlilik")


def al(calisma: Calisma) -> dict:
    """Çalışmanın güncel kural kümesini sözlüğe çevirir."""
    na = NobetAyari.objects.filter(calisma=calisma).first()
    ca = CumaNamaziAyari.objects.filter(calisma=calisma).first()
    return {
        "zaman": timezone.now().isoformat(timespec="seconds"),
        "kisitlar": [{a: getattr(k, a) for a in _KISIT} for k in calisma.kisitlar.all()],
        "nobet_ayari": {a: getattr(na, a) for a in _NOBET} if na else None,
        "nobet_gorevleri": [{"ogretmen": g.ogretmen.ad, "gun": g.gun, "yer": g.yer}
                            for g in calisma.nobet_gorevleri.select_related("ogretmen")],
        "cuma_ayari": ({**{a: getattr(ca, a) for a in _CUMA}, "personel": sorted(p.ad for p in ca.personel.all())}
                       if ca else None),
    }


def _anahtar(d: dict) -> str:
    import json
    return json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)


def fark(calisma: Calisma, kayit: dict) -> list[str]:
    """Kayıttaki kurallar ile çalışmanın güncel kuralları arasındaki farkın kısa açıklamaları (boşsa aynı)."""
    if not kayit:
        return []
    simdi = al(calisma)
    if kayit.get("nobet_ayari"):      # eski kayıtlarda yeni alanlar yoktur: varsayılanla karşılaştır
        kayit = {**kayit, "nobet_ayari": {"en_az_bos_gun_saat": {}, **kayit["nobet_ayari"]}}
    out = []
    eski = {_anahtar(k) for k in kayit.get("kisitlar", [])}
    yeni = {_anahtar(k) for k in simdi["kisitlar"]}
    if eski != yeni:
        out.append(f"Kısıtlar: {len(eski - yeni)} kısıt kaldırıldı/değişti, {len(yeni - eski)} eklendi/değişti")
    if _anahtar(kayit.get("nobet_ayari") or {}) != _anahtar(simdi["nobet_ayari"] or {}):
        degisen = [a for a in _NOBET if (kayit.get("nobet_ayari") or {}).get(a) != (simdi["nobet_ayari"] or {}).get(a)]
        out.append("Nöbet ayarları değişti: " + ", ".join(degisen))
    g0 = {_anahtar(g) for g in kayit.get("nobet_gorevleri", [])}
    g1 = {_anahtar(g) for g in simdi["nobet_gorevleri"]}
    if g0 != g1:
        out.append(f"Nöbet günleri: {len(g0 - g1)} görev kaldırıldı/değişti, {len(g1 - g0)} eklendi/değişti")
    if _anahtar(kayit.get("cuma_ayari") or {}) != _anahtar(simdi["cuma_ayari"] or {}):
        out.append("Cuma namazı ayarları değişti")
    return out


@transaction.atomic
def geri_koy(calisma: Calisma, kayit: dict) -> list[str]:
    """Kaydı çalışmaya yazar: mevcut kısıt / nöbet ayarı / nöbet görevi / Cuma ayarı silinip kayıttakiler konur.
    Kayıtta olup çalışmada bulunmayan öğretmen atlanır ve rapora yazılır."""
    atlanan = []
    calisma.kisitlar.all().delete()
    for k in kayit.get("kisitlar", []):
        Kisit.objects.create(calisma=calisma, **k)
    if kayit.get("nobet_ayari"):
        NobetAyari.objects.update_or_create(calisma=calisma, defaults={"en_az_bos_gun_saat": {}, **kayit["nobet_ayari"]})
    ogr = {o.ad: o for o in CalismaOgretmen.objects.filter(calisma=calisma)}
    calisma.nobet_gorevleri.all().delete()
    for g in kayit.get("nobet_gorevleri", []):
        o = ogr.get(g["ogretmen"])
        if o:
            NobetGorevi.objects.create(calisma=calisma, ogretmen=o, gun=g["gun"], yer=g.get("yer", ""))
        else:
            atlanan.append(g["ogretmen"])
    c = kayit.get("cuma_ayari")
    if c:
        ca, _ = CumaNamaziAyari.objects.update_or_create(calisma=calisma, defaults={a: c[a] for a in _CUMA})
        ca.personel.set([ogr[ad] for ad in c.get("personel", []) if ad in ogr])
    return sorted(set(atlanan))
