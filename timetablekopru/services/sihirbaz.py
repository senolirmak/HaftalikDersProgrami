"""Özel Ayarlar akış sihirbazı: birbirini etkileyen ayarların sırası ve her adımın durumu.

Sıra ve bağımlılık:
  1 Cuma namazı        → namaza gidenin kapalı saatleri; "namaza gidene Cuma nöbeti yok" ile nöbet günlerini kısıtlar
  2 Nöbet kuralları    → günlük nöbetçi, nöbet günü ders sınırı, muaflar: dağıtımın girdisi
  3 Nöbet günleri      → branşa / öğretmene göre izinli günler: dağıtımın girdisi
  4 Ders yoğunluğu     → nöbetsiz kısa FET simülasyonu (isteğe bağlı): dağıtımın tercih puanı
  5 Nöbet dağıtımı     → 1–4'e uymuyorsa yeniden dağıtılmalı (durum veriden hesaplanır)
  6 Tekil eşleştirme   → 1 saatlik dersleri art arda bağlar (kapalı saatlere ve takılma geçmişine bakar)
  → Üretim

Durum: "tamam" | "uyari" (yapılmalı) | "istege" (isteğe bağlı) | "suruyor" | "atlandi".
"""

from __future__ import annotations

from collections import Counter

from ..models import Calisma
from .durum import ogretmen_yukleri
from .nobet import yasaklar

ETIKET = {"tamam": "Tamam", "uyari": "Yapılmalı", "istege": "İsteğe bağlı", "suruyor": "Sürüyor", "atlandi": "Kapalı"}


def _nobet_sorunlari(c: Calisma, na) -> list[str]:
    yuk = ogretmen_yukleri(c)
    uygun = {o.ad for o in c.ogretmenler.all() if o.nobet_tutar and yuk.get(o.id, 0) >= na.min_ders}
    gorev = {n.ogretmen.ad: n.gun for n in c.nobet_gorevleri.select_related("ogretmen")}
    yasak = yasaklar(c)
    out = []
    eksik = sorted(uygun - set(gorev))
    if eksik:
        out.append(f"nöbeti olmayan {len(eksik)} öğretmen ({', '.join(eksik[:3])}{'…' if len(eksik) > 3 else ''})")
    yanlis = sorted(t for t, g in gorev.items() if g in yasak.get(t, set()))
    if yanlis:
        out.append(f"izin verilmeyen günde nöbetçi: {', '.join(f'{t} ({gorev[t]})' for t in yanlis[:3])}"
                   + ("…" if len(yanlis) > 3 else ""))
    say = Counter(gorev.values())
    az = [g for g in c.gunler if say[g] < na.gunluk_nobetci]
    if az:
        out.append("hedefin altında: " + ", ".join(f"{g} {say[g]}/{na.gunluk_nobetci}" for g in az))
    return out


def adimlar(c: Calisma, na, ca, ng: dict, tekil_ozet: dict, kaynaklar: list[dict], sim_calisiyor,
            ortak_pay: dict | None = None) -> dict:
    nobet_acik = na.aktif
    liste = []

    if ca.aktif and ca.personel.exists():
        liste.append(("cuma", "Cuma namazı", "tamam",
                      f"{ca.personel.count()} kişi · {ca.gun} {'–'.join(map(str, ca.kapali_saatler))}. ders · "
                      f"{ca.gun} nöbeti {dict(na.NAMAZ_CUMA)[na.namaz_cuma]}"))
    else:
        liste.append(("cuma", "Cuma namazı", "atlandi" if not ca.aktif else "istege",
                      "kapalı" if not ca.aktif else "kimse seçilmemiş"))

    if not nobet_acik:
        liste.append(("kurallar", "Nöbet kuralları", "atlandi", "nöbet üretimde uygulanmıyor"))
    else:
        liste.append(("kurallar", "Nöbet kuralları", "tamam",
                      f"günde {na.gunluk_nobetci} nöbetçi · {na.min_ders}–{na.max_ders} ders · saatte ≥{na.en_az_bos} boş"))

    kisitli = sum(1 for g in (na.yasak_gunler or {}).values() if g)
    liste.append(("nobet-gunleri", "Nöbet günleri", "atlandi" if not nobet_acik else ("tamam" if kisitli else "istege"),
                  f"{kisitli} öğretmene gün kısıtı" if kisitli else "kısıt yok (herkes serbest)"))

    sim = next((k for k in kaynaklar if k["simulasyon"]), None)
    if not nobet_acik:
        liste.append(("yogunluk", "Ders yoğunluğu", "atlandi", "—"))
    elif sim_calisiyor:
        liste.append(("yogunluk", "Ders yoğunluğu", "suruyor", f"run_{sim_calisiyor.no} simülasyonu"))
    elif sim:
        liste.append(("yogunluk", "Ders yoğunluğu", "tamam", f"run_{sim['r'].no} · {sim['deneme']} deneme"))
    else:
        liste.append(("yogunluk", "Ders yoğunluğu", "istege", "simülasyon önerilir"))

    if not nobet_acik:
        liste.append(("dagitim", "Nöbet dağıtımı", "atlandi", "—"))
    else:
        sorun = _nobet_sorunlari(c, na)
        n = c.nobet_gorevleri.count()
        pay = {g: x for g, x in (ortak_pay or {}).items() if x}
        ek = ("ortak ders payı " + ", ".join(f"{g} {x}" for g, x in pay.items())) if pay else ""
        liste.append(("dagitim", "Nöbet dağıtımı", "uyari" if sorun or not n else "tamam",
                      "; ".join(sorun + ([ek] if ek else [])) if sorun
                      else (f"{n} nöbetçi, günler hedefte" + (f" · {ek}" if ek else "") if n else "dağıtılmadı")))

    if tekil_ozet["bekleyen"]:
        liste.append(("tekil", "Tekil ders eşleştirme", "uyari",
                      f"{tekil_ozet['bekleyen']} önerilen çift bekliyor · {tekil_ozet['darbogaz']} takılan ders"))
    else:
        liste.append(("tekil", "Tekil ders eşleştirme", "tamam" if tekil_ozet["kayitli"] or not tekil_ozet["riskli"]
                      else "istege", f"{tekil_ozet['kayitli']} çift kayıtlı"))

    adim_listesi = [{"no": i, "id": a, "ad": ad, "durum": d, "etiket": ETIKET[d], "ozet": oz}
                    for i, (a, ad, d, oz) in enumerate(liste, 1)]
    for i, a in enumerate(adim_listesi):
        a["sonraki"] = adim_listesi[i + 1] if i + 1 < len(adim_listesi) else None
    siradaki = next((a for a in adim_listesi if a["durum"] in ("uyari", "suruyor")), None)
    if siradaki:
        siradaki["aktif"] = True
    return {"liste": adim_listesi, "ad": {a["id"].replace("-", "_"): a for a in adim_listesi}, "siradaki": siradaki}
