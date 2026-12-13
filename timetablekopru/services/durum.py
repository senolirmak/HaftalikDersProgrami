"""Çalışmanın özet sayıları, modül durum etiketleri, ön kontroller ve nöbet/kapasite hesapları."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from django.urls import reverse

from ..models import (Calisma, CalismaDers, CalismaOgretmen, DersAtama, Sube, UretimCalistirmasi, parcalar,
                      varsayilan_blok)
from .kisitlar import ogretmen_kapali
from .yardimci import tr_sira, ttk_aktif

TAMAM, EKSIK, BEKLIYOR, HAZIR_DEGIL = "Tamam", "Eksik var", "Bekliyor", "Hazır değil"


def ogretmen_yukleri(calisma: Calisma) -> dict[int, int]:
    yuk: Counter = Counter()
    for oid, saat in calisma.atamalar.values_list("ogretmen_id", "saat"):
        yuk[oid] += saat
    return dict(yuk)


def gerekli_saatler(calisma: Calisma) -> dict[tuple[int, int], tuple[int, str]]:
    """(ders_id, düzey) -> (haftalık saat, blok)"""
    out = {}
    for d in calisma.dersler.prefetch_related("duzeyler"):
        for z in d.duzeyler.all():
            if z.haftalik_saat:
                out[(d.id, z.duzey)] = (z.haftalik_saat, z.blok_yapisi)
    return out


def hucreler(calisma: Calisma) -> dict[tuple[int, int], list]:
    """(şube_id, ders_id) -> atamalar"""
    out: dict[tuple[int, int], list] = defaultdict(list)
    for a in calisma.atamalar.filter(sube__isnull=False).select_related("ogretmen"):
        out[(a.sube_id, a.ders_id)].append(a)
    return out


def bos_hucreler(calisma: Calisma) -> list[tuple]:
    """Zorunlu dersin düzeyde saati var ama şubede ataması yok: [(şube, ders, saat)]"""
    gerekli = gerekli_saatler(calisma)
    h = hucreler(calisma)
    dersler = {d.id: d for d in calisma.dersler.all()}
    out = []
    for s in calisma.subeler.all():
        for (did, z), (saat, _) in gerekli.items():
            if z == s.duzey and dersler[did].tur == "zorunlu" and not h.get((s.id, did)):
                out.append((s, dersler[did], saat))
    return out


def atanmamis_dersler(calisma: Calisma) -> list[dict]:
    """Öğretmeni olmayan şube dersleri: havuzdakiler (öğretmenden kaldırılan) + ataması olmayan zorunlu dersler.
    Her satırda atanabilecek öğretmenler: yükü uygun olanlar, sonra dersi zaten okutanlar önce."""
    from ..models import OgretmenDersYetkisi
    yuk = ogretmen_yukleri(calisma)
    ogretmenler = sorted(calisma.ogretmenler.all(), key=lambda o: tr_sira(o.ad))
    okutan: dict[int, set[int]] = defaultdict(set)
    sahip: dict[tuple, set[int]] = defaultdict(set)
    for oid, did, sid in calisma.atamalar.values_list("ogretmen_id", "ders_id", "sube_id"):
        okutan[did].add(oid)
        sahip[(did, sid)].add(oid)
    yetkili: dict[int, set[int]] = defaultdict(set)
    if ttk_aktif():
        for oid, did in OgretmenDersYetkisi.objects.filter(ogretmen__calisma=calisma, isaretli=True).values_list(
                "ogretmen_id", "ders_id"):
            yetkili[did].add(oid)
    satirlar = []
    havuzda = set()
    for x in calisma.atanmamislar.select_related("ders", "sube"):
        havuzda.add((x.ders_id, x.sube_id))
        satirlar.append({"tur": "havuz", "id": x.pk, "ders": x.ders, "sube": x.sube, "saat": x.saat,
                         "blok": x.blok_yapisi or varsayilan_blok(x.saat),
                         "onceki": x.onceki_ogretmen})
    for s, dd, saat in bos_hucreler(calisma):
        if (dd.id, s.id) not in havuzda:
            blok = gerekli_saatler(calisma).get((dd.id, s.duzey), (saat, ""))[1]
            satirlar.append({"tur": "zorunlu", "id": "", "ders": dd, "sube": s, "saat": saat,
                             "blok": blok or varsayilan_blok(saat), "onceki": ""})
    for r in satirlar:
        adaylar = []
        for o in ogretmenler:
            if o.id in sahip.get((r["ders"].id, r["sube"].id), set()):
                continue
            if ttk_aktif() and o.id not in yetkili[r["ders"].id]:
                continue
            y = yuk.get(o.id, 0)
            adaylar.append({"o": o, "yuk": y, "uygun": y + r["saat"] <= o.maks_saat,
                            "okutuyor": o.id in okutan[r["ders"].id]})
        adaylar.sort(key=lambda a: (not a["uygun"], not a["okutuyor"], a["yuk"]))
        r["adaylar"] = adaylar
    satirlar.sort(key=lambda r: (r["sube"].duzey, tr_sira(r["sube"].ad), tr_sira(r["ders"].ad)))
    return satirlar


def saat_ozeti(calisma: Calisma) -> tuple[int, int]:
    """(atanan, toplam) şube-ders saati. Zorunlu: çizelge saati; seçmeli: atanan kadar."""
    gerekli = gerekli_saatler(calisma)
    dersler = {d.id: d for d in calisma.dersler.all()}
    h = hucreler(calisma)
    atanan = toplam = 0
    for s in calisma.subeler.all():
        for (did, z), (saat, _) in gerekli.items():
            if z == s.duzey and dersler[did].tur == "zorunlu":
                toplam += saat
                atanan += min(saat, max((a.saat for a in h.get((s.id, did), [])), default=0))
        for (sid, did), lst in h.items():
            if sid == s.id and dersler[did].tur != "zorunlu":
                n = max(a.saat for a in lst)
                toplam += n
                atanan += n
    return atanan, toplam


def sube_saatleri(calisma: Calisma) -> dict[int, int]:
    """Şubenin haftalık toplam ders saati (ortak dersler bir kez)."""
    out: Counter = Counter()
    for (sid, _), lst in hucreler(calisma).items():
        ortak = lst[0].ders.ortak
        out[sid] += max(a.saat for a in lst) if ortak else sum(a.saat for a in lst)
    return dict(out)


def son_calistirma(calisma: Calisma) -> UretimCalistirmasi | None:
    """Çalışmanın asıl üretimi (yoksa en son kayıt)."""
    return calisma.asil_uretim or calisma.calistirmalar.first()


def incelenen(calisma: Calisma) -> UretimCalistirmasi | None:
    """İyileştirmede incelenen: asıl üretim (içe alınmışsa), yoksa içe alınmış çatal."""
    return (calisma.calistirmalar.filter(rol="asil").exclude(secili_deneme="").first()
            or calisma.calistirmalar.filter(rol="catal").exclude(secili_deneme="").first())


# ---------------------------------------------------------------- kapasite / nöbet

@dataclass
class Kapasite:
    toplam: int
    gun: int
    gunluk: int
    sigar: bool
    metin: str


def gunluk_sinir(calisma: Calisma, ad: str) -> int:
    k = calisma.kisitlar.filter(tur="ogretmen_max_saat", aktif=True).first()
    if not k:
        return len(calisma.saatler)
    return int((k.kapsam.get("istisnalar") or {}).get(ad, k.kapsam.get("deger", len(calisma.saatler))))


def max_gun(calisma: Calisma, ad: str) -> int:
    n = len(calisma.gunler)
    for k in calisma.kisitlar.filter(tur="ogretmen_max_gun", aktif=True):
        kim = k.kapsam.get("ogretmenler")
        if kim == "tumu" or ad in (kim or []):
            n = min(n, int(k.kapsam.get("deger", n)))
    return n


def kapasite(calisma: Calisma, ogretmen, kapali: dict[str, set[int]] | None = None, yuk: int | None = None) -> Kapasite:
    """Öğretmenin toplam saati, kapalı saatler ve gün sınırıyla kalan günlere sığıyor mu?"""
    kisitlar = list(calisma.kisitlar.all())
    kapali = kapali if kapali is not None else ogretmen_kapali(kisitlar, ogretmen.ad)
    yuk = yuk if yuk is not None else sum(a.saat for a in ogretmen.atamalar.all())
    gunluk = gunluk_sinir(calisma, ogretmen.ad)
    acik = sorted((min(gunluk, len(calisma.saatler) - len(kapali.get(g, set()))) for g in calisma.gunler), reverse=True)
    acik = [x for x in acik if x > 0]
    mg = max_gun(calisma, ogretmen.ad)
    kullanilir = acik[:mg]
    sigma = sum(kullanilir)
    en_buyuk_blok = max((max(a.parcalar, default=0) for a in ogretmen.atamalar.all()), default=0)
    blok_sigar = not en_buyuk_blok or (bool(kullanilir) and en_buyuk_blok <= max(kullanilir))
    sigar = yuk <= sigma and blok_sigar
    metin = (f"{yuk} saat ders kalan {len(kullanilir)} güne "
             + ("sığıyor" if sigar else "SIĞMIYOR")
             + f" (günde en çok {gunluk} → {sigma}).")
    if not blok_sigar:
        metin += f" En uzun blok ({en_buyuk_blok} saat) hiçbir güne sığmıyor."
    return Kapasite(toplam=yuk, gun=len(kullanilir), gunluk=gunluk, sigar=sigar, metin=metin)


def nobet_gun_tablosu(calisma: Calisma) -> list[dict]:
    """Gün başına: nöbet tutabilecek, hedef, atanmış nöbetçi, 3–4 ders alabilecek aday, durum."""
    na = getattr(calisma, "nobet_ayari", None)
    hedef = na.gunluk_nobetci if na else 10
    mn = na.min_ders if na else 3
    kisitlar = list(calisma.kisitlar.all())
    yuk = ogretmen_yukleri(calisma)
    yasak = (na.yasak_gunler if na else {}) or {}
    ca = getattr(calisma, "cuma_ayari", None)
    namaz = {p.ad for p in ca.personel.all()} if ca and ca.aktif and na and na.namaz_cuma_kesin else set()
    atanmis = Counter(calisma.nobet_gorevleri.values_list("gun", flat=True))
    satirlar = []
    ogretmenler = [o for o in calisma.ogretmenler.all() if o.nobet_tutar and yuk.get(o.id, 0) >= mn]
    for g in calisma.gunler:
        tutabilir = aday = 0
        for o in ogretmenler:
            if g in yasak.get(o.ad, []) or (ca and g == ca.gun and o.ad in namaz):
                continue
            kapali = ogretmen_kapali(kisitlar, o.ad).get(g, set())
            if len(kapali) >= len(calisma.saatler):
                continue
            tutabilir += 1
            # nöbet gününde kendi kapalı saatleri kalkar (hazırlama kuralı) -> günde mn ders alabilir mi
            if gunluk_sinir(calisma, o.ad) >= mn:
                aday += 1
        if aday >= hedef * 1.5:
            durum, renk = "Yeterli", "ok"
        elif aday >= hedef:
            durum, renk = "Sınırda", "uyari"
        else:
            durum, renk = "Yetersiz", "hata"
        satirlar.append({"gun": g, "tutabilir": tutabilir, "hedef": hedef, "aday": aday, "atanmis": atanmis.get(g, 0),
                         "durum": durum, "renk": renk})
    return satirlar


# ---------------------------------------------------------------- ön kontrol

def on_kontrol(calisma: Calisma) -> list[dict]:
    """Üretim öncesi kontroller: [{seviye: ok|uyari|hata, metin}]"""
    out = []
    bos = bos_hucreler(calisma)
    out.append({"seviye": "ok" if not bos else "uyari",
                "metin": "Tüm dersler öğretmene atandı" if not bos else f"{len(bos)} şube-ders hücresi atanmamış"})
    yuk = ogretmen_yukleri(calisma)
    asan = [o for o in calisma.ogretmenler.all() if yuk.get(o.id, 0) > o.maks_saat]
    out.append({"seviye": "ok" if not asan else "hata",
                "metin": "Öğretmen yükleri üst sınırın altında" if not asan else
                "Üst sınırı aşan: " + ", ".join(f"{o.ad} ({yuk[o.id]}/{o.maks_saat})" for o in asan[:5])})
    sigmayan = []
    for o in calisma.ogretmenler.prefetch_related("atamalar"):
        k = kapasite(calisma, o, yuk=yuk.get(o.id, 0))
        if not k.sigar:
            sigmayan.append(o.ad)
    if sigmayan:
        out.append({"seviye": "hata", "metin": "Kalan günlere sığmayan: " + ", ".join(sigmayan[:6])})
    ss = sube_saatleri(calisma)
    asan_sube = [s for s in calisma.subeler.all() if ss.get(s.id, 0) > calisma.slot_sayisi]
    duzey_tipik: dict[int, Counter] = defaultdict(Counter)
    for s in calisma.subeler.all():
        duzey_tipik[s.duzey][ss.get(s.id, 0)] += 1
    farkli = [s for s in calisma.subeler.all()
              if ss.get(s.id, 0) != duzey_tipik[s.duzey].most_common(1)[0][0]]
    if asan_sube:
        out.append({"seviye": "hata", "metin": "Haftalık saati slot sayısını aşan şube: "
                    + ", ".join(f"{s.ad} ({ss[s.id]})" for s in asan_sube)})
    out.append({"seviye": "ok" if not farkli else "uyari",
                "metin": "Şube haftalık saatleri çizelgeyle uyumlu" if not farkli else
                "Düzeyinden farklı saatli şube: " + ", ".join(f"{s.ad} ({ss.get(s.id, 0)})" for s in farkli[:6])})
    havuz = calisma.atanmamislar.count()
    if havuz:
        out.append({"seviye": "uyari", "metin": f"{havuz} ders öğretmensiz (Öğretmene Ders Atama → Öğretmeni atanmamış "
                    "dersler); bunlar programa girmez"})
    ttk_disi = ttk_aktif() and calisma.atamalar.filter(ogretmen__yetkiler__ders=models_F("ders"),
                                       ogretmen__yetkiler__kaynak="atama").count()
    if ttk_disi:
        out.append({"seviye": "uyari", "metin": f"{ttk_disi} şube ataması öğretmenin TTK listesinde yok (Öğretmenler ekranında 'TTK dışı')"})
    na = getattr(calisma, "nobet_ayari", None)
    if na and na.aktif:
        tablo = nobet_gun_tablosu(calisma)
        sorunlu = [r for r in tablo if r["renk"] != "ok"]
        atanmamis = [r for r in tablo if r["atanmis"] < r["hedef"]]
        if sorunlu:
            out.append({"seviye": "hata" if any(r["renk"] == "hata" for r in sorunlu) else "uyari",
                        "metin": ", ".join(f"{r['gun']}" for r in sorunlu) + " nöbetçi sayısı "
                        + ("yetersiz" if any(r["renk"] == "hata" for r in sorunlu) else "sınırda")})
        elif not calisma.nobet_gorevleri.exists():
            out.append({"seviye": "uyari", "metin": "Nöbet çizelgesi boş (Özel Ayarlar → Dağıt)"})
        elif atanmamis:
            out.append({"seviye": "uyari", "metin": "Hedefin altında nöbetçi atanmış gün: "
                        + ", ".join(f"{r['gun']} ({r['atanmis']}/{r['hedef']})" for r in atanmamis)})
        else:
            out.append({"seviye": "ok", "metin": "Nöbetçi sayısı her gün yeterli"})
    from .tekil import analiz, ozet
    t = ozet(analiz(calisma))
    if t["bekleyen"]:
        out.append({"seviye": "uyari", "metin": f"Tekil ders darboğazı: {t['bekleyen']} önerilen art arda çift bekliyor "
                    "(Özel Ayarlar → 6 Tekil ders eşleştirme)"})
    elif t["kayitli"]:
        out.append({"seviye": "ok", "metin": f"Tekil ders eşleştirme: {t['kayitli']} çift art arda bağlı"})
    return out


def models_F(ad):
    from django.db.models import F
    return F(ad)


# ---------------------------------------------------------------- modül kartları

def moduller(calisma: Calisma) -> list[dict]:
    pk = calisma.pk
    ogr = list(calisma.ogretmenler.all())
    dersler = list(calisma.dersler.prefetch_related("duzeyler"))
    atama_var = calisma.atamalar.exists()
    yuk = ogretmen_yukleri(calisma)
    bos = bos_hucreler(calisma) if atama_var else []
    son = son_calistirma(calisma)
    inc = incelenen(calisma)

    def d_ogretmen():
        if not ogr:
            return BEKLIYOR
        return TAMAM if all(o.brans for o in ogr) else EKSIK

    def d_ders():
        if not dersler:
            return BEKLIYOR
        return TAMAM if all(any(z.haftalik_saat for z in d.duzeyler.all())
                            for d in dersler) else EKSIK

    def d_atama():
        if not atama_var:
            return BEKLIYOR
        asan = any(yuk.get(o.id, 0) > o.maks_saat for o in ogr)
        return EKSIK if asan else TAMAM

    def d_kisit():
        if not calisma.kisitlar.exists():
            return BEKLIYOR
        return TAMAM

    def d_ozel():
        na = getattr(calisma, "nobet_ayari", None)
        if not na:
            return BEKLIYOR
        if na.aktif and not calisma.nobet_gorevleri.exists():
            return EKSIK
        return TAMAM

    def d_uretim():
        if not son:
            return HAZIR_DEGIL if not atama_var else BEKLIYOR
        return {"suruyor": "Sürüyor", "bitti": "Bitti", "takildi": "Takıldı", "hata": "Hata",
                "durduruldu": "Durduruldu", "bekliyor": BEKLIYOR}.get(son.durum, son.durum)

    def d_iyi():
        return "İnceleniyor" if inc else HAZIR_DEGIL

    return [
        {"ad": "Öğretmenler", "aciklama": "Personel bilgileri, branş" + (" ve TTK'ya göre okutabildiği dersler" if ttk_aktif() else ", görev ve yük sınırı"),
         "durum": d_ogretmen(), "url": reverse("timetablekopru:ogretmenler", args=[pk])},
        {"ad": "Okul Dersleri", "aciklama": "Sınıf düzeylerine göre dersler, haftalık saatler ve blok yapısı",
         "durum": d_ders(), "url": reverse("timetablekopru:dersler", args=[pk])},
        {"ad": "Öğretmene Ders Atama", "aciklama": "Öğretmen bazında ders ve şube atama, ders yükü takibi",
         "durum": d_atama(), "url": reverse("timetablekopru:atama_ogretmen", args=[pk])},
        {"ad": "Sınıf/Şube Ders Atama", "aciklama": "Şube × ders tablosunda öğretmen eşleştirme",
         "durum": (EKSIK if bos else TAMAM) if atama_var else BEKLIYOR, "url": reverse("timetablekopru:atama_sube", args=[pk])},
        {"ad": "Kısıtlar", "aciklama": "Öğretmen boş günleri, uygun olmayan saatler, boşluk sınırları",
         "durum": d_kisit(), "url": reverse("timetablekopru:kisitlar", args=[pk])},
        {"ad": "Özel Ayarlar", "aciklama": "Nöbetçi dağılımı ve Cuma namazına giden personel",
         "durum": d_ozel(), "url": reverse("timetablekopru:ozel", args=[pk])},
        {"ad": "Üretim", "aciklama": ".fet dosyasını oluştur, fet-cl ile çalıştır, sonuçları içe al",
         "durum": d_uretim(), "url": reverse("timetablekopru:uretim", args=[pk])},
        {"ad": "İyileştirmeler", "aciklama": "Boşlukları azalt, ders yer değiştirme, kilitle ve yeniden üret",
         "durum": d_iyi(), "url": reverse("timetablekopru:iyilestirme", args=[pk, inc.pk]) if inc else ""},
    ]


def etiket_sinifi(durum: str) -> str:
    return {TAMAM: "ok", "Bitti": "ok", "İnceleniyor": "mavi", EKSIK: "uyari", "Takıldı": "uyari",
            "Sürüyor": "mavi", "Hata": "hata", "Yayında": "ok"}.get(durum, "gri")


def calisma_bilgileri(calismalar) -> dict[int, dict]:
    """Çalışma başına özet sayılar (başlangıç listesi): etkinlik (blok parçası), ders saati, ders görevli öğretmen...
    Şubesiz yer tutucu atamalar (BOŞ4 vb.) öğrencisiz olduğundan ders saatine/öğretmen sayısına katılmaz; ayrı sayılır."""
    from django.db.models import Count
    ids = [c.pk for c in calismalar]
    b = {i: {"etkinlik": 0, "saat": 0, "ogretmen_set": set(), "ders_set": set(), "atama": 0, "yer_tutucu": 0} for i in ids}
    ortak_goruldu: set[tuple] = set()
    for cid, oid, did, sube, saat, blok, ortak in DersAtama.objects.filter(calisma_id__in=ids).values_list(
            "calisma_id", "ogretmen_id", "ders_id", "sube_id", "saat", "blok_yapisi", "ders__ortak"):
        x = b[cid]
        n = len(parcalar(blok)) if blok and sum(parcalar(blok)) == saat else len(parcalar(varsayilan_blok(saat)))
        if sube is None:
            x["yer_tutucu"] += n
            continue
        x["ogretmen_set"].add(oid)
        x["ders_set"].add(did)
        x["atama"] += 1
        if ortak:   # ortak ders: şube başına tek etkinlik, birden çok öğretmen (timetable_disa ile aynı)
            if (cid, did, sube) in ortak_goruldu:
                continue
            ortak_goruldu.add((cid, did, sube))
        x["etkinlik"] += n
        x["saat"] += saat
    sayim = lambda model: dict(model.objects.filter(calisma_id__in=ids).values_list("calisma_id").annotate(n=Count("pk")))
    subeler, ogretmenler, dersler = sayim(Sube), sayim(CalismaOgretmen), sayim(CalismaDers)
    for i, x in b.items():
        x["ogretmen"] = len(x.pop("ogretmen_set"))
        x["ders"] = len(x.pop("ders_set"))
        x["sube"], x["kadro"] = subeler.get(i, 0), ogretmenler.get(i, 0)
        x["ders_tanimli"] = dersler.get(i, 0)
    return b
