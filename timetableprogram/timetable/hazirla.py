"""
Tek yapılandırma dosyasından (kurallar.json) .fet hazırlama hattı.

Adımlar (sıra önemlidir):
  0. bolmeler    : ders bölme desenlerini düzelt (ör. TDE 2+2+1)
  1. genel       : genel kısıtları pasifleştir, yer tutucu etkinlikleri sil
  2. ogretmenler : öğretmene özel düzenlemeler (müsaitliği aç, kapalı saat ekle, son saatler boş, boş gün)
  3. nobet       : nöbet günü müsait-değil saatlerini kaldır, nöbet günü min/max ders,
                   her saatte en az K boş nöbetçi
  3b. gunluk_yuk : öğretmen başına günde en fazla ders saati (gerekirse otomatik yükseltilir)
  4. derslikler  : gerçek/sanal derslikler ve etkinlik-derslik atamaları
  5. kontrol     : analiz + nöbet ön kontrolü + derslik doluluk kontrolü

Yapılandırmadaki göreli dosya yolları yapılandırma dosyasının dizinine göre çözülür.
Kaynak .fet asla değiştirilmez.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import derslik as derslik_mod
from .analiz import BILGI, HATA, analiz_et
from .gunluk_yuk import gunluk_yuk_uygula, ogretmen_bos_gun
from .donusum import (DonusumRaporu, bolmeyi_duzelt, bos_saat_gunluk, bos_saat_haftalik, genel_kisitlari_pasiflestir,
                      ogretmen_aralik_max_gun,
                      ogretmen_kapali_ekle, ogretmen_musaitligini_ac, yer_tutuculari_kaldir)
from .nobet import (NobetGorevi, acilan_kapalilari_geri_yukle, nobet_dogrula, nobet_kisitlarini_uygula, nobet_oku,
                    nobet_on_kontrol)
from .veri import TimetableVeri, oku, yenile


class YapilandirmaHatasi(ValueError):
    pass


@dataclass
class HazirlamaSonucu:
    veri: TimetableVeri
    hedef: Path
    rapor: DonusumRaporu
    hatalar: list[str] = field(default_factory=list)
    uyarilar: list[str] = field(default_factory=list)
    nobet: list[NobetGorevi] = field(default_factory=list)


def yapilandirma_oku(yol: str | Path) -> tuple[dict, Path]:
    yol = Path(yol).resolve()
    try:
        return json.loads(yol.read_text(encoding="utf-8")), yol.parent
    except json.JSONDecodeError as e:
        raise YapilandirmaHatasi(f"{yol}: JSON hatası: {e}")


def _yol(deger: str, kok: Path) -> Path:
    p = Path(deger).expanduser()
    return p if p.is_absolute() else (kok / p).resolve()


def _saat_adlari(veri: TimetableVeri, numaralar) -> list[str]:
    istenen = {str(n) for n in numaralar}
    saatler = [h for h in veri.saatler if h.split(".")[0].strip() in istenen]
    if len(saatler) != len(istenen):
        raise YapilandirmaHatasi(f"Saat bulunamadı: {sorted(istenen)}")
    return saatler


def _genel(veri: TimetableVeri, yap: dict, rapor: DonusumRaporu, nobet: list[NobetGorevi] | None = None) -> TimetableVeri:
    if yap.get("pasiflestir"):
        genel_kisitlari_pasiflestir(veri, rapor, yap["pasiflestir"])
    if yap.get("bos_saat_haftalik"):
        if "ConstraintTeachersMaxGapsPerWeek" in yap.get("pasiflestir", []):
            raise YapilandirmaHatasi("genel: bos_saat_haftalik verilmiş ama ConstraintTeachersMaxGapsPerWeek pasifleştiriliyor.")
        bos_saat_haftalik(veri, yap["bos_saat_haftalik"], rapor, {n.ogretmen for n in nobet or []})
    if yap.get("bos_saat_gunluk"):
        if "ConstraintTeachersMaxGapsPerDay" in yap.get("pasiflestir", []):
            raise YapilandirmaHatasi("genel: bos_saat_gunluk verilmiş ama ConstraintTeachersMaxGapsPerDay pasifleştiriliyor.")
        bos_saat_gunluk(veri, yap["bos_saat_gunluk"], rapor)
    if yap.get("yer_tutucu_sil"):
        yer_tutuculari_kaldir(veri, rapor, yap["yer_tutucu_sil"])
    return yenile(veri)


def _ogretmenler(veri: TimetableVeri, yap: dict, nobet: list[NobetGorevi], rapor: DonusumRaporu) -> TimetableVeri:
    nobet_gunu = {n.ogretmen: n.gun for n in nobet}
    for ad, k in yap.items():
        if ad.startswith("_"):
            continue
        if ad not in veri.ogretmenler:
            raise YapilandirmaHatasi(f"ogretmenler: .fet'te olmayan öğretmen {ad!r}")
        if k.get("musaitlik_ac"):
            ogretmen_musaitligini_ac(veri, ad, rapor)
        for gun, numaralar in k.get("kapali", {}).items():
            if gun not in veri.gunler:
                raise YapilandirmaHatasi(f"ogretmenler/{ad}/kapali: bilinmeyen gün {gun!r}")
            if nobet_gunu.get(ad) == gun:
                rapor.ekle(f"  UYARI: {ad} için {gun} nöbet günü; bu kapalı saatler nöbet adımında kaldırılacak.")
            ogretmen_kapali_ekle(veri, ad, gun, _saat_adlari(veri, numaralar), rapor)
        if k.get("bos_gun"):
            ogretmen_bos_gun(veri, ad, int(k["bos_gun"]), rapor)
        if "son_saatler_bos" in k:
            saat = _saat_adlari(veri, [k["son_saatler_bos"]])[0]
            nobetci = ad in nobet_gunu
            ogretmen_aralik_max_gun(veri, ad, saat, len(veri.gunler) - (2 if nobetci else 1), rapor,
                                    yorum=f"{'nöbet günü hariç ' if nobetci else ''}en az bir gün {saat} ve sonrası boş")
    return yenile(veri)


def namaz_cuma_yasaklari(yap: dict) -> dict[str, set[str]]:
    """nobet.namaza_gidene_cuma_yok açıksa Cuma namazına gidenlerin (cuma_namazi.ogretmenler) nöbet tutamayacağı gün."""
    cn = yap.get("cuma_namazi")
    if not cn or not (yap.get("nobet") or {}).get("namaza_gidene_cuma_yok"):
        return {}
    return {t: {cn.get("gun", "Cuma")} for t in cn.get("ogretmenler", []) if not t.startswith("_")}


def etkin_yasak_gunler(yap: dict) -> dict[str, set[str]]:
    """Öğretmenin nöbet tutamayacağı günler: nobet.yasak_gunler + Cuma namazı kuralından gelenler."""
    y = {t: set(g) for t, g in ((yap.get("nobet") or {}).get("yasak_gunler") or {}).items() if not t.startswith("_")}
    for t, g in namaz_cuma_yasaklari(yap).items():
        y.setdefault(t, set()).update(g)
    return y


def _namaz_kapalilari(veri: TimetableVeri, cn: dict | None) -> dict[str, dict[str, set[str]]]:
    """Cuma namazına gidenlerin namaz saatleri: {öğretmen: {gün: {saat adı}}} (nöbet günü de kapalı kalır)."""
    if not cn:
        return {}
    gun = cn.get("gun", "Cuma")
    saatler = set(_saat_adlari(veri, cn.get("saatler", [5, 6])))
    return {t: {gun: saatler} for t in cn.get("ogretmenler", []) if not t.startswith("_")}


def _cuma_namazi(veri: TimetableVeri, yap: dict, nobet: list[NobetGorevi], rapor: DonusumRaporu) -> TimetableVeri:
    """Cuma namazına giden öğretmenlerin seçili saatleri kapalı (müsait değil, %100).
    yap: {"gun": "Cuma", "saatler": [5, 6], "ogretmenler": ["AD SOYAD", ...]}. Nöbet günü bu gün olsa da uygulanır."""
    gun = yap.get("gun", "Cuma")
    if gun not in veri.gunler:
        raise YapilandirmaHatasi(f"cuma_namazi: bilinmeyen gün {gun!r}")
    saatler = _saat_adlari(veri, yap.get("saatler", [5, 6]))
    nobet_gunu = {n.ogretmen: n.gun for n in nobet}
    ogretmenler = [t for t in yap.get("ogretmenler", []) if not t.startswith("_")]
    for t in ogretmenler:
        if t not in veri.ogretmenler:
            raise YapilandirmaHatasi(f"cuma_namazi: .fet'te olmayan öğretmen {t!r}")
        ogretmen_kapali_ekle(veri, t, gun, saatler, rapor)
    nobetci = [t for t in ogretmenler if nobet_gunu.get(t) == gun]
    rapor.ekle(f"Cuma namazı: {len(ogretmenler)} öğretmen, {gun} {', '.join(saatler)} kapalı"
               + (f" (nöbet günü {gun} olan {len(nobetci)} öğretmen dahil)" if nobetci else "") + ".")
    return yenile(veri)


def hazirla(yapilandirma: str | Path, kaynak: str | Path | None = None,
            hedef: str | Path | None = None, cikti_koku: Path | None = None) -> HazirlamaSonucu:
    yap, kok = yapilandirma_oku(yapilandirma)

    kaynak = Path(kaynak).resolve() if kaynak else (_yol(yap["kaynak"], kok) if yap.get("kaynak") else None)
    if not kaynak:
        raise YapilandirmaHatasi("Kaynak .fet verilmedi (komut satırı veya yapılandırmada 'kaynak').")
    if not kaynak.exists():
        raise YapilandirmaHatasi(f"Kaynak .fet bulunamadı: {kaynak}")
    hedef = Path(hedef).resolve() if hedef else (cikti_koku or kaynak.parent) / f"{kaynak.stem}_hazir.fet"
    if hedef == kaynak:
        raise YapilandirmaHatasi("Çıktı yolu kaynakla aynı olamaz.")
    hedef.parent.mkdir(parents=True, exist_ok=True)

    veri = oku(kaynak)
    rapor = DonusumRaporu()
    hatalar: list[str] = []
    # Kaynak daha önce hazırlanmış bir dosyaysa (ör. bir çözümün data_and_timetable.fet'i), nöbet adımının
    # açtığı kapalı saatleri geri koy; yoksa nöbet günü değişen öğretmenin eski kapalı saatleri kaybolur.
    geri_konan, izsiz = acilan_kapalilari_geri_yukle(veri, rapor)
    if izsiz:
        hatalar.append(
            f"Kaynak önceden hazırlanmış (nöbet kısıtları var) ama {len(izsiz)} nöbetçinin nöbet gününde açılan "
            f"kapalı saatlerinin izi yok; bu saatler kaynakta kaybolmuş olabilir ({', '.join(izsiz[:5])}"
            f"{' …' if len(izsiz) > 5 else ''}). Asıl kaynak .fet'ten hazırlayın ya da timetablekopru'da çalışmayı onarın.")
    if geri_konan:
        veri = yenile(veri)

    # Nöbet listesi önce okunur: öğretmen adımı nöbet gününü bilmeli
    nobet: list[NobetGorevi] = []
    ny = yap.get("nobet")
    if ny:
        nobet = nobet_oku(_yol(ny["dosya"], kok), ny.get("sayfa"))
        nd = nobet_dogrula(veri, nobet)
        if nd:
            raise YapilandirmaHatasi("Nöbet listesi hatalı:\n  " + "\n  ".join(nd))
        rapor.ekle(f"{len(nobet)} nöbet görevi okundu.")
        namaz = namaz_cuma_yasaklari(yap)
        for t, gunler in etkin_yasak_gunler(yap).items():
            for n in nobet:
                if n.ogretmen == t and n.gun in gunler:
                    neden = " (Cuma namazına gidiyor)" if n.gun in namaz.get(t, ()) else ""
                    raise YapilandirmaHatasi(f"Nöbet: {t} yasak gününde ({n.gun}) nöbetçi{neden}. "
                                             f"`timetable_nobet_dagit --onar` ile düzeltin.")

    if yap.get("bolmeler"):
        rapor.ekle("--- Bölmeler")
        for ders, desen in yap["bolmeler"].items():
            if ders.startswith("_"):
                continue
            if ders not in veri.dersler:
                raise YapilandirmaHatasi(f"bolmeler: .fet'te olmayan ders {ders!r}")
            hatalar += bolmeyi_duzelt(veri, ders, desen, rapor)
        veri = yenile(veri)
    if yap.get("genel"):
        rapor.ekle("--- Genel")
        veri = _genel(veri, yap["genel"], rapor, nobet)
    if yap.get("ogretmenler"):
        rapor.ekle("--- Öğretmenler")
        veri = _ogretmenler(veri, yap["ogretmenler"], nobet, rapor)
    if ny:
        rapor.ekle("--- Nöbet")
        istisnalar = {ad: tuple(v) for ad, v in ny.get("istisnalar", {}).items() if not ad.startswith("_")}
        mn, mx = ny.get("min_ders", 3), ny.get("max_ders", 4)
        hatalar += nobet_on_kontrol(veri, nobet, mn, mx, istisnalar)
        saat_bazli = {int(k): v for k, v in ny.get("en_az_bos_saat", {}).items() if not k.startswith("_")}
        gun_saat = {g: {int(s): v for s, v in sv.items()} for g, sv in (ny.get("en_az_bos_gun_saat") or {}).items()
                    if not g.startswith("_")}
        nobet_kisitlarini_uygula(veri, nobet, rapor, mn, mx, ny.get("en_az_bos"), istisnalar, saat_bazli,
                                 kapali_kalan=_namaz_kapalilari(veri, yap.get("cuma_namazi")), gun_saat_bos=gun_saat)
        veri = yenile(veri)
    if yap.get("cuma_namazi"):
        # Nöbet adımından SONRA: nöbet günü Cuma olan öğretmenin de namaz saatleri kapalı kalır
        rapor.ekle("--- Cuma namazı")
        veri = _cuma_namazi(veri, yap["cuma_namazi"], nobet, rapor)
    if yap.get("gunluk_yuk"):
        rapor.ekle("--- Günlük yük")
        gunluk_yuk_uygula(veri, yap["gunluk_yuk"], nobet, (ny or {}).get("min_ders", 3), (ny or {}).get("max_ders", 4),
                          {a: tuple(v) for a, v in (ny or {}).get("istisnalar", {}).items() if not a.startswith("_")},
                          rapor)
        veri = yenile(veri)
    if yap.get("derslikler"):
        rapor.ekle("--- Derslikler")
        dy = yap["derslikler"]
        if isinstance(dy, str):
            dy = derslik_mod.yapilandirma_oku(_yol(dy, kok))
        derslik_mod.derslikleri_uygula(veri, dy, rapor)
        hatalar += derslik_mod.derslik_doluluk_kontrolu(veri, dy)
        veri = yenile(veri)

    veri.kaydet(hedef)
    veri = oku(hedef)

    analiz = analiz_et(veri)
    hatalar += [f"{b.konu}: {b.mesaj}" for b in analiz.bulgular if b.seviye == HATA]
    uyarilar = [f"{b.konu}: {b.mesaj}" for b in analiz.bulgular if b.seviye not in (HATA, BILGI)]
    return HazirlamaSonucu(veri=veri, hedef=hedef, rapor=rapor, hatalar=hatalar, uyarilar=uyarilar, nobet=nobet)
