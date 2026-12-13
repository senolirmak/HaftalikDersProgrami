"""Nöbet günü takas önerisi: iki nöbetçi öğretmenin nöbet günleri değiştirilirse sayılan pencere azalır mı?

Nöbet gününde oluşan boşluklar nöbet saatidir, pencere sayılmaz (CLAUDE.md kural 4). Pencereleri çok olan bir öğretmenin
nöbeti, boşluğunun çok olduğu güne alınırsa o boşluklar pencere olmaktan çıkar. Gün başına nöbetçi sayısı korunsun diye
yalnız ikili takas denenir. Bir takas şu koşullarla önerilir:
  - iki öğretmenin yeni günü yasak günlerinde değil (kurallar.json nobet.yasak_gunler);
  - zorunlu ihlal artmaz (nöbet günü 3–4 ders, her saatte en az N boş nöbetçi, FET sınırları: iyilestir._Durum);
  - toplam pencere azalır.
Nöbet gününde açılan kapalı saatler yeni güne taşınmış varsayılır (açılmış hâl = kapalı saatler − nöbet günü saatleri).
Öneri hesabı `uygula`/`dogrula` ile birlikte kullanılır; hesap tek başına nöbet çizelgesini ve .fet'i değiştirmez; adil dağılım (ortak ders payı, Cuma sırası) burada kontrol edilmez."""
from __future__ import annotations

import ast
import json

from timetableprogram.timetable.asamali import durum

from . import iyilestirme as I
from .yardimci import tr_sira


def _yasak(b: I.Baglam) -> dict:
    yap = json.loads(b.kurallar.read_text(encoding="utf-8")) if b.kurallar.exists() else {}
    y = (yap.get("nobet") or {}).get("yasak_gunler") or {}
    if isinstance(y, str):
        try:
            y = ast.literal_eval(y)
        except (ValueError, SyntaxError):
            y = {}
    return y if isinstance(y, dict) else {}


KAPSAMA_TOLERANSI = 1        # kapsama eşiğin en çok bu kadar altına inebilir (gün+saat istisnası olarak yazılır)


def _yaz(d, acik: set, t: str, g: str) -> None:
    """Öğretmenin nöbet gününü g yapar (nöbet günü açılan kapalı saatler yeni güne taşınır)."""
    d.gun_nobetci[d.nobet_gunu[t]].remove(t)
    d.nobet_gunu[t] = g
    d.gun_nobetci[g].append(t)
    if t in acik:
        d.na[t] = {x for x in d.pk[t] if x[0] != g}


def _bos_say(d, gunler) -> dict:
    """{(gün, saat idx): boş nöbetçi sayısı} — nöbet kapsama ölçüsü (iyilestir.nobet_ihlali ile aynı sayım)."""
    return {(g, i): sum(1 for t in d.gun_nobetci.get(g, []) if (g, i) not in d.ogr[t] and (g, i) not in d.na[t])
            for g in gunler for i in range(d.ns)}


def _kapsama_istisnasi(d, once: dict, tolerans: int = KAPSAMA_TOLERANSI):
    """Takas sonrası (d güncel) kapsama: önceki sayımdan (`once`) kötüleşip geçerli eşiğin altına inen her gün+saat için
    istisna eşiği gerekir; eşiğin (istisnasız taban eşik) `tolerans`'tan fazla altına inen varsa uygun değil.
    Döner: (uygun, {(gün, saat no): yeni eşik})."""
    sonra = _bos_say(d, {g for g, _ in once})
    istisna: dict = {}
    for (g, i), n0 in once.items():
        n1 = sonra[(g, i)]
        if n1 >= n0 or n1 >= d.esik_gs.get((g, i), d.esik[i]):
            continue
        if d.esik[i] - n1 > tolerans:
            return False, {}
        istisna[(g, i + 1)] = n1
    return True, istisna


def _istisna_liste(istisna: dict) -> list[dict]:
    return [{"gun": g, "saat": s, "esik": e} for (g, s), e in sorted(istisna.items())]


def hesapla(r, en_fazla: int = 10, tolerans: int = KAPSAMA_TOLERANSI) -> dict:
    """{"takaslar": [...], "alternatifler": [...], "once": sayılan pencere, "sonra": ..., "nobetci": n}; nöbet verisi yoksa
    takaslar boş. Kapsamayı eşiğin en çok `tolerans` altına indiren takaslar da önerilir; bunlara "istisna" listesi eklenir
    (uygulanırsa o gün+saat için eşik düşürülür)."""
    b = I.yukle(r)
    d = durum(b.veri, b.yer, b.nargs, b.ogle)
    yasak = _yasak(b)
    nobetciler = list(d.nobet_gunu)
    acik = {t for t in nobetciler if d.na[t] != d.pk[t]}

    def toplam():
        return sum(d.pencere_sayisi(t) for t in d.ogr if d.ogr[t])

    def zorunlu(ts):
        # kapalı saatte ders ve öğretmen kuralları (nöbet kapsama ayrı: istisna ile)
        kapali = sum(1 for t in ts for x in d.ogr[t] if x in d.na[t])
        return kapali + sum(d.ogretmen_puani(t)[0] for t in ts)

    def dene(a, c):
        """a ile c'nin nöbet günlerini değiştirip ölçer (durumu geri alır). Uygunsa sözlük, değilse None."""
        ga, gc = d.nobet_gunu[a], d.nobet_gunu[c]
        p0 = d.pencere_sayisi(a) + d.pencere_sayisi(c)
        z0 = zorunlu((a, c))
        once_bos = _bos_say(d, (ga, gc))
        a_once, c_once = d.pencere_sayisi(a), d.pencere_sayisi(c)
        _yaz(d, acik, a, gc)
        _yaz(d, acik, c, ga)
        p1 = d.pencere_sayisi(a) + d.pencere_sayisi(c)
        z1 = zorunlu((a, c))
        ok, istisna = _kapsama_istisnasi(d, once_bos, tolerans)
        a_son, c_son = d.pencere_sayisi(a), d.pencere_sayisi(c)
        _yaz(d, acik, a, ga)
        _yaz(d, acik, c, gc)
        if not ok or z1 > z0:
            return None
        return {"a": a, "b": c, "a_gun": ga, "b_gun": gc, "kazanc": p0 - p1, "a_once": a_once, "b_once": c_once,
                "a_sonra": a_son, "b_sonra": c_son, "istisna": _istisna_liste(istisna)}

    once = toplam()
    # Pencereyi azaltmayan ama tüm koşullara uyan (kazanç 0) takaslar: yalnız bilgi/alternatif; başlangıç durumuna göre
    alternatifler = []
    for i, a in enumerate(nobetciler):
        for c in nobetciler[i + 1:]:
            ga, gc = d.nobet_gunu[a], d.nobet_gunu[c]
            if ga == gc or gc in yasak.get(a, ()) or ga in yasak.get(c, ()):
                continue
            t = dene(a, c)
            if t and t["kazanc"] == 0:
                alternatifler.append(t)
    alternatifler.sort(key=lambda t: (tr_sira(t["a"]), tr_sira(t["b"])))
    takaslar = []
    kullanilan: set[str] = set()      # her öğretmen en çok bir takasta: öneriler birbirinden bağımsız uygulanabilsin
    while len(takaslar) < en_fazla:
        en = None
        for i, a in enumerate(nobetciler):
            for c in nobetciler[i + 1:]:
                ga, gc = d.nobet_gunu[a], d.nobet_gunu[c]
                if a in kullanilan or c in kullanilan or ga == gc or gc in yasak.get(a, ()) or ga in yasak.get(c, ()):
                    continue
                t = dene(a, c)
                if t and t["kazanc"] > 0 and (en is None or t["kazanc"] > en["kazanc"]):
                    en = t
        if not en:
            break
        _yaz(d, acik, en["a"], en["b_gun"])
        _yaz(d, acik, en["b"], en["a_gun"])
        en["a_sonra"], en["b_sonra"] = d.pencere_sayisi(en["a"]), d.pencere_sayisi(en["b"])
        takaslar.append(en)
        kullanilan |= {en["a"], en["b"]}
    secilen = {(t["a"], t["b"]) for t in takaslar}
    alternatifler = [t for t in alternatifler if (t["a"], t["b"]) not in secilen]
    return {"takaslar": takaslar, "alternatifler": alternatifler, "once": once, "sonra": toplam(), "nobetci": len(nobetciler)}


# ------------------------------------------------------------------ uygulama (hazırla → denetle → FET kilitli doğrula)

KILITLI_SURE = 150          # FET kilitli doğrulama süre sınırı (sn)


class TakasHatasi(Exception):
    pass


def _degisen_liste(nobet: list, takaslar: list[dict]) -> list:
    """Takaslar uygulanmış yeni nöbet listesi (Gün/Ad/Yer). Nöbet yeri güne bağlıdır: iki öğretmen günleriyle birlikte
    nöbet yerlerini de değiştirir (yoksa aynı gün aynı yere iki nöbetçi düşebilir)."""
    from timetableprogram.timetable.nobet import NobetGorevi
    ilk = {n.ogretmen: n for n in nobet}
    yeni_ata = {}          # öğretmen -> (yeni gün, yeni yer)
    for t in takaslar:
        na, nb = ilk.get(t["a"]), ilk.get(t["b"])
        for n, gun in ((na, t["a_gun"]), (nb, t["b_gun"])):
            if n is not None and n.gun != gun:
                raise TakasHatasi(f"{n.ogretmen} nöbet günü öneriden sonra değişmiş ({n.gun}); önerileri yenileyin.")
        if na is not None and nb is not None:
            yeni_ata[t["a"]], yeni_ata[t["b"]] = (t["b_gun"], nb.yer), (t["a_gun"], na.yer)
    return [NobetGorevi(yeni_ata[n.ogretmen][0], n.ogretmen, yeni_ata[n.ogretmen][1]) if n.ogretmen in yeni_ata else n
            for n in nobet]


def dogrula(r, takaslar: list[dict], is_dizini, kilitli_dogrula: bool = True) -> dict:
    """Takasları `is_dizini` altında hazırlar ve her koşuldan geçirir; çalışmaya/çıktı klasörüne DOKUNMAZ.
    Adımlar: yeni nöbet listesi → hazirla (nöbet kısıtları + kapalı saat izleri yeniden) → denetle (zorunlu ihlal
    artmamalı) → FET'e kilitli doğrulatma (tüm dersler mevcut yerinde kilitli). Dönen sözlük: yeni dosyalar ve ölçüler.
    Başarısızlıkta TakasHatasi."""
    import shutil
    from pathlib import Path

    from timetableprogram.timetable.calistirici import calistir
    from timetableprogram.timetable.dogrulama import denetle
    from timetableprogram.timetable.hazirla import YapilandirmaHatasi, hazirla
    from timetableprogram.timetable.lns import _alt_problem_yaz
    from timetableprogram.timetable.nobet import nobet_oku
    from timetableprogram.timetable.nobet_dagitim import excel_yaz
    from timetableprogram.timetable.veri import oku

    from ..services import uretim

    if not takaslar:
        raise TakasHatasi("Uygulanacak takas yok.")
    b = I.yukle(r)
    # Seçilen takasların birleşik kapsama kaybı: eşiğin en çok KAPSAMA_TOLERANSI altına inmeli; gereken gün+saat istisnaları
    d = durum(b.veri, b.yer, b.nargs, b.ogle)
    acik = {t for t in d.nobet_gunu if d.na[t] != d.pk[t]}
    gunler = {g for t in takaslar for g in (t["a_gun"], t["b_gun"])}
    once_bos = _bos_say(d, gunler)
    for t in takaslar:
        if d.nobet_gunu.get(t["a"]) != t["a_gun"] or d.nobet_gunu.get(t["b"]) != t["b_gun"]:
            raise TakasHatasi("Nöbet günleri öneriden sonra değişmiş; önerileri yenileyin.")
        _yaz(d, acik, t["a"], t["b_gun"])
        _yaz(d, acik, t["b"], t["a_gun"])
    kapsama_ok, istisna = _kapsama_istisnasi(d, once_bos)
    if not kapsama_ok:
        raise TakasHatasi(f"Seçili takasların birleşik nöbet kapsama kaybı eşiğin {KAPSAMA_TOLERANSI} altını aşıyor; "
                          "daha az takas seçin.")
    kok = Path(r.cikti_klasoru)
    is_ = Path(is_dizini)
    is_.mkdir(parents=True, exist_ok=True)
    eski_hazir = uretim.hazir_fet(r)
    nobet0 = nobet_oku(kok / "NobetciListesi.xlsx")
    nobet1 = _degisen_liste(nobet0, takaslar)
    shutil.copy2(kok / "kurallar.json", is_ / "kurallar.json")
    if istisna:
        yap = json.loads((is_ / "kurallar.json").read_text(encoding="utf-8"))
        gs = yap.setdefault("nobet", {}).setdefault("en_az_bos_gun_saat", {})
        for (g, sa), e in istisna.items():
            gs.setdefault(g, {})[str(sa)] = e
        (is_ / "kurallar.json").write_text(json.dumps(yap, ensure_ascii=False, indent=2), encoding="utf-8")
    excel_yaz(nobet1, is_ / "NobetciListesi.xlsx")
    yeni_hazir = is_ / eski_hazir.name
    try:
        h = hazirla(is_ / "kurallar.json", kaynak=eski_hazir, hedef=yeni_hazir)
    except YapilandirmaHatasi as e:
        raise TakasHatasi(f"Hazırlama reddetti: {e}") from None
    if h.hatalar:
        raise TakasHatasi("Hazırlama hataları: " + "; ".join(h.hatalar[:3]))
    veri = oku(yeni_hazir)
    nargs0 = b.nargs
    nargs1 = (nobet1, *nargs0[1:4], {**nargs0[4], **istisna})
    once = denetle(b.veri, b.yer, *nargs0, ogle_sonra=b.ogle)
    sonra = denetle(veri, b.yer, *nargs1, ogle_sonra=b.ogle)
    yeni_hata = [x for x in sonra.hatalar if x not in once.hatalar]
    if len(sonra.hatalar) > len(once.hatalar) or yeni_hata:
        raise TakasHatasi("Zorunlu kural ihlali doğuyor: " + "; ".join(yeni_hata[:3]))
    sonuc = {"nobet": nobet1, "hazir": yeni_hazir, "xlsx": is_ / "NobetciListesi.xlsx", "kurallar": is_ / "kurallar.json",
             "hata_once": len(once.hatalar), "hata_sonra": len(sonra.hatalar),
             "bilgi_once": len(once.bilgiler), "bilgi_sonra": len(sonra.bilgiler), "kilitli": None,
             "istisna": istisna}
    if kilitli_dogrula:
        kilitli = is_ / "kilitli" / (yeni_hazir.stem.removesuffix("_hazir") + "_cozum.fet")
        _alt_problem_yaz(yeni_hazir, b.yer, set(), kilitli)
        fr = calistir(kilitli, sure_siniri=KILITLI_SURE, cikti_dizini=is_ / "cozum")
        sonuc["kilitli"] = f"{fr.yerlesen_sayisi}/{len(veri.aktif_etkinlikler)}"
        if not fr.basarili:
            raise TakasHatasi(f"FET kilitli doğrulama başarısız ({fr.durum}, {sonuc['kilitli']} yerleşti).")
    return sonuc


def uygula(r, secilen: list[str], is_dizini=None) -> str:
    """Seçilen takasları (örn. "A B|C D") çalışmaya uygular: önce `dogrula` ile her koşul sınanır (hazırlama, denetim,
    FET kilitli doğrulama); geçerse çalışmanın nöbet görevleri ve üretim klasöründeki NobetciListesi.xlsx +
    *_hazir.fet güncellenir (eskileri `nobet_takas/<zaman>/yedek` altına alınır). Dersler yerinde kalır; yeni nöbet
    ayarlarıyla yeni çözüm için "Onayla ve yayınla" yeniden yapılmalıdır."""
    import shutil
    from datetime import datetime
    from pathlib import Path

    from django.db import transaction

    from ..models import IyilestirmeOnerisi, NobetGorevi
    from . import kural_kaydi as KK
    from . import uretim

    if hasattr(r.calisma, "uygulama"):
        raise TakasHatasi("Çalışma uygulanmış ve kilitli; önce uygulamayı geri alın.")
    if I.otomatik_calisiyor(r) or uretim.calisan():
        raise TakasHatasi("Bir üretim ya da iyileştirme çalışıyor; bitmesini bekleyin.")
    secilen = set(secilen)
    h = hesapla(r)
    onerilen = h["takaslar"] + h["alternatifler"]         # güncel durumda hâlâ geçerli olanlar
    takaslar = [t for t in onerilen if f"{t['a']}|{t['b']}" in secilen]
    if len(takaslar) != len(secilen):
        raise TakasHatasi("Seçilen takaslardan biri artık geçerli değil (program değişmiş); önerileri yenileyin.")
    kisiler = [k for t in takaslar for k in (t["a"], t["b"])]
    if len(kisiler) != len(set(kisiler)):
        raise TakasHatasi("Aynı öğretmen birden çok seçili takasta; öğretmen başına tek takas seçin.")
    kok = Path(r.cikti_klasoru)
    is_ = Path(is_dizini) if is_dizini else kok / "nobet_takas" / f"{datetime.now():%Y%m%d_%H%M%S}"
    o = dogrula(r, takaslar, is_)
    eski_hazir = uretim.hazir_fet(r)
    yedek = is_ / "yedek"
    yedek.mkdir(parents=True, exist_ok=True)
    shutil.copy2(kok / "NobetciListesi.xlsx", yedek / "NobetciListesi.xlsx")
    shutil.copy2(eski_hazir, yedek / eski_hazir.name)
    shutil.copy2(kok / "kurallar.json", yedek / "kurallar.json")
    try:
        with transaction.atomic():
            kayit = {g.ogretmen.ad: g for g in NobetGorevi.objects.filter(
                calisma=r.calisma, ogretmen__ad__in=[k for t in takaslar for k in (t["a"], t["b"])]).select_related("ogretmen")}
            for t in takaslar:          # gün ve nöbet yeri birlikte değişir (aynı güne aynı yer iki kez düşmesin)
                ga, gb = kayit.get(t["a"]), kayit.get(t["b"])
                if ga is None or gb is None:
                    continue
                ga.gun, gb.gun, ga.yer, gb.yer = t["b_gun"], t["a_gun"], gb.yer, ga.yer
                ga.save()
                gb.save()
            IyilestirmeOnerisi.objects.create(
                calistirma=r, tur="elle", durum="uygulandi", kazanc=sum(t["kazanc"] for t in takaslar),
                aciklama="Nöbet günü takası: " + "; ".join(f"{t['a']} {t['a_gun']}→{t['b_gun']} ↔ {t['b']} {t['b_gun']}→{t['a_gun']}"
                                                          for t in takaslar)[:350],
                degisiklik={"nobet_takas": takaslar, "is_dizini": str(is_)})
            if o["istisna"]:      # gün+saat kapsama istisnası bu çözüme özgüdür: çalışma ayarına (genel kurallara) yazılmaz;
                                  # çözümün kurallar.json'ında ve kural kaydında (r.kural_kaydi) tutulur
                shutil.copy2(o["kurallar"], kok / "kurallar.json")
            shutil.copy2(o["xlsx"], kok / "NobetciListesi.xlsx")
            shutil.copy2(o["hazir"], eski_hazir)
            kayit_yeni = KK.al(r.calisma)
            if o["istisna"] and kayit_yeni.get("nobet_ayari") is not None:
                gs = {g: dict(v) for g, v in ((r.kural_kaydi or {}).get("nobet_ayari") or {}).get("en_az_bos_gun_saat", {}).items()}
                for (g, sa), e in o["istisna"].items():
                    gs.setdefault(g, {})[str(sa)] = e
                kayit_yeni["nobet_ayari"]["en_az_bos_gun_saat"] = gs
            r.kural_kaydi = kayit_yeni
            r.save(update_fields=["kural_kaydi"])
    except Exception:
        shutil.copy2(yedek / "NobetciListesi.xlsx", kok / "NobetciListesi.xlsx")      # dosyaları eski hâline getir
        shutil.copy2(yedek / "kurallar.json", kok / "kurallar.json")
        shutil.copy2(yedek / eski_hazir.name, eski_hazir)
        raise
    return (f"{len(takaslar)} nöbet günü takası uygulandı (FET kilitli doğrulama {o['kilitli']}). Dersler yerinde kaldı; "
            "yeni nöbet ayarlarıyla yeni çözüm için “Onayla ve yayınla” yapın.")
