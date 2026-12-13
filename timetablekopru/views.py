"""timetablekopru ekranları (tasarım: docs/tasarim/fet-arayuz.md, tuval: Calismalar … Iyilestirmeler)."""

from __future__ import annotations

import json
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST


from .models import (AtanmamisDers, Calisma, CalismaDers, CalismaOgretmen, CumaNamaziAyari, DersAtama, DersDuzeySaati,
                     Kisit, NobetAyari, OgretmenDersYetkisi, Sube, UretimCalistirmasi, UygulananCalisma, parcalar,
                     varsayilan_blok)
from .services.derslik import _buyuk, brans_derslikleri
from .services import durum as D
from .services import iyilestirme as I
from .services import kural_kaydi as KK
from .services import nobet_takas as NT
from .services import nobet_yogunluk as NY
from .services import uretim as U
from .services.kisitlar import (FORM_ALANLARI, KATALOG, alan_siniri, kapsam_formdan, kapsam_ozeti, ogretmen_kapali,
                                ogretmene_uygulananlar,
                                varsayilan_kapsam)
from .services.yardimci import kaynak_adaylari, proje_kurallari, tr_sira, ttk_aktif

GUN_KISA = {"Pazartesi": "Pzt", "Salı": "Sal", "Çarşamba": "Çar", "Perşembe": "Per", "Cuma": "Cum",
            "Cumartesi": "Cmt", "Pazar": "Paz"}


def _int(x, v=None):
    try:
        return int(str(x).strip())
    except (TypeError, ValueError):
        return v


def _calisma(pk) -> Calisma:
    return get_object_or_404(Calisma, pk=pk)


def _sirala(qs, alan="ad"):
    return sorted(qs, key=lambda x: tr_sira(getattr(x, alan)))


def _ctx(calisma, **ek):
    return {"calisma": calisma, "gun_kisa": GUN_KISA, "ttk_aktif": ttk_aktif(),
            "uygulama_kilidi": hasattr(calisma, "uygulama"), **ek}


# ============================================================ 3.0 Başlangıç

def raporlar(request, pk):
    """Yayındaki (uygulanan) çalışmanın belgeleri ve raporları: program listeleri, yazdırma, nöbet çizelgesi,
    tebliğ yazıları, denetim, e-Okul Excel'i, WhatsApp ve yayın geçmişi tek yerde."""
    from timetableprogram.models import Yayin
    from timetableprogram.timetable.sonuclar import cozum_getir
    c = _calisma(pk)
    u = getattr(c, "uygulama", None)
    cozum = cozum_getir(u.cozum_kimlik) if u else None
    return render(request, "raporlar.html", _ctx(
        c, uygulama=u, cozum=cozum,
        yayinlar=Yayin.objects.filter(cozum=u.cozum_kimlik)[:10] if u else [],
        turler=[("ogretmen", "Öğretmen"), ("sinif", "Sınıf"), ("derslik", "Derslik")]))


def okul_sec(request):
    """Giriş sonrası okul seçimi (Okul Yönetim'den okul_aktar ile gelen Okul kayıtları)."""
    from django.utils.http import url_has_allowed_host_and_scheme
    from .models import Okul
    if request.method == "POST" and request.POST.get("islem") == "olustur":
        ad = request.POST.get("ad", "").strip()
        if ad and not Okul.objects.filter(ad__iexact=ad).exists():
            Okul.objects.create(ad=ad, okul_kodu=request.POST.get("okul_kodu", "").strip()[:20],
                                egitim_yili=request.POST.get("egitim_yili", "").strip()[:9],
                                donem=request.POST.get("donem", ""))
            messages.success(request, f"“{ad}” okulu oluşturuldu.")
        else:
            messages.error(request, "Okul adı gerekli ve daha önce kayıtlı olmamalı.")
        return redirect(request.get_full_path())
    okullar = list(Okul.objects.all())
    sonraki = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(sonraki, allowed_hosts={request.get_host()}):
        sonraki = ""
    if request.method == "POST":
        okul = next((o for o in okullar if str(o.pk) == request.POST.get("okul")), None)
        if okul:
            request.session["okul_id"] = okul.pk
            return redirect(sonraki or "timetablekopru:baslangic")
        messages.error(request, "Bir okul seçin.")
    elif len(okullar) == 1 and not request.GET.get("degistir"):
        request.session["okul_id"] = okullar[0].pk
        return redirect(sonraki or "timetablekopru:baslangic")
    return render(request, "okul_sec.html", {"okullar": okullar, "sonraki": sonraki,
                                             "secili": request.session.get("okul_id")})


def _agac_koku(okul):
    """{çalışma pk: kök pk} (kopya/çatal ağacının kökü) ve {kök pk: ağaçtaki çalışma sayısı}."""
    ust = dict(Calisma.objects.filter(okul=okul).values_list("pk", "kaynak_calisma_id"))

    def kok(pk):
        gorulen = set()
        while ust.get(pk) and pk not in gorulen:
            gorulen.add(pk)
            pk = ust[pk]
        return pk
    kokler = {pk: kok(pk) for pk in ust}
    boyut: dict[int, int] = {}
    for k in kokler.values():
        boyut[k] = boyut.get(k, 0) + 1
    return kokler, boyut


def _guncel_yayinla_daralt(calismalar, okul):
    """Bir çatal ağacında güncel (aktif) yayın varsa ağaçtan yalnız o kalır: ağacın öbür uygulanmış çalışmaları
    (önceki sürümler) gizlenir. Güncel yayını olmayan ağaçta uygulananların hepsi kalır."""
    kokler, _ = _agac_koku(okul)
    agaclar: dict[int, list] = {}
    for c in calismalar:
        agaclar.setdefault(kokler.get(c.pk, c.pk), []).append(c)
    kalan = []
    for uyeler in agaclar.values():
        guncel = [c for c in uyeler if getattr(c, "uygulama", None) and c.uygulama.aktif]
        kalan.extend([max(guncel, key=lambda c: c.uygulama.uygulama_tarihi)] if guncel else uyeler)
    return [c for c in calismalar if c in kalan]


def _yayindakiler(okul):
    """Ana sayfadaki 'Yayındaki program' listesi: kullanıcının uyguladığı, güncel (aktif) çalışmalar. Her ağaçtan
    yalnız güncel olan gelir; yayın bilgisi (yürürlük tarihi, sunucuya gönderim) eklenir."""
    from timetableprogram.models import Yayin
    from timetableprogram.timetable.sonuclar import cozum_getir
    liste = list(Calisma.objects.filter(okul=okul, uygulama__aktif=True).select_related("uygulama", "okul")
                 .order_by("-uygulama__uygulama_tarihi"))
    kokler, boyut = _agac_koku(okul)
    gorulen, sonuc = set(), []
    for c in liste:
        if kokler.get(c.pk, c.pk) in gorulen:
            continue
        gorulen.add(kokler.get(c.pk, c.pk))
        c.cozum = cozum_getir(c.uygulama.cozum_kimlik)
        c.gonderim = Yayin.objects.filter(cozum=c.uygulama.cozum_kimlik, islem=Yayin.GONDERIM, basarili=True).first()
        c.onceki_surum = boyut.get(kokler.get(c.pk, c.pk), 1) - 1
        sonuc.append(c)
    if sonuc:
        bilgiler = D.calisma_bilgileri(sonuc)
        for c in sonuc:
            c.bilgi = bilgiler[c.pk]
    return sonuc


def _hiyerarsik(calismalar):
    """Kopya/çatal çalışmaları kaynaklarının altına dizer (c.derinlik: girinti düzeyi). Kökler okulun aktif eğitim yılı +
    dönemi önce, sonra son değişikliğe göre (gelen sıra korunur); çocuklar oluşturulma sırasıyla. Kaynağı listede
    olmayan (silinmiş ya da aramada elenmiş) çalışma kök sayılır."""
    ids = {c.pk for c in calismalar}
    ust = {c.pk: c.kaynak_calisma_id for c in Calisma.objects.filter(okul_id=calismalar[0].okul_id)} if calismalar else {}

    def yakin_ata(c):   # listede gizli ara çalışmalar atlanır: en yakın listelenen kaynak
        a, gorulen = c.kaynak_calisma_id, set()
        while a and a not in ids and a not in gorulen:
            gorulen.add(a)
            a = ust.get(a)
        return a if a in ids else None
    ata = {c.pk: yakin_ata(c) for c in calismalar}
    cocuklar: dict[int, list] = {}
    for c in sorted(calismalar, key=lambda c: c.olusturma):
        if ata[c.pk]:
            cocuklar.setdefault(ata[c.pk], []).append(c)
    sonuc = []

    def ekle(c, derinlik, kaynak_ad):
        c.derinlik, c.kaynak_ad, c.agac_son, c.agac_boyut = derinlik, kaynak_ad, False, 1
        sonuc.append(c)
        for alt in cocuklar.get(c.pk, []):
            ekle(alt, derinlik + 1, c.ad)
    for c in sorted((c for c in calismalar if not ata[c.pk]), key=lambda c: not c.aktif_donem):
        bas = len(sonuc)
        ekle(c, 0, "")
        c.agac_boyut = len(sonuc) - bas        # kökte: ağaçtaki çalışma sayısı (kök dahil)
        sonuc[-1].agac_son = True              # grubu kapatan son satır
    return sonuc


def baslangic(request):
    from .services.calisma_kopyala import BOLUMLER
    if request.method == "POST":
        return _olustur(request)
    q = request.GET.get("q", "").strip()
    calismalar = Calisma.objects.filter(okul=request.okul).select_related("uygulama").annotate(run=Count("calistirmalar")).order_by("-degisiklik")
    hepsi = request.GET.get("hepsi") == "1"
    if not hepsi:   # varsayılan: yalnız uygulanan (yürürlüğe alınan) çalışmalar
        calismalar = calismalar.filter(uygulama__isnull=False)
    if q:
        calismalar = calismalar.filter(Q(ad__icontains=q) | Q(egitim_yili__icontains=q) | Q(not_metni__icontains=q))
    from timetableprogram.models import OkulVeriAktarimi
    son = OkulVeriAktarimi.son()
    yil = request.okul.egitim_yili or (son.egitim_yili if son else "")
    yillar = sorted({c.egitim_yili for c in Calisma.objects.filter(okul=request.okul)} | ({yil} if yil else set()), reverse=True)
    calismalar = list(calismalar)
    bilgiler = D.calisma_bilgileri(calismalar)
    uygulamalar = {u.calisma_id: u for u in UygulananCalisma.objects.filter(calisma__in=calismalar)}
    for c in calismalar:
        c.bilgi = bilgiler[c.pk]
        c.uyg = uygulamalar.get(c.pk)
        c.aktif_donem = request.okul.aktif_donemde_mi(c)
        c.asama_adi = "Uygulandı" if c.uyg else ("Üretimde" if c.run else "Hazırlık")
    tum_calismalar = list(Calisma.objects.filter(okul=request.okul).order_by("-degisiklik"))   # kopya kaynağı: görünen liste süzülse de hepsi
    yayindakiler = _yayindakiler(request.okul)
    yayin_pk = {c.pk for c in yayindakiler}
    if not hepsi:   # yayındaki program kendi listesinde; ağacın önceki sürümleri ve hazırlıktakiler gizli
        calismalar = [c for c in _guncel_yayinla_daralt(calismalar, request.okul) if c.pk not in yayin_pk]
    gizli = Calisma.objects.filter(okul=request.okul).count() - len(calismalar) - len(yayindakiler) if not hepsi else 0
    calismalar = _hiyerarsik(calismalar)
    return render(request, "timetablekopru/baslangic.html", {
        "calismalar": calismalar, "yayindakiler": yayindakiler, "hepsi": hepsi, "toplam_calisma": len(tum_calismalar), "kopya_adaylari": tum_calismalar, "gizli_sayi": gizli,
        "kopya_kaynak": _int(request.GET.get("kopya")), "q": q, "bolumler": BOLUMLER, "yillar": yillar or ["2026-2027"],
        "varsayilan_yil": yil or (yillar[0] if yillar else "2026-2027"),
        "varsayilan_donem": next((d for d in (request.okul.donem, son.donem if son else "") if d in dict(Calisma.DONEMLER)), "1. Dönem"),
        "suren_uretimler": UretimCalistirmasi.objects.filter(durum__in=["bekliyor", "suruyor"]).select_related("calisma"),
        "kaynak_fet": _kaynak_adaylari(), "durum_sinifi": {"taslak": "gri", "yayinda": "ok", "arsiv": "gri"},
    })


def _kaynak_adaylari() -> list[str]:
    try:
        return kaynak_adaylari()
    except Exception:   # noqa: BLE001 — dizin yoksa öneri listesi boş kalır
        return []


def _olustur(request):
    from .services.calisma_kopyala import kopyala
    from .services.timetable_ice import ice_aktar, varsayilan_kisitlari_ekle
    p = request.POST
    ad = p.get("ad", "").strip()
    if not ad:
        messages.error(request, "Program adı gerekli.")
        return redirect("timetablekopru:baslangic")
    if Calisma.objects.filter(ad__iexact=ad).exists():
        messages.error(request, f"“{ad}” adlı bir çalışma zaten var; farklı bir ad verin.")
        return redirect("timetablekopru:baslangic")
    kaynak = p.get("kaynak", "bos")
    try:
        with transaction.atomic():
            c = Calisma.objects.create(okul=request.okul, kurum_adi=request.okul.ad, ad=ad,
                                       egitim_yili=(p.get("egitim_yili", "").strip() or request.okul.egitim_yili)[:9],
                                       donem=p.get("donem") or request.okul.donem or "1. Dönem")
            rapor: list[str] = []
            if kaynak == "kopya":
                k = get_object_or_404(Calisma, pk=_int(p.get("kaynak_calisma")), okul=request.okul)
                rapor = kopyala(k, c, set(p.getlist("bolum")))
                c.not_metni = f"{k.ad} çalışmasından kopyalandı"
            elif kaynak == "fet":
                rapor = _fet_ile_kur(request, c)
            else:
                rapor = _bos_kur(c)
            c.save()
    except _Iptal:
        return redirect("timetablekopru:baslangic")
    messages.success(request, "Çalışma oluşturuldu.\n" + "\n".join(rapor))
    return redirect("timetablekopru:ana", c.pk)


class _Iptal(Exception):
    pass


def _fet_ile_kur(request, c: Calisma) -> list[str]:
    from .services.timetable_ice import ice_aktar
    yuklenen = request.FILES.get("fet_dosya")
    yol = request.POST.get("fet_yolu", "").strip()
    gecici = None
    if yuklenen:
        gecici = Path(tempfile.mkdtemp()) / Path(yuklenen.name).name
        with open(gecici, "wb") as f:
            for parca in yuklenen.chunks():
                f.write(parca)
        yol = str(gecici)
    if not yol or not Path(yol).expanduser().exists():
        messages.error(request, "Geçerli bir .fet dosyası seçin ya da yolunu yazın.")
        raise _Iptal
    kurallar = None
    if request.POST.get("kurallar_ile"):
        kurallar = proje_kurallari()
    try:
        rapor = ice_aktar(c, Path(yol).expanduser(), kurallar)
    except Exception as e:  # noqa: BLE001
        messages.error(request, f".fet içe aktarılamadı: {e}")
        raise _Iptal from None
    c.not_metni = f".fet içe aktarıldı ({Path(yol).name})"
    if request.POST.get("personel_ile"):
        rapor += _personel_al(c, request)
    return rapor


def _bos_kur(c: Calisma) -> list[str]:
    from .services.timetable_ice import varsayilan_kisitlari_ekle
    from .services.okul import bos_calisma_kur, personel_cek
    NobetAyari.objects.get_or_create(calisma=c)
    CumaNamaziAyari.objects.get_or_create(calisma=c, defaults={"kapali_saatler": [5, 6]})
    varsayilan_kisitlari_ekle(c)
    try:
        return bos_calisma_kur(c, personel_cek())
    except Exception as e:  # noqa: BLE001 — Okul Yönetim erişilemezse boş çalışma yine açılır
        return [f"UYARI: Okul Yönetim'den veri alınamadı ({e}); öğretmen ve dersleri elle ekleyin."]


def _personel_al(c: Calisma, request) -> list[str]:
    from .services.okul import personel_cek, personeli_uygula
    try:
        return personeli_uygula(c, personel_cek())
    except Exception as e:  # noqa: BLE001
        messages.warning(request, f"Okul Yönetim'den personel alınamadı: {e}")
        return []


@require_POST
def calisma_durum(request, pk):
    c = _calisma(pk)
    if request.POST.get("sil") == c.ad:
        c.delete()
        messages.success(request, f"'{c.ad}' silindi.")
        return redirect("timetablekopru:baslangic")
    d = request.POST.get("durum")
    if d in dict(Calisma.DURUMLAR):
        c.durum = d
    if "not_metni" in request.POST:
        c.not_metni = request.POST["not_metni"][:200]
    if request.POST.get("ad", "").strip():
        c.ad = request.POST["ad"].strip()[:150]
    c.save()
    return redirect(request.POST.get("sonra") or reverse("timetablekopru:ana", args=[pk]))


# ============================================================ 3.1 Ana ekran

AYAR_MODULLERI = ("Öğretmenler", "Okul Dersleri", "Öğretmene Ders Atama", "Sınıf/Şube Ders Atama", "Kısıtlar", "Özel Ayarlar")


def _kabuk(c, sekme, **ek):
    """Seçili çalışma sayfalarının ortak bağlamı (sol menü: Ayarlar / Üretim ve İyileştirme / Çözümler)."""
    return _ctx(c, sekme=sekme, cozum_sayisi=c.calistirmalar.exclude(kabul_cozum="").count(),
                uygulama=getattr(c, "uygulama", None), **ek)


def ana(request, pk):
    """Ayarlar: çalışmaya özgü veri, kısıt ve özel ayarlar."""
    c = _calisma(pk)
    atanan, toplam = D.saat_ozeti(c)
    son = D.son_calistirma(c)
    if son:
        U.durumu_tazele(son)
    moduller = [m for m in D.moduller(c) if m["ad"] in AYAR_MODULLERI]
    for m in moduller:
        m["sinif"] = D.etiket_sinifi(m["durum"])
    return render(request, "timetablekopru/ana.html", _kabuk(
        c, "ayarlar", moduller=moduller, ogretmen_sayisi=c.ogretmenler.count(), sube_sayisi=c.subeler.count(),
        atanan=atanan, toplam=toplam, son=son, durum_sinifi={"taslak": "gri", "yayinda": "ok", "arsiv": "gri"}))


def uretim_iyilestirme(request, pk):
    c = _calisma(pk)
    moduller = [m for m in D.moduller(c) if m["ad"] not in AYAR_MODULLERI]
    for m in moduller:
        m["sinif"] = D.etiket_sinifi(m["durum"])
    asil = c.asil_uretim
    catallar = list(c.catallar)
    simulasyonlar = list(c.calistirmalar.filter(rol="simulasyon")[:3])
    for r in ([asil] if asil else []) + catallar + simulasyonlar:
        U.durumu_tazele(r)
        r.sinif = D.etiket_sinifi({"bitti": "Bitti", "suruyor": "Sürüyor", "takildi": "Takıldı", "hata": "Hata"}.get(r.durum, ""))
    return render(request, "timetablekopru/uretim_iyilestirme.html", _kabuk(
        c, "uretim", moduller=moduller, asil=asil, catallar=catallar, simulasyonlar=simulasyonlar,
        eski_sayisi=c.calistirmalar.filter(rol="eski").count()))


def cozumler(request, pk):
    """Asıl üretim ve çatalların onaylanmış çözümleri (çalışmaya özgü). Onaylanan çatal asıl üretimin yerine geçer."""
    from timetableprogram.timetable.sonuclar import cozum_getir
    c = _calisma(pk)
    cozumlu = []
    for r in c.calistirmalar.exclude(kabul_cozum="").exclude(rol="simulasyon"):
        r.cozum = cozum_getir(r.kabul_cozum)
        if r.cozum:
            r.kural_fark = KK.fark(c, r.kural_kaydi) if r.kural_kaydi else None   # None: kayıt yok (eski üretim)
            cozumlu.append(r)
    bekleyen = list(c.calistirmalar.filter(durum="bitti", kabul_cozum="", rol__in=("asil", "catal")))
    return render(request, "timetablekopru/cozumler.html", _kabuk(c, "cozumler", cozumlu=cozumlu, bekleyen=bekleyen))


@require_POST
def cozum_iyilestir(request, pk):
    """Onaylı çözümü, kendi kısıt/nöbet ayarlarıyla (üretim klasöründeki kurallar.json ve NobetciListesi.xlsx)
    iyileştirme aşamasına alır: tablo o çözümün hâline getirilir (önceki hâl yedeklenir) ve iyileştirme sayfası açılır."""
    c = _calisma(pk)
    r = get_object_or_404(c.calistirmalar.exclude(kabul_cozum=""), pk=_int(request.POST.get("calistirma")))
    if I.otomatik_calisiyor(r):
        messages.error(request, f"run_{r.no} için bir iyileştirme işi çalışıyor; bitmesini bekleyin ya da durdurun.")
        return redirect("timetablekopru:cozumler", pk)
    try:
        deneme, n = I.kabul_cozumden_yukle(r)
    except RuntimeError as e:
        messages.error(request, str(e))
        return redirect("timetablekopru:cozumler", pk)
    messages.success(request, f"run_{r.no} onaylı çözümü iyileştirmeye alındı ({deneme} + {n} iyileştirilmiş ders; "
                              "önceki tablo hâli yedeklendi). Kısıt ve nöbet ayarları bu çözümün üretimindekilerdir.")
    return redirect("timetablekopru:iyilestirme", pk, r.pk)


@require_POST
def cozum_yeni_calisma(request, pk):
    """Onaylı çözümden yeni çalışma: çalışma (öğretmen, ders, atama, derslik...) kopyalanır, kısıt/nöbet/Cuma ayarları
    çözümün üretildiği andaki kayıttan (varsa) geri konur. Kaynak çalışma ve çözümü değişmez; kullanıcı yeni çalışmada
    kuralları değiştirip yeniden üretebilir."""
    from .services.calisma_kopyala import kopyala
    c = _calisma(pk)
    r = get_object_or_404(c.calistirmalar.exclude(kabul_cozum=""), pk=_int(request.POST.get("calistirma")))
    ad = request.POST.get("ad", "").strip() or f"{c.ad} · run_{r.no} çatalı"
    taban, n = ad, 1
    while Calisma.objects.filter(ad__iexact=ad).exists():
        n += 1
        ad = f"{taban} ({n})"
    with transaction.atomic():
        y = Calisma.objects.create(okul=c.okul, ad=ad, egitim_yili=c.egitim_yili, donem=c.donem)
        kopyala(c, y, {"ogretmenler", "dersler", "atamalar", "kisitlar", "ozel"})
        atlanan = KK.geri_koy(y, r.kural_kaydi) if r.kural_kaydi else None
        y.not_metni = f"{c.ad} · run_{r.no} çözümünden oluşturuldu"[:200]
        y.save()
    uyari = ("" if r.kural_kaydi else " Bu çözümün kural kaydı yok (kayıt öncesi üretim); kurallar kaynak çalışmanın güncel hâlidir.")
    if atlanan:
        uyari += " Yeni çalışmada bulunmayan öğretmenlerin nöbet görevleri atlandı: " + ", ".join(atlanan)
    messages.success(request, f"“{y.ad}” oluşturuldu; {'çözümün üretildiği kurallarla' if r.kural_kaydi else 'güncel kurallarla'}."
                              " Kuralları değiştirip yeniden üretebilirsiniz." + uyari)
    return redirect("timetablekopru:ana", y.pk)


@require_POST
def cozum_duzenle(request, pk):
    """Onaylı çözümün notunu/etiketini düzenler (çözüm dosyalarına dokunmaz)."""
    c = _calisma(pk)
    r = get_object_or_404(c.calistirmalar.exclude(kabul_cozum=""), pk=_int(request.POST.get("calistirma")))
    r.kabul_notu = request.POST.get("not_metni", "").strip()[:200]
    r.save(update_fields=["kabul_notu"])
    messages.success(request, f"run_{r.no} çözüm notu kaydedildi.")
    return redirect("timetablekopru:cozumler", pk)


@require_POST
def cozum_sil(request, pk):
    """Onaylı çözümü siler: klasörü proje içindeki kabul kökünden bekleme kökündeki `_silinen` klasörüne taşınır
    (geri alınabilir), üretimin onay kaydı kalkar. Uygulanmış çözüm silinemez; önce uygulama geri alınır."""
    import shutil
    from datetime import datetime

    from timetableprogram.timetable.sonuclar import calisma_koku, cikti_koku
    c = _calisma(pk)
    r = get_object_or_404(c.calistirmalar.exclude(kabul_cozum=""), pk=_int(request.POST.get("calistirma")))
    if hasattr(c, "uygulama") and c.uygulama.calistirma_id == r.pk:
        messages.error(request, "Uygulanmış çözüm silinemez; önce uygulamayı geri alın.")
        return redirect("timetablekopru:cozumler", pk)
    kok = r.kabul_cozum.split("/")[0]
    if UretimCalistirmasi.objects.filter(kabul_cozum__startswith=kok + "/").exclude(pk=r.pk).exists():
        messages.error(request, "Bu çözüm klasörünü başka bir üretim de kullanıyor; silinmedi.")
        return redirect("timetablekopru:cozumler", pk)
    kaynak = cikti_koku() / kok
    if kaynak.is_dir() and kaynak.resolve().parent == cikti_koku():
        hedef_kok = calisma_koku() / "_silinen"
        hedef_kok.mkdir(parents=True, exist_ok=True)
        hedef = hedef_kok / f"{kok}_{datetime.now():%Y%m%d_%H%M%S}"
        shutil.move(str(kaynak), str(hedef))
        yer = f" Klasör geri alınabilir şekilde {hedef} altına taşındı."
    else:
        yer = " Klasör bulunamadı; yalnız onay kaydı kaldırıldı."
    r.kabul_cozum, r.kabul_notu = "", ""
    r.save(update_fields=["kabul_cozum", "kabul_notu"])
    messages.success(request, f"run_{r.no} çözümü silindi.{yer}")
    return redirect("timetablekopru:cozumler", pk)


@require_POST
def uygula(request, pk):
    """Onaylanmış çözümü uygula (çalışmayı kilitler) ya da uygulamayı geri al."""
    from .services import uygulama as UG
    c = _calisma(pk)
    geri = redirect("timetablekopru:cozumler", pk)
    if request.POST.get("islem") == "geri_al":
        UG.geri_al(c)
        messages.success(request, "Uygulama geri alındı; çalışma yeniden düzenlenebilir (Taslak).")
        return geri
    r = get_object_or_404(c.calistirmalar, pk=_int(request.POST.get("calistirma")))
    try:
        UG.uygula(c, r, request.POST.get("not_metni", ""))
    except UG.UygulamaHatasi as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"run_{r.no} çözümü uygulandı. Çalışma kilitlendi; aynı dönemdeki önceki uygulama pasife alındı.")
    return geri


# ============================================================ 3.2 Öğretmenler

def ogretmenler(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _ogretmen_post(request, c)
    q = request.GET.get("q", "").strip()
    brans = request.GET.get("brans", "")
    yuk = D.ogretmen_yukleri(c)
    liste = _sirala(c.ogretmenler.all())
    tum_branslar = sorted({o.brans for o in liste if o.brans}, key=tr_sira)
    if q:
        liste = [o for o in liste if q.lower() in (o.ad + " " + o.brans).lower()]
    if brans:
        liste = [o for o in liste if o.brans == brans]
    for o in liste:
        o.yuk = yuk.get(o.id, 0)
    sec = c.ogretmenler.filter(pk=_int(request.GET.get("sec"))).first() or (liste[0] if liste else None)
    yetkiler = []
    if sec:
        yetkiler = list(sec.yetkiler.select_related("ders").order_by("-isaretli", "tur", "ders__ad"))
        atanan_dersler = set(sec.atamalar.values_list("ders_id", flat=True))
        for y in yetkiler:
            y.atanmis = y.ders_id in atanan_dersler
    kaynaklar = sorted({y.karar for y in yetkiler if y.kaynak == "ttk"})
    eklenebilir = c.dersler.exclude(yetkiler__ogretmen=sec).order_by("ad") if sec else []
    return render(request, "timetablekopru/ogretmenler.html", _ctx(
        c, liste=liste, sec=sec, yetkiler=yetkiler, q=q, brans=brans, tum_branslar=tum_branslar,
        gorevler=CalismaOgretmen.GOREVLER, ttk_kaynak=kaynaklar[0].split(" · ")[0] if kaynaklar else "",
        eklenebilir=eklenebilir, gercek_derslikler=c.derslikler.filter(sanal=False),
        brans_odalari=brans_derslikleri(c).get(_buyuk(sec.brans), []) if sec else []))


def _ogretmen_post(request, c):
    from .services.okul import yetkileri_yenile
    p = request.POST
    islem = p.get("islem")
    if islem == "personel":
        rapor = _personel_al(c, request)
        if rapor:
            messages.success(request, "\n".join(rapor))
        return redirect("timetablekopru:ogretmenler", c.pk)
    if islem == "ekle":
        ad = p.get("ad", "").strip().upper()
        if not ad:
            messages.error(request, "Ad soyad gerekli.")
            return redirect("timetablekopru:ogretmenler", c.pk)
        try:
            o = CalismaOgretmen.objects.create(calisma=c, ad=ad, brans=p.get("brans", "").strip())
        except IntegrityError:
            messages.error(request, f"{ad} zaten var.")
            return redirect("timetablekopru:ogretmenler", c.pk)
        yetkileri_yenile(c, o)
        return redirect(reverse("timetablekopru:ogretmenler", args=[c.pk]) + f"?sec={o.pk}")
    o = get_object_or_404(CalismaOgretmen, calisma=c, pk=_int(p.get("ogretmen")))
    sonra = reverse("timetablekopru:ogretmenler", args=[c.pk]) + f"?sec={o.pk}"
    if islem == "sil":
        if o.atamalar.exists():
            messages.error(request, f"{o.ad} için {o.atamalar.count()} ders ataması var; önce atamaları kaldırın.")
            return redirect(sonra)
        o.delete()
        messages.success(request, f"{o.ad} silindi.")
        return redirect("timetablekopru:ogretmenler", c.pk)
    if islem == "yetki_ekle":
        d = get_object_or_404(CalismaDers, calisma=c, pk=_int(p.get("ders")))
        OgretmenDersYetkisi.objects.get_or_create(ogretmen=o, ders=d, defaults={"tur": p.get("tur", "ek"),
                                                                                 "kaynak": "elle", "karar": "Elle eklendi"})
        return redirect(sonra)
    if islem == "ttk_yenile":
        messages.success(request, yetkileri_yenile(c, o))
        return redirect(sonra)
    # kaydet
    yeni_ad = p.get("ad", o.ad).strip().upper() or o.ad
    if yeni_ad != o.ad and c.ogretmenler.filter(ad=yeni_ad).exists():
        messages.error(request, f"{yeni_ad} adında başka öğretmen var.")
        return redirect(sonra)
    eski_ad = o.ad
    o.ad = yeni_ad
    o.kisa_ad = p.get("kisa_ad", "").strip()[:30]
    if p.get("gorev") in dict(CalismaOgretmen.GOREVLER):
        o.gorev = p["gorev"]
    o.maks_saat = _int(p.get("maks_saat"), o.maks_saat)
    o.sut_izni = bool(p.get("sut_izni"))
    o.nobet_muaf = bool(p.get("nobet_muaf"))
    brans_degisti = o.brans != p.get("brans", o.brans).strip()
    o.brans = p.get("brans", o.brans).strip()[:100]
    if "derslik" in p:
        o.derslik = c.derslikler.filter(sanal=False, pk=_int(p.get("derslik"))).first()
    o.save()
    if eski_ad != o.ad:
        _ad_degisti(c, eski_ad, o.ad)
    isaretli = set(map(int, p.getlist("yetki")))
    for y in (o.yetkiler.all() if ttk_aktif() else []):
        if (y.id in isaretli) != y.isaretli:
            y.isaretli = y.id in isaretli
            y.save(update_fields=["isaretli"])
    if brans_degisti:
        yetkileri_yenile(c, o)
    c.dokun()
    messages.success(request, f"{o.ad} kaydedildi.")
    return redirect(sonra)


def _ad_degisti(c: Calisma, eski: str, yeni: str) -> None:
    """Kısıt/nöbet ayarlarındaki ad geçen yerleri günceller."""
    for k in c.kisitlar.all():
        s = json.dumps(k.kapsam, ensure_ascii=False)
        if eski in s:
            k.kapsam = json.loads(s.replace(json.dumps(eski, ensure_ascii=False), json.dumps(yeni, ensure_ascii=False)))
            k.save(update_fields=["kapsam"])
    na = getattr(c, "nobet_ayari", None)
    if na:
        for alan in ("yasak_gunler", "istisnalar"):
            d = getattr(na, alan) or {}
            if eski in d:
                d[yeni] = d.pop(eski)
                setattr(na, alan, d)
        na.save()


# ============================================================ 3.3 Okul Dersleri

def dersler(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _ders_post(request, c)
    duzeyler = sorted(set(c.subeler.values_list("duzey", flat=True))) or [9, 10, 11, 12]
    duzey = _int(request.GET.get("duzey"))
    liste = list(c.dersler.prefetch_related("duzeyler").select_related("derslik"))
    for d in liste:
        dz = {z.duzey: z for z in d.duzeyler.all()}
        d.hucreler = [(z, dz.get(z)) for z in duzeyler]
        bloklar = Counter(z.blok_yapisi for z in dz.values() if z.haftalik_saat)
        d.blok = bloklar.most_common(1)[0][0] if bloklar else ""
        d.atama_sayisi = d.atamalar.count()
    if duzey:
        liste = [d for d in liste if any(z and z.haftalik_saat for k, z in d.hucreler if k == duzey)]
    liste.sort(key=lambda d: (d.tur == "secmeli", tr_sira(d.ad)))
    return render(request, "timetablekopru/dersler.html", _ctx(
        c, liste=liste, duzeyler=duzeyler, duzey=duzey, turler=CalismaDers.TURLER,
        derslikler=c.derslikler.all(), duzenle=_int(request.GET.get("duzenle"))))


def _ders_post(request, c):
    from .services.timetable_ice import duzey_saatlerini_hesapla
    p = request.POST
    islem = p.get("islem")
    geri = reverse("timetablekopru:dersler", args=[c.pk]) + (f"?duzey={p['duzey']}" if p.get("duzey") else "")
    if islem == "hesapla":
        n = duzey_saatlerini_hesapla(c, ustune_yaz=bool(p.get("ustune_yaz")))
        messages.success(request, f"{n} ders-düzey saati mevcut atamalardan hesaplandı.")
        return redirect(geri)
    if islem == "ekle":
        ad = p.get("ad", "").strip().upper()
        if not ad:
            return redirect(geri)
        from .services.timetable_ice import ders_turu
        d, yeni = CalismaDers.objects.get_or_create(calisma=c, ad=ad, defaults={"tur": ders_turu(ad)})
        if not yeni:
            messages.warning(request, f"{ad} zaten var.")
        return redirect(reverse("timetablekopru:dersler", args=[c.pk]) + f"?duzenle={d.pk}#d{d.pk}")
    d = get_object_or_404(CalismaDers, calisma=c, pk=_int(p.get("ders")))
    if islem == "sil":
        if d.atamalar.exists():
            messages.error(request, f"{d.ad} için {d.atamalar.count()} atama var; önce kaldırın.")
        else:
            d.delete()
        return redirect(geri)
    d.kisa_ad = p.get("kisa_ad", "").strip()[:30]
    if p.get("tur") in dict(CalismaDers.TURLER):
        d.tur = p["tur"]
    d.derslik = c.derslikler.filter(pk=_int(p.get("derslik"))).first()
    d.ortak = bool(p.get("ortak"))
    d.save()
    hatali = []
    for z in sorted(set(c.subeler.values_list("duzey", flat=True))) or [9, 10, 11, 12]:
        saat = _int(p.get(f"saat_{z}"), 0) or 0
        blok = p.get(f"blok_{z}", "").replace(" ", "")
        if saat and (not parcalar(blok) or sum(parcalar(blok)) != saat):
            if blok:
                hatali.append(f"{z}. sınıf: '{blok}' toplamı {saat} değil")
            blok = varsayilan_blok(saat)
        if saat:
            DersDuzeySaati.objects.update_or_create(ders=d, duzey=z, defaults={"haftalik_saat": saat, "blok_yapisi": blok})
        else:
            DersDuzeySaati.objects.filter(ders=d, duzey=z).delete()
    if p.get("bloklari_uygula"):
        n = 0
        for a in d.atamalar.select_related("sube"):
            z = d.duzeyler.filter(duzey=a.sube.duzey).first() if a.sube else None
            if z and z.haftalik_saat == a.saat and a.blok_yapisi != z.blok_yapisi:
                a.blok_yapisi = z.blok_yapisi
                a.save(update_fields=["blok_yapisi"])
                n += 1
        messages.info(request, f"{n} atamanın blok yapısı güncellendi.")
    c.dokun()
    if hatali:
        messages.warning(request, "Blok yapısı saatle uyuşmadı, önerilen kullanıldı: " + "; ".join(hatali))
    else:
        messages.success(request, f"{d.ad} kaydedildi.")
    return redirect(geri)


# ============================================================ 3.4 Öğretmene Ders Atama

def atama_ogretmen(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _atama_post(request, c, "ogretmen")
    yuk = D.ogretmen_yukleri(c)
    liste = _sirala(c.ogretmenler.all())
    q = request.GET.get("q", "").strip()
    if q:
        liste = [o for o in liste if q.lower() in (o.ad + " " + o.brans).lower()]
    for o in liste:
        o.yuk = yuk.get(o.id, 0)
        o.durum = "asim" if o.yuk > o.maks_saat else ("dusuk" if o.yuk < min(15, o.maks_saat) else "")
    sec = c.ogretmenler.filter(pk=_int(request.GET.get("ogretmen"))).first() or (liste[0] if liste else None)
    satirlar, dersler, subeler_json = [], [], {}
    if sec:
        sec.yuk = yuk.get(sec.id, 0)
        sec.yuzde = min(100, round(100 * sec.yuk / sec.maks_saat)) if sec.maks_saat else 0
        atamalar = list(sec.atamalar.select_related("ders", "sube").order_by("ders__ad", "sube__duzey", "sube__ad"))
        gruplu: dict[tuple, list] = defaultdict(list)
        for a in atamalar:
            gruplu[(a.ders_id, a.blok_yapisi or "")].append(a)
        ttk = {y.ders_id: y for y in sec.yetkiler.all()}
        liste_tum = _sirala(c.ogretmenler.all())
        yetkili = defaultdict(set)
        for oid, did in OgretmenDersYetkisi.objects.filter(ogretmen__calisma=c, isaretli=True).values_list("ogretmen_id", "ders_id"):
            yetkili[oid].add(did)
        for (_, blok), lst in gruplu.items():
            y = ttk.get(lst[0].ders_id)
            satirlar.append({"ders": lst[0].ders, "atamalar": lst, "blok": blok or "+".join(map(str, lst[0].parcalar)),
                             "toplam": sum(a.saat for a in lst),
                             "ttk_disi": ttk_aktif() and (not y or y.kaynak == "atama" or not y.isaretli)})
        if ttk_aktif():
            dersler = [y.ders for y in sec.yetkiler.filter(isaretli=True).select_related("ders").order_by("ders__ad")]
        else:   # TTK kapalı: tüm dersler; öğretmenin hâlihazırda okuttukları başta
            okuttugu = {a.ders_id for a in atamalar}
            dersler = sorted(c.dersler.all(), key=lambda d: (d.id not in okuttugu, tr_sira(d.ad)))
        # ders -> seçilebilir şubeler: boş / başka öğretmende (taşınabilir) / ortak derste ikinci öğretmen
        gerekli = D.gerekli_saatler(c)
        atanmis = defaultdict(set)
        for did, sid, oid in c.atamalar.filter(sube__isnull=False).values_list("ders_id", "sube_id", "ogretmen_id"):
            atanmis[(did, sid)].add(oid)
        adlar = {o.id: o.ad for o in c.ogretmenler.all()}
        for a in atamalar:   # ortak derste şubeyi paylaşan diğer öğretmenler (tabloda "+ AYŞE")
            a.ortaklar = ", ".join(sorted(adlar[i] for i in atanmis.get((a.ders_id, a.sube_id), ()) if i != sec.id)) if a.sube_id else ""
        tum_subeler = list(c.subeler.all())
        for d in dersler:
            subeler = []
            for s in tum_subeler:
                kim = atanmis.get((d.id, s.id), set())
                saat = gerekli.get((d.id, s.duzey), (0, ""))
                if sec.id in kim or not (saat[0] or d.tur != "zorunlu"):
                    continue
                durum = "bos" if not kim else ("ortak" if d.ortak else "baska")
                subeler.append({"id": s.id, "ad": s.ad, "saat": saat[0], "blok": saat[1], "durum": durum,
                                "kim": ", ".join(sorted(adlar[i] for i in kim))})
            if ttk_aktif():
                adaylar = [o for o in liste_tum if d.id in yetkili.get(o.id, ())]
            else:
                adaylar = liste_tum
            subeler_json[d.id] = {"subeler": subeler, "adaylar": [
                {"ad": o.ad, "yuk": yuk.get(o.id, 0), "maks": o.maks_saat, "ben": o.id == sec.id} for o in adaylar]}
    return render(request, "timetablekopru/atama_ogretmen.html", _ctx(
        c, liste=liste, sec=sec, satirlar=satirlar, dersler=dersler, q=q, atanmamis=D.atanmamis_dersler(c),
        subeler_json=json.dumps(subeler_json, ensure_ascii=False)))


def _atama_post(request, c, kaynak_ekran):
    from .services.okul import yetkileri_yenile
    p = request.POST
    islem = p.get("islem")
    if kaynak_ekran == "ogretmen":
        geri = reverse("timetablekopru:atama_ogretmen", args=[c.pk]) + f"?ogretmen={p.get('ogretmen', '')}"
    else:
        geri = reverse("timetablekopru:atama_sube", args=[c.pk]) + f"?duzey={p.get('duzey', '')}&hucre={p.get('hucre', '')}"
    if islem == "sil":
        idler = [int(x) for x in p.getlist("atama") if x.isdigit()]
        silinecek = list(c.atamalar.filter(pk__in=idler).select_related("ogretmen", "ders", "sube"))
        ogretmenler = {a.ogretmen for a in silinecek}
        havuza = [a for a in silinecek if a.sube_id]
        for a in havuza:   # öğretmensiz kalan ders havuza düşer; başka öğretmene atanabilir
            AtanmamisDers.objects.create(calisma=c, ders=a.ders, sube=a.sube, saat=a.saat, blok_yapisi=a.blok_yapisi,
                                         derslik=a.derslik, onceki_ogretmen=a.ogretmen.ad)
        c.atamalar.filter(pk__in=[a.pk for a in silinecek]).delete()
        for o in ogretmenler:   # yalnız atamadan gelen (TTK dışı) yetkiler atama kalmayınca düşsün
            yetkileri_yenile(c, o)
        messages.success(request, "Kaldırıldı: " + ", ".join(
            f"{a.ogretmen.ad} · {a.ders.ad} · {a.sube.ad if a.sube else 'yer tutucu'}" for a in silinecek)
            + (". Ders(ler) 'Öğretmeni atanmamış dersler' tablosuna alındı; başka öğretmene atanabilir."
               if havuza else "."))
        c.dokun()
        return redirect(geri)
    if islem == "ekle":
        o = get_object_or_404(CalismaOgretmen, calisma=c, pk=_int(p.get("ogretmen")))
        d = get_object_or_404(CalismaDers, calisma=c, pk=_int(p.get("ders")))
        subeler = list(c.subeler.filter(pk__in=[int(x) for x in p.getlist("sube") if x.isdigit()]))
        tasi = {int(x) for x in p.getlist("tasi") if x.isdigit()}   # başka öğretmende olup bu öğretmene alınacak şubeler
        subeler += [x for x in c.subeler.filter(pk__in=tasi) if x not in subeler]
        if not subeler:
            messages.error(request, "Şube seçin.")
            return redirect(geri)
        gerekli = D.gerekli_saatler(c)
        eklenen, hatalar, tasinan = [], [], []
        for s in subeler:
            mevcut = c.atamalar.filter(ders=d, sube=s).exclude(ogretmen=o)
            if mevcut.exists() and not d.ortak:
                if s.pk not in tasi:
                    hatalar.append(f"{s.ad}: {d.ad} zaten {mevcut.first().ogretmen.ad} öğretmeninde")
                    continue
                eski = mevcut.first()   # taşıma: saat, blok ve derslik korunur; eski öğretmenin ataması kalkar
                eski_ogretmenler = [a.ogretmen for a in mevcut]
                try:
                    with transaction.atomic():
                        yeni_saat = _int(p.get("saat")) or eski.saat
                        yeni_blok = p.get("blok", "").replace(" ", "") or eski.blok_yapisi
                        if sum(parcalar(yeni_blok)) != yeni_saat:
                            yeni_blok = varsayilan_blok(yeni_saat)
                        derslik = eski.derslik
                        mevcut.delete()
                        DersAtama.objects.create(calisma=c, ogretmen=o, ders=d, sube=s, saat=yeni_saat,
                                                 blok_yapisi=yeni_blok, derslik=derslik)
                except IntegrityError:
                    hatalar.append(f"{s.ad}: taşıma yapılamadı")
                    continue
                for eo in eski_ogretmenler:
                    yetkileri_yenile(c, eo)
                tasinan.append(f"{s.ad} ({', '.join(x.ad for x in eski_ogretmenler)} → {o.ad})")
                continue
            saat = _int(p.get("saat")) or gerekli.get((d.id, s.duzey), (0, ""))[0]
            if not saat:
                hatalar.append(f"{s.ad}: {d.ad} için {s.duzey}. sınıf saati tanımsız (Okul Dersleri)")
                continue
            blok = p.get("blok", "").replace(" ", "") or gerekli.get((d.id, s.duzey), (0, ""))[1]
            if sum(parcalar(blok)) != saat:
                blok = varsayilan_blok(saat)
            try:
                DersAtama.objects.create(calisma=c, ogretmen=o, ders=d, sube=s, saat=saat, blok_yapisi=blok)
                c.atanmamislar.filter(ders=d, sube=s).delete()
                eklenen.append(s.ad)
            except IntegrityError:
                hatalar.append(f"{s.ad}: bu atama zaten var")
        if not o.yetkiler.filter(ders=d).exists():
            yetkileri_yenile(c, o)
        if eklenen:
            messages.success(request, f"{o.ad}: {d.ad} → {', '.join(eklenen)}")
        if tasinan:
            messages.success(request, f"{d.ad} başka öğretmenden alındı: " + "; ".join(tasinan))
        if hatalar:
            messages.error(request, "\n".join(hatalar))
        c.dokun()
        return redirect(geri)
    if islem == "havuz_ata":
        o = get_object_or_404(CalismaOgretmen, calisma=c, pk=_int(p.get("atanacak")))
        h = c.atanmamislar.filter(pk=_int(p.get("havuz"))).select_related("ders", "sube").first()
        if h:
            d, s, saat, blok, derslik = h.ders, h.sube, h.saat, h.blok_yapisi, h.derslik
        else:   # ataması olmayan zorunlu ders
            d = get_object_or_404(CalismaDers, calisma=c, pk=_int(p.get("ders")))
            s = get_object_or_404(Sube, calisma=c, pk=_int(p.get("sube")))
            saat, blok = D.gerekli_saatler(c).get((d.id, s.duzey), (0, ""))
            derslik = None
        if not saat:
            messages.error(request, f"{s.ad}: {d.ad} için saat tanımsız (Okul Dersleri).")
            return redirect(geri + "#atanmamis")
        if sum(parcalar(blok)) != saat:
            blok = varsayilan_blok(saat)
        if c.atamalar.filter(ders=d, sube=s).exclude(ogretmen=o).exists() and not d.ortak:
            messages.error(request, f"{s.ad}: {d.ad} başka öğretmene atanmış.")
            return redirect(geri + "#atanmamis")
        try:
            DersAtama.objects.create(calisma=c, ogretmen=o, ders=d, sube=s, saat=saat, blok_yapisi=blok, derslik=derslik)
        except IntegrityError:
            messages.error(request, f"{o.ad} zaten {s.ad} {d.ad} dersine atanmış.")
            return redirect(geri + "#atanmamis")
        if h:
            h.delete()
        if not o.yetkiler.filter(ders=d).exists():
            yetkileri_yenile(c, o)
        c.dokun()
        messages.success(request, f"{d.ad} · {s.ad} ({saat} saat) → {o.ad}")
        return redirect(geri + "#atanmamis")
    if islem == "havuz_sil":
        h = get_object_or_404(AtanmamisDers, calisma=c, pk=_int(p.get("havuz")))
        h.delete()
        c.dokun()
        messages.success(request, f"{h.ders.ad} · {h.sube.ad} öğretmensiz dersler listesinden çıkarıldı (programa girmez).")
        return redirect(geri + "#atanmamis")
    if islem == "kopyala":
        return _gecen_yildan(request, c, geri)
    return HttpResponseBadRequest("Bilinmeyen işlem")


def _gecen_yildan(request, c, geri):
    """Kaynak çalışmanın atamalarını, bu çalışmada boş olan şube-ders hücrelerine kopyalar."""
    k = c.kaynak_calisma or Calisma.objects.exclude(pk=c.pk).filter(atamalar__isnull=False).distinct().first()
    if not k:
        messages.error(request, "Kopyalanacak önceki çalışma yok.")
        return redirect(geri)
    ogr = {o.ad: o for o in c.ogretmenler.all()}
    ders = {d.ad: d for d in c.dersler.all()}
    sube = {s.ad: s for s in c.subeler.all()}
    dolu = set(c.atamalar.values_list("ders__ad", "sube__ad"))
    n, atlanan = 0, 0
    for a in k.atamalar.select_related("ogretmen", "ders", "sube"):
        if not a.sube or (a.ders.ad, a.sube.ad) in dolu:
            continue
        if a.ogretmen.ad not in ogr or a.ders.ad not in ders or a.sube.ad not in sube:
            atlanan += 1
            continue
        DersAtama.objects.get_or_create(calisma=c, ogretmen=ogr[a.ogretmen.ad], ders=ders[a.ders.ad],
                                        sube=sube[a.sube.ad], defaults={"saat": a.saat, "blok_yapisi": a.blok_yapisi})
        n += 1
    messages.success(request, f"'{k.ad}' çalışmasından {n} atama boş hücrelere kopyalandı"
                     + (f"; {atlanan} atama (öğretmen/ders/şube bu çalışmada yok) atlandı." if atlanan else "."))
    return redirect(geri)


# ============================================================ 3.5 Sınıf/Şube Ders Atama

def atama_sube(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _atama_post(request, c, "sube")
    duzeyler = sorted(set(c.subeler.values_list("duzey", flat=True)))
    duzey = _int(request.GET.get("duzey")) or (duzeyler[0] if duzeyler else 9)
    subeler = list(c.subeler.filter(duzey=duzey))
    gerekli = D.gerekli_saatler(c)
    hucreler = D.hucreler(c)
    dersler = [d for d in c.dersler.order_by("tur", "ad")
               if (d.id, duzey) in gerekli or any((s.id, d.id) in hucreler for s in subeler)]
    dersler.sort(key=lambda d: (d.tur != "zorunlu", tr_sira(d.ad)))
    vurgu = _int(request.GET.get("vurgu"))
    ttk_disi = set(OgretmenDersYetkisi.objects.filter(ogretmen__calisma=c).filter(Q(kaynak="atama") | Q(isaretli=False))
                   .values_list("ogretmen_id", "ders_id")) if ttk_aktif() else set()
    satirlar = []
    for s in subeler:
        hucre = []
        for d in dersler:
            lst = hucreler.get((s.id, d.id), [])
            gerek = gerekli.get((d.id, duzey), (0, ""))[0]
            hucre.append({"ders": d, "atamalar": lst, "gerek": gerek, "anahtar": f"{s.id}-{d.id}",
                          "bos": not lst and gerek and d.tur == "zorunlu",
                          "ttk": any((a.ogretmen_id, d.id) in ttk_disi for a in lst),
                          "vurgu": any(a.ogretmen_id == vurgu for a in lst)})
        satirlar.append({"sube": s, "hucreler": hucre})
    bos = D.bos_hucreler(c)
    secili = None
    anahtar = request.GET.get("hucre", "")
    if "-" in anahtar:
        sid, did = (_int(x) for x in anahtar.split("-", 1))
        s = c.subeler.filter(pk=sid).first()
        d = c.dersler.filter(pk=did).first()
        if s and d:
            yuk = D.ogretmen_yukleri(c)
            saat = gerekli.get((d.id, s.duzey), (0, ""))[0]
            mevcut = hucreler.get((s.id, d.id), [])
            adaylar = []
            if ttk_aktif():
                kaynak = [(y.ogretmen, y.get_tur_display()) for y in
                          OgretmenDersYetkisi.objects.filter(ders=d, isaretli=True, ogretmen__calisma=c).select_related("ogretmen")]
            else:   # TTK kapalı: tüm öğretmenler; bu dersi başka şubede okutanlar "Asıl" sayılıp başa gelir
                okutan = set(c.atamalar.filter(ders=d).values_list("ogretmen_id", flat=True))
                kaynak = [(o, "Asıl" if o.id in okutan else "") for o in c.ogretmenler.all()]
            for o, tur in kaynak:
                if any(a.ogretmen_id == o.id for a in mevcut):
                    continue
                kalan = o.maks_saat - yuk.get(o.id, 0)
                adaylar.append({"o": o, "yuk": yuk.get(o.id, 0), "uygun": kalan >= (saat or 1), "tur": tur})
            adaylar.sort(key=lambda x: (not x["uygun"], x["tur"] != "Asıl", x["yuk"], tr_sira(x["o"].ad)))
            secili = {"sube": s, "ders": d, "saat": saat, "mevcut": mevcut, "adaylar": adaylar, "anahtar": anahtar}
    return render(request, "timetablekopru/atama_sube.html", _ctx(
        c, duzeyler=duzeyler, duzey=duzey, dersler=dersler, satirlar=satirlar, bos_sayisi=len(bos),
        bos_bu=[b for b in bos if b[0].duzey == duzey], secili=secili, kaynak=c.kaynak_calisma))


# ============================================================ 3.6 Kısıtlar

def kisitlar(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _kisit_post(request, c)
    kategori = request.GET.get("kategori", "ogretmen")
    # Öğretmen "uygun olmadığı zamanlar" satırları listede gösterilmez: sağdaki ızgara + öğretmen seçimi yeterli
    liste = list(c.kisitlar.filter(kategori=kategori).exclude(tur="ogretmen_uygun_degil").order_by("tur", "id"))
    sira = list(KATALOG)
    liste.sort(key=lambda k: (sira.index(k.tur) if k.tur in sira else 99,
                              tr_sira(str(k.kapsam.get("ogretmen") or k.kapsam.get("sube") or ""))))
    for k in liste:
        k.ad = KATALOG[k.tur].ad if k.tur in KATALOG else k.tur
        k.ozet = kapsam_ozeti(k.tur, k.kapsam, c.gunler)
        k.fet = KATALOG[k.tur].fet if k.tur in KATALOG else ""
    # Cuma namazı: Kısıtlar ekranında ayrı satır (Özel Ayarlar'dan yönetilir)
    ca = getattr(c, "cuma_ayari", None)
    cuma = None
    if kategori == "ogretmen" and ca:
        cuma = {"aktif": ca.aktif, "ozet": f"{ca.personel.count()} personel · {ca.gun} "
                + ", ".join(f"{s}." for s in ca.kapali_saatler) + " ders kapalı"}
    sayilar = Counter(c.kisitlar.exclude(tur="ogretmen_uygun_degil").values_list("kategori", flat=True))
    duzenle = c.kisitlar.filter(pk=_int(request.GET.get("duzenle"))).first()
    yeni_tur = request.GET.get("yeni", "")
    panel = _kisit_paneli(request, c, duzenle, yeni_tur, kategori)
    return render(request, "timetablekopru/kisitlar.html", _ctx(
        c, liste=liste, kategori=kategori, kategoriler=Kisit.KATEGORILER, sayilar=sayilar, duzenle=duzenle,
        panel=panel, cuma=cuma, katalog=[k for k in KATALOG.values() if k.kategori == kategori], yeni_tur=yeni_tur))


def _kisit_paneli(request, c, k, yeni_tur, kategori) -> dict | None:
    """Sağ düzenleme paneli: 'uygun olmadığı zamanlar' için gün × saat ızgarası + kapasite kontrolü."""
    tur = k.tur if k else yeni_tur
    if not tur and kategori == "ogretmen":
        tur = "ogretmen_uygun_degil"
        k = None
    if tur not in KATALOG:
        return None
    panel = {"tur": tur, "ad": KATALOG[tur].ad, "k": k, "yalniz_100": KATALOG[tur].yalniz_100,
             "kapsam_json": json.dumps(k.kapsam if k else {}, ensure_ascii=False, indent=1)}
    if tur in FORM_ALANLARI:
        panel["form"] = _kisit_formu(c, tur, k.kapsam if k else varsayilan_kapsam(tur))
    if tur in ("ogretmen_uygun_degil", "sube_uygun_degil", "derslik_uygun_degil"):
        alan = {"ogretmen_uygun_degil": "ogretmen", "sube_uygun_degil": "sube", "derslik_uygun_degil": "derslik"}[tur]
        secenekler = {"ogretmen": [o.ad for o in _sirala(c.ogretmenler.all())], "sube": [s.ad for s in c.subeler.all()],
                      "derslik": [r.ad for r in c.derslikler.all()]}[alan]
        kim = (k.kapsam.get(alan) if k else None) or request.GET.get(alan) or (secenekler[0] if secenekler else "")
        if not k and alan == "ogretmen":   # öğretmen başına tek satır: varsa onu düzenle
            k = c.kisitlar.filter(tur=tur, kapsam__ogretmen=kim).first()
            panel["k"] = k
        kapali = {g: set(map(int, s)) for g, s in ((k.kapsam.get("kapali") if k else {}) or {}).items()}
        kapali_say = {}
        if alan == "ogretmen":
            for x in c.kisitlar.filter(tur=tur):
                n = sum(len(v) for v in ((x.kapsam or {}).get("kapali") or {}).values())
                if n:
                    kapali_say[x.kapsam.get("ogretmen")] = n
        panel.update({"izgara": True, "alan": alan, "kim": kim,
                      "secenekler": [(x, kapali_say.get(x, 0)) for x in secenekler],
                      "satirlar": [(no, [(g, no in kapali.get(g, set())) for g in c.gunler]) for no in c.saat_nolari],
                      "tam_gun": [len(kapali.get(g, set())) >= len(c.saatler) for g in c.gunler]})
        if alan == "ogretmen" and kim:
            o = c.ogretmenler.filter(ad=kim).first()
            if o:
                panel["kapasite"] = D.kapasite(c, o, kapali)
                panel["agirliklar"] = ogretmene_uygulananlar(c.kisitlar.filter(kategori="ogretmen"), kim, c.gunler)
                ca = getattr(c, "cuma_ayari", None)
                if ca and ca.aktif and ca.personel.filter(pk=o.pk).exists():
                    panel["cuma_notu"] = f"Cuma namazı: {ca.gun} {', '.join(map(str, ca.kapali_saatler))}. saatler de kapalı olarak eklenir."
    return panel


def _kisit_formu(c, tur: str, kapsam: dict) -> list[dict]:
    """Form alanları + şablonda gösterilecek değerler. Listede olup çalışmada bulunmayan adlar 'yok' işaretli kalır."""
    yuk = D.ogretmen_yukleri(c)
    kaynaklar = {
        "ogretmen": [(o.ad, (f"{yuk.get(o.id, 0)} sa", o.brans)) for o in _sirala(c.ogretmenler.all())],
        "sube": [(s.ad, ("", "")) for s in c.subeler.all()],
    }
    out = []
    for a in FORM_ALANLARI[tur]:
        v = kapsam.get(a.anahtar)
        alan = {"a": a, "ad": f"k_{a.anahtar}", "ust": alan_siniri(a, len(c.gunler), len(c.saatler)), "deger": v}
        if a.tip in ("kimler", "liste", "istisna", "gun_istisna"):
            mevcut = kaynaklar[a.kaynak]
            adlar = {x for x, _ in mevcut}
            if a.tip in ("istisna", "gun_istisna"):
                secili = list((v or {}).keys())
            else:
                secili = [] if v in (None, "tumu") else ([v] if isinstance(v, str) else list(v))
            sec = set(secili)
            alan["secenekler"] = ([{"ad": x, "yuk": b[0], "brans": b[1], "secili": x in sec} for x, b in mevcut]
                                  + [{"ad": x, "yuk": "", "brans": "çalışmada yok", "secili": True, "yok": True}
                                     for x in dict.fromkeys(secili) if x not in adlar])
            alan["secili_sayi"] = len(sec)
            if a.tip == "kimler":
                alan["mod"] = "tumu" if v in (None, "tumu") else "secili"
            if a.tip == "istisna":
                alan["satirlar"] = list((v or {}).items())
            if a.tip == "gun_istisna":
                alan["satirlar"] = [(t, g) for t, gs in (v or {}).items() for g in gs]
                alan["gunler"] = c.gunler
        out.append(alan)
    return out


def _kisit_post(request, c):
    p = request.POST
    islem = p.get("islem")
    kategori = p.get("kategori", "ogretmen")
    geri = reverse("timetablekopru:kisitlar", args=[c.pk]) + f"?kategori={kategori}"
    if islem == "ac_kapa":
        k = get_object_or_404(Kisit, calisma=c, pk=_int(p.get("kisit")))
        k.aktif = not k.aktif
        k.save(update_fields=["aktif"])
        c.dokun()
        if request.headers.get("x-requested-with") == "fetch":
            return JsonResponse({"aktif": k.aktif})
        return redirect(geri)
    if islem == "sil":
        k = get_object_or_404(Kisit, calisma=c, pk=_int(p.get("kisit")))
        ad = KATALOG[k.tur].ad if k.tur in KATALOG else k.tur
        k.delete()
        c.dokun()
        messages.success(request, f"{ad} silindi.")
        return redirect(geri)
    tur = p.get("tur")
    if tur not in KATALOG:
        return HttpResponseBadRequest("Bilinmeyen kısıt türü")
    k = c.kisitlar.filter(pk=_int(p.get("kisit"))).first() or Kisit(calisma=c, tur=tur, kategori=KATALOG[tur].kategori)
    agirlik = 100.0 if KATALOG[tur].yalniz_100 else max(0.0, min(100.0, float(p.get("agirlik", k.agirlik) or 100)))
    if p.get("kapali_json") is not None and tur.endswith("uygun_degil"):
        alan = {"ogretmen_uygun_degil": "ogretmen", "sube_uygun_degil": "sube", "derslik_uygun_degil": "derslik"}[tur]
        kim = p.get(alan, "").strip()
        try:
            kapali = {g: sorted({int(x) for x in s}) for g, s in json.loads(p["kapali_json"]).items() if g in c.gunler and s}
        except (ValueError, TypeError, AttributeError):
            return HttpResponseBadRequest("Geçersiz ızgara verisi")
        if alan == "ogretmen" and not k.pk:
            k = c.kisitlar.filter(tur=tur, kapsam__ogretmen=kim).first() or k
        if not kapali:
            if k.pk:
                k.delete()
            messages.success(request, f"{kim}: kapalı saat kalmadı, kısıt kaldırıldı.")
            return redirect(geri + f"&yeni={tur}&{alan}={kim}")
        k.kapsam = {alan: kim, "kapali": kapali}
    elif tur in FORM_ALANLARI and p.get("form_modu"):
        kapsam, hatalar = kapsam_formdan(tur, p, k.kapsam if k.pk else varsayilan_kapsam(tur),
                                         len(c.gunler), len(c.saatler), c.gunler)
        if hatalar:
            messages.error(request, "\n".join(hatalar))
            return redirect(geri + (f"&duzenle={k.pk}" if k.pk else f"&yeni={tur}"))
        k.kapsam = kapsam
    else:
        try:
            k.kapsam = json.loads(p.get("kapsam_json") or "{}")
        except ValueError as e:
            messages.error(request, f"Kapsam JSON hatası: {e}")
            return redirect(geri + (f"&duzenle={k.pk}" if k.pk else f"&yeni={tur}"))
    k.agirlik = agirlik
    k.aciklama = p.get("aciklama", k.aciklama)[:200]
    if not k.pk:
        k.aktif = True
    k.save()
    c.dokun()
    messages.success(request, f"{KATALOG[tur].ad} kaydedildi.")
    return redirect(geri + f"&duzenle={k.pk}")


# ============================================================ 3.7 Özel Ayarlar

def ozel(request, pk):
    c = _calisma(pk)
    na, _ = NobetAyari.objects.get_or_create(calisma=c)
    ca, _ = CumaNamaziAyari.objects.get_or_create(calisma=c, defaults={"kapali_saatler": [5, 6]})
    if request.method == "POST":
        return _ozel_post(request, c, na, ca)
    ogretmenler_ = _sirala(c.ogretmenler.all())
    muaflar = [o for o in ogretmenler_ if not o.nobet_tutar]
    gidenler = set(ca.personel.values_list("id", flat=True))
    cakisma = _cuma_cakismalari(c, ca)
    erkekler = [o for o in ogretmenler_ if o.cinsiyet == "E" or o.id in gidenler]
    for o in erkekler:
        o.gider = o.id in gidenler
        o.cakisma = (cakisma or {}).get(o.ad)
    nobetciler = list(c.nobet_gorevleri.select_related("ogretmen"))
    gunluk = defaultdict(list)
    for n in nobetciler:
        gunluk[n.gun].append(n)
    saat_secenekleri = [[i, i + 1] for i in c.saat_nolari[:-1]]
    ng = _nobet_gun_matrisi(c, na, ca)
    from .services import sihirbaz as SH
    from .services import tekil as T
    tekil = T.analiz(c)
    tekil_ozet = T.ozet(tekil)
    kaynaklar = NY.kaynaklar(c)
    sim_calisiyor = next((r for r in [U.calisan(c)] if r and r.parametreler.get("nobetsiz")), None)
    from .services.nobet import ortak_paylar
    ortak_pay = ortak_paylar(c) if na.aktif and nobetciler else {}
    return render(request, "timetablekopru/ozel.html", _ctx(
        c, na=na, ca=ca, muaflar=muaflar, tablo=D.nobet_gun_tablosu(c), erkekler=erkekler,
        tum_ogretmenler=ogretmenler_, digerleri=[o for o in ogretmenler_ if o not in erkekler],
        gunluk=[(g, sorted(gunluk.get(g, []), key=lambda n: tr_sira(n.ogretmen.ad))) for g in c.gunler],
        saat_secenekleri=saat_secenekleri, cakisma_var=cakisma is not None,
        incelenen=D.incelenen(c), elle_muaf=[o for o in ogretmenler_ if o.nobet_tutar], ng=ng,
        yogunluk_kaynaklari=kaynaklar, sim=U.SIMULASYON, simulasyon_calisiyor=sim_calisiyor,
        tekil_riskli=[s for s in tekil if s.riskli or s.kayitli], tekil_diger=[s for s in tekil if not (s.riskli or s.kayitli)],
        tekil_ozet=tekil_ozet, tekil_esik=T.TAKILMA_ESIK,
        tekil_secenek=[(s.sube, t) for s in tekil if s.riskli for t in s.eslesmemis],
        ortak_pay=[(g, ortak_pay.get(g, 0)) for g in c.gunler] if any(ortak_pay.values()) else [],
        sh=SH.adimlar(c, na, ca, ng, tekil_ozet, kaynaklar, sim_calisiyor, ortak_pay)))


VARSAYILAN_NOBET_BRANSLARI = ["Beden Eğitimi", "Müzik"]


def _nobet_cizelgesi(c) -> list[dict]:
    """Haftalık nöbet çizelgesi (salt okunur): gün sırasıyla [{gun, gorevler: [NobetGorevi]}]."""
    gorevler = list(c.nobet_gorevleri.select_related("ogretmen"))
    return [{"gun": g, "gorevler": sorted((n for n in gorevler if n.gun == g), key=lambda n: tr_sira(n.ogretmen.ad))}
            for g in c.gunler]


def _nobet_satirlari(gunler: list[dict]) -> list[list]:
    """Gün sütunlarını satır satır hizalar (tablo): satır i, her günün i'inci nöbetçisi (yoksa None)."""
    en_cok = max((len(g["gorevler"]) for g in gunler), default=0)
    return [[g["gorevler"][i] if i < len(g["gorevler"]) else None for g in gunler] for i in range(en_cok)]


def program(request, pk, rid):
    """Haftalık program tablosu (sürükle-bırak, kilit, öğretmen serbest bırakma) ayrı sayfada."""
    c = _calisma(pk)
    r = get_object_or_404(UretimCalistirmasi, calisma=c, pk=rid)
    if request.method == "POST":
        return _iyilestirme_post(request, c, r, sayfa="program")
    if not r.secili_deneme:
        messages.info(request, "Önce Üretim ekranında bir denemeyi 'İçe al ve incele' ile alın.")
        return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={r.pk}")
    try:
        b = I.yukle(r)
    except Exception as e:  # noqa: BLE001
        messages.error(request, f"Program yüklenemedi: {e}")
        return redirect("timetablekopru:uretim", c.pk)
    gorunum = request.GET.get("gorunum", "ogretmen")
    hucreler = list(r.hucreler.all())
    if gorunum == "sube":
        adlar = sorted({h.sube for h in hucreler if h.sube}, key=lambda s: (D_duzey(s), s))
    else:
        gorunum = "ogretmen"
        adlar = sorted({t for h in hucreler for t in h.ogretmen_listesi}, key=tr_sira)
    oneriler = list(r.oneriler.filter(durum="oneri").exclude(tur="elle"))
    secili_oneri = next((o for o in oneriler if o.pk == _int(request.GET.get("oneri"))), None)
    ad = request.GET.get("ad") or (secili_oneri.degisiklik.get("ogretmen") if secili_oneri else None)
    if not ad:
        bosluklar = I.ogretmen_bosluklari(b.veri, b.yer, b.na, b.nargs[0])
        ad = max(bosluklar, key=bosluklar.get) if bosluklar and gorunum == "ogretmen" else (adlar[0] if adlar else "")
    otomatik = I.otomatik_isler(r)
    return render(request, "timetablekopru/program.html", _ctx(
        c, r=r, ozet=I.ozet(b), ayri_sayfa=True, program_sayfasi=True, gorunum=gorunum, adlar=adlar, ad=ad,
        tablo=_program_tablosu(c, b, hucreler, gorunum, ad, secili_oneri), secili_oneri=secili_oneri,
        kilitli_sayisi=sum(1 for h in hucreler if h.kilitli), toplam=len(hucreler),
        tum_ogretmenler=sorted({t for h in hucreler for t in h.ogretmen_listesi}, key=tr_sira),
        otomatik=otomatik, otomatik_suruyor=any(i["durum"] == "suruyor" for i in otomatik),
        yedekler=U.yedekler(r)[:10], cozum_sayisi=c.calistirmalar.exclude(kabul_cozum="").count(), **_nobet_baglami(c)))


def nobet_cizelgesi(request, pk, rid):
    """Haftalık nöbet çizelgesi (salt okunur) ayrı sayfada; iyileştirme araç menüsüyle birlikte."""
    c = _calisma(pk)
    r = get_object_or_404(UretimCalistirmasi, calisma=c, pk=rid)
    if request.method == "POST" and request.POST.get("islem") == "takas_uygula":
        try:
            messages.success(request, NT.uygula(r, request.POST.getlist("takas")))
        except (NT.TakasHatasi, RuntimeError) as e:
            messages.error(request, f"Nöbet günü takası uygulanmadı: {e}")
        return redirect("timetablekopru:nobet_cizelgesi", pk, rid)
    otomatik = I.otomatik_isler(r)
    try:
        ozet = I.ozet(I.yukle(r)) if r.secili_deneme else None
    except Exception:  # noqa: BLE001 — dosyalar yoksa özet şeridi gösterilmez
        ozet = None
    try:
        # Yayına alınmış (uygulanmış) çalışmada nöbet günü takas önerileri kapalıdır: program okulda yürürlükte
        takas = NT.hesapla(r) if r.secili_deneme and not hasattr(c, "uygulama") else None
    except Exception:  # noqa: BLE001 — dosyalar yoksa öneri gösterilmez
        takas = None
    return render(request, "timetablekopru/nobet_cizelgesi.html", _ctx(
        c, r=r, ozet=ozet, takas=takas, ayri_sayfa=True, nobet_sayfasi=True, otomatik=otomatik, otomatik_suruyor=any(i["durum"] == "suruyor" for i in otomatik),
        yedekler=U.yedekler(r)[:10], cozum_sayisi=c.calistirmalar.exclude(kabul_cozum="").count(), **_nobet_baglami(c)))


def _yayin_cozumu(c):
    """Güncel yayındaki program: uygulanmış (aktif) çalışmanın onaylı çözümü. Döner: (YukluCozum | None, neden)."""
    from timetableprogram.timetable import sonuclar as SN
    u = getattr(c, "uygulama", None)
    if not u or not u.aktif:
        return None, "Bu çalışmanın güncel yayında olan bir programı yok: önce çözümü “Uygula” ile yayına alın."
    cz = SN.cozum_getir(u.calistirma.kabul_cozum) if u.calistirma_id and u.calistirma.kabul_cozum else None
    if not cz:
        return None, "Uygulanan çözümün dosyaları bulunamadı."
    return SN.yukle(cz), ""


def _yazi_html(y, ad: str = "") -> str:
    """Yayındaki programın Haftalık Ders Programı (A4, renkli) yazısı: Tebliğ Yazıları raporuyla aynı şablon;
    ad boşsa tüm öğretmenler (dersi olmayanlar yazı almaz). Tarih, yayının kayıtlı yürürlük tarihidir."""
    from django.template.loader import render_to_string
    from timetableprogram.views import tebligat_baglami
    return render_to_string("timetableprogram/tebligat.html",
                            tebligat_baglami(y, y.cozum.kimlik, ad, renkli=True, arac=False))


def _sinif_yazi_html(y, ad: str = "") -> str:
    """Sınıf Programları (A4, renkli) yazısı: Sınıf Programları raporuyla aynı şablon; ad boşsa tüm sınıflar."""
    from django.template.loader import render_to_string
    from timetableprogram.views import tebligat_sinif_baglami
    return render_to_string("timetableprogram/tebligat_sinif.html",
                            tebligat_sinif_baglami(y, y.cozum.kimlik, ad, arac=False))


def whatsapp_gonder(request, pk):
    """Yayındaki programı öğretmen başına resim (PNG) olarak hazırlar; WhatsApp sohbeti elle açılır (otomatik gönderim yok)."""
    from timetableprogram.timetable import sonuclar as SN
    from .services import ogretmen_resim as OR
    c = _calisma(pk)
    if request.method == "POST" and request.POST.get("islem") == "telefon":
        n = 0
        for o in c.ogretmenler.all():
            ham = request.POST.get(f"tel_{o.pk}")
            if ham is None:
                continue
            yeni = OR.telefon_duzelt(ham) or ham.strip()[:20]
            if yeni != o.telefon:
                o.telefon = yeni
                o.save(update_fields=["telefon"])
                n += 1
        messages.success(request, f"{n} telefon güncellendi.")
        return redirect("timetablekopru:whatsapp_gonder", pk)
    y, neden = _yayin_cozumu(c)
    satirlar = []
    if y:
        kayit = {o.ad: o for o in c.ogretmenler.all()}
        for p in SN.tum_ogretmenler(y):
            if p.haftalik_saat <= 0:
                continue
            o = kayit.get(p.ad)
            satirlar.append({"p": p, "o": o, "nobet": p.nobet_metni,
                             "wa": OR.wa_baglantisi(o.telefon, f"Merhaba {p.ad}, {c.egitim_yili} haftalık ders programınız ektedir.") if o else "",
                             "gecersiz": bool(o and o.telefon and not OR.telefon_duzelt(o.telefon))})
    siniflar = []
    if y:
        from timetableprogram.okul_yonetim import OgretmenGorevleri
        kayit = {o.ad: o for o in c.ogretmenler.all()}
        for p in OgretmenGorevleri().isle(SN.tum_programlar(y, "sinif")):
            o = kayit.get(p.rehber_ogretmen) if p.rehber_ogretmen else None
            siniflar.append({"p": p, "rehber": p.rehber_ogretmen, "o": o,
                             "wa": OR.wa_baglantisi(o.telefon, f"Merhaba {p.rehber_ogretmen}, {p.ad} sınıfının haftalık ders programı ektedir.") if o else ""})
    # Tek liste: öğretmenin satırına rehber olduğu sınıfların programları eklenir (rehberlik dersinden gelen eşleşme)
    adlar = {x["p"].ad for x in satirlar}
    for x in satirlar:
        x["siniflar"] = [z for z in siniflar if z["rehber"] == x["p"].ad]
    sahipsiz = [z for z in siniflar if z["rehber"] not in adlar]      # rehberi yok ya da rehberin dersi yok
    return render(request, "whatsapp_gonder.html", _kabuk(
        c, "cozumler", satirlar=satirlar, neden=neden, telefonlu=sum(1 for x in satirlar if x["wa"]),
        siniflar=siniflar, sahipsiz=sahipsiz, rehberli=sum(1 for x in satirlar if x["siniflar"]),
        sinif_telefonlu=sum(1 for x in siniflar if x["wa"])))


def whatsapp_png(request, pk, oid):
    from timetableprogram.timetable import sonuclar as SN
    from .services import ogretmen_resim as OR
    c = _calisma(pk)
    y, neden = _yayin_cozumu(c)
    if not y:
        raise Http404(neden)
    o = get_object_or_404(c.ogretmenler, pk=oid)
    if o.ad not in y.veri.ogretmenler:
        raise Http404("Öğretmen yayındaki programda yok.")
    png = OR.yazi_png(_yazi_html(y, o.ad), [o.ad])[o.ad]
    yanit = HttpResponse(png, content_type="image/png")
    yanit["Content-Disposition"] = f'inline; filename="{OR.dosya_adi(o.ad)}.png"'
    return yanit


def whatsapp_zip(request, pk):
    """Yayındaki programda dersi olan tüm öğretmenlerin resimleri tek ZIP olarak."""
    from timetableprogram.timetable import sonuclar as SN
    from .services import ogretmen_resim as OR
    c = _calisma(pk)
    y, neden = _yayin_cozumu(c)
    if not y:
        raise Http404(neden)
    adlar = [p.ad for p in SN.tum_ogretmenler(y) if p.haftalik_saat > 0]
    yanit = HttpResponse(OR.zip_yap(OR.yazi_png(_yazi_html(y), adlar)), content_type="application/zip")
    yanit["Content-Disposition"] = 'attachment; filename="ogretmen_programlari.zip"'
    return yanit


def whatsapp_sinif_png(request, pk):
    """Yayındaki programdan tek sınıfın Sınıf Programları (A4, renkli) resmi: ?ad=<sınıf>."""
    from .services import ogretmen_resim as OR
    c = _calisma(pk)
    y, neden = _yayin_cozumu(c)
    if not y:
        raise Http404(neden)
    ad = request.GET.get("ad", "")
    if ad not in y.adlar("sinif"):
        raise Http404("Sınıf yayındaki programda yok.")
    png = OR.yazi_png(_sinif_yazi_html(y, ad), [ad])[ad]
    yanit = HttpResponse(png, content_type="image/png")
    yanit["Content-Disposition"] = f'inline; filename="{OR.dosya_adi(ad)}.png"'
    return yanit


def whatsapp_sinif_zip(request, pk):
    """Yayındaki programdaki tüm sınıfların resimleri tek ZIP olarak."""
    from .services import ogretmen_resim as OR
    c = _calisma(pk)
    y, neden = _yayin_cozumu(c)
    if not y:
        raise Http404(neden)
    adlar = list(y.adlar("sinif"))
    yanit = HttpResponse(OR.zip_yap(OR.yazi_png(_sinif_yazi_html(y), adlar)), content_type="application/zip")
    yanit["Content-Disposition"] = 'attachment; filename="sinif_programlari.zip"'
    return yanit


def _nobet_baglami(c) -> dict:
    """_nobet_cizelgesi.html için bağlam (iyileştirme ve üretim sayfaları ortak kullanır)."""
    nc = _nobet_cizelgesi(c)
    return {"nobet_cizelgesi": nc, "nobet_satirlari": _nobet_satirlari(nc)}


def _nobet_gun_matrisi(c, na, ca) -> dict:
    """Beden Eğitimi ve Müzik branşlarının nöbet tutabilen öğretmenleri × günler: işaretli = o gün nöbetçi olabilir (yasak değil).
    Tam kapalı gün ve Cuma namazı kilitli gösterilir (ayrı kurallardan gelir, burada değişmez)."""
    secili = VARSAYILAN_NOBET_BRANSLARI
    yasak = na.yasak_gunler or {}
    kisitlar = list(c.kisitlar.all())
    namaz = set(ca.personel.values_list("id", flat=True)) if ca.aktif and na.namaz_cuma_kesin else set()
    nobet = {n.ogretmen_id: n.gun for n in c.nobet_gorevleri.all()}
    satirlar = []
    # Beden Eğitimi / Müzik + gün kısıtı verilmiş diğer öğretmenler (öğretmene özel nöbet günü)
    for o in _sirala(c.ogretmenler.filter(Q(brans__in=secili) | Q(ad__in=[t for t, g in yasak.items() if g]))):
        if not o.nobet_tutar:
            continue
        kapali = ogretmen_kapali(kisitlar, o.ad)
        serbest = not yasak.get(o.ad)      # gün seçilmemiş: kendi koşuluna/yoğunluğa uygun her gün
        gunler = []
        for g in c.gunler:
            kilit = ("tüm gün kapalı" if len(kapali.get(g, set())) >= len(c.saatler)
                     else "Cuma namazı" if o.id in namaz and g == ca.gun else "")
            gunler.append({"gun": g, "izinli": g not in yasak.get(o.ad, []), "secili": not serbest
                           and g not in yasak.get(o.ad, []), "kilit": kilit, "nobet": nobet.get(o.id) == g})
        satirlar.append({"o": o, "gunler": gunler, "nobet": nobet.get(o.id, ""), "serbest": serbest,
                         "ozel": o.brans not in secili})
    sayilar = [sum(1 for r in satirlar if r["gunler"][i]["izinli"] and not r["gunler"][i]["kilit"])
               for i in range(len(c.gunler))]
    nobetci_sayisi = [sum(1 for r in satirlar if r["nobet"] == g) for g in c.gunler]
    listede = {r["o"].id for r in satirlar}
    eklenebilir = [o for o in _sirala(c.ogretmenler.all()) if o.nobet_tutar and o.id not in listede]
    for o in eklenebilir:
        o.nobet_gunu = nobet.get(o.id, "")
    return {"secili": secili, "satirlar": satirlar, "eklenebilir": eklenebilir,
            "gun_ozet": list(zip(c.gunler, sayilar, nobetci_sayisi))}


def _cuma_cakismalari(c, ca) -> dict | None:
    """İncelenen son programda Cuma namaz saatlerine düşen ders sayısı (öğretmen -> n). Program yoksa None."""
    r = D.incelenen(c)
    if not r:
        return None
    saatler = {c.saat_adi(int(s)) for s in ca.kapali_saatler}
    no = {h: i for i, h in enumerate(c.saatler)}
    out: Counter = Counter()
    for h in r.hucreler.filter(gun=ca.gun):
        if h.saat not in no:
            continue
        kapsanan = {c.saatler[no[h.saat] + k] for k in range(h.sure) if no[h.saat] + k < len(c.saatler)}
        if kapsanan & saatler:
            for t in h.ogretmen_listesi:
                out[t] += len(kapsanan & saatler)
    return dict(out)


def _ozel_post(request, c, na, ca):
    p = request.POST
    islem = p.get("islem", "kaydet")
    if islem == "simulasyon":
        try:
            r = U.baslat(c, dict(U.SIMULASYON))
            messages.success(request, f"run_{r.no} nöbet simülasyonu başladı ({U.SIMULASYON['paralel']} deneme × "
                             f"{U.SIMULASYON['sure']} sn). Bitince 'Ders yoğunluğu kaynağı' listesinde görünür.")
        except RuntimeError as e:
            messages.error(request, str(e))
        return redirect("timetablekopru:ozel", c.pk)
    if islem == "dagit":
        from .services.nobet import dagit_ve_kaydet
        y = None
        kaynak = c.calistirmalar.filter(pk=_int(p.get("yogunluk"))).first() if p.get("yogunluk") else None
        if kaynak:
            y = NY.yogunluk_hesapla(kaynak)
            if not y:
                messages.warning(request, f"run_{kaynak.no} çıktılarından yoğunluk okunamadı; yoğunluksuz dağıtıldı.")
        try:
            messages.success(request, "\n".join(dagit_ve_kaydet(c, yogunluk=y)))
        except Exception as e:  # noqa: BLE001
            messages.error(request, f"Nöbet dağıtılamadı: {e}")
        return redirect("timetablekopru:ozel", c.pk)
    if islem == "muaf_ekle":
        o = c.ogretmenler.filter(pk=_int(p.get("ogretmen"))).first()
        if o:
            o.nobet_muaf = True
            o.save(update_fields=["nobet_muaf"])
            c.nobet_gorevleri.filter(ogretmen=o).delete()
        return redirect("timetablekopru:ozel", c.pk)
    if islem == "muaf_cikar":
        c.ogretmenler.filter(pk=_int(p.get("ogretmen"))).update(nobet_muaf=False)
        return redirect("timetablekopru:ozel", c.pk)
    if islem == "nobet_gunleri":
        yasak = dict(na.yasak_gunler or {})
        degisen, uyari = [], []
        kisitlar = list(c.kisitlar.all())
        namaz = set(ca.personel.values_list("id", flat=True)) if ca.aktif and na.namaz_cuma_kesin else set()
        for o in c.ogretmenler.filter(pk__in=[int(x) for x in p.getlist("ng_ogretmen") if x.isdigit()]):
            izinli = set(p.getlist(f"ng_{o.pk}"))
            kapali = ogretmen_kapali(kisitlar, o.ad)
            secilebilir = {g for g in c.gunler if len(kapali.get(g, set())) < len(c.saatler)
                           and not (o.id in namaz and g == ca.gun)}
            # hiçbir gün seçilmemiş ya da seçilebilir günlerin hepsi seçili: kısıt yok (serbest)
            yeni = ([] if not (izinli & secilebilir) or secilebilir <= izinli
                    else [g for g in c.gunler if g in secilebilir and g not in izinli])
            if yeni != [g for g in c.gunler if g in yasak.get(o.ad, [])]:
                degisen.append(o.ad)
            if yeni:
                yasak[o.ad] = yeni
            else:
                yasak.pop(o.ad, None)
            n = c.nobet_gorevleri.filter(ogretmen=o).first()
            if n and n.gun in yeni:
                uyari.append(f"{o.ad} ({n.gun})")
        na.yasak_gunler = yasak
        na.save(update_fields=["yasak_gunler"])
        c.dokun()
        messages.success(request, ("Nöbet günleri kaydedildi: " + ", ".join(degisen)) if degisen
                         else "Nöbet günlerinde değişiklik yok.")
        if uyari:
            messages.warning(request, "Şu an izin verilmeyen günde nöbetçi: " + ", ".join(uyari)
                             + ". 'Nöbeti yeniden dağıt' ile düzeltin.")
        return redirect(reverse("timetablekopru:ozel", args=[c.pk]) + "#nobet-gunleri")
    if islem == "nobet_gunu_ekle":
        o = c.ogretmenler.filter(pk=_int(p.get("ogretmen"))).first()
        izinli = set(p.getlist("gunler"))
        if not o or not izinli:
            messages.error(request, "Öğretmen ve en az bir gün seçin.")
            return redirect(reverse("timetablekopru:ozel", args=[c.pk]) + "#nobet-gunleri")
        yasak = dict(na.yasak_gunler or {})
        yeni = [g for g in c.gunler if g not in izinli]
        if yeni:
            yasak[o.ad] = yeni
        else:
            yasak.pop(o.ad, None)
        na.yasak_gunler = yasak
        na.save(update_fields=["yasak_gunler"])
        c.dokun()
        messages.success(request, f"{o.ad}: nöbet yalnız {', '.join(g for g in c.gunler if g in izinli)} "
                         "günlerinden birine verilir.")
        n = c.nobet_gorevleri.filter(ogretmen=o).first()
        if n and n.gun in yeni:
            if p.get("tasi"):
                from .services.nobet import uymayanlari_tasi
                kaynak = next((k["r"] for k in NY.kaynaklar(c) if k["simulasyon"]), None)
                messages.info(request, "\n".join(uymayanlari_tasi(c, NY.yogunluk_hesapla(kaynak) if kaynak else None)))
            else:
                messages.warning(request, f"{o.ad} şu an {n.gun} nöbetçisi. Adım 5'te 'Nöbeti yeniden dağıt' ya da "
                                 "'Yalnız uymayanları taşı' ile düzeltin.")
        return redirect(reverse("timetablekopru:ozel", args=[c.pk]) + "#nobet-gunleri")
    if islem == "uymayanlari_tasi":
        from .services.nobet import uymayanlari_tasi
        kaynak = c.calistirmalar.filter(pk=_int(p.get("yogunluk"))).first() if p.get("yogunluk") else None
        try:
            messages.success(request, "\n".join(uymayanlari_tasi(c, NY.yogunluk_hesapla(kaynak) if kaynak else None)))
        except Exception as e:  # noqa: BLE001
            messages.error(request, f"Taşınamadı: {e}")
        return redirect(reverse("timetablekopru:ozel", args=[c.pk]) + "#dagitim")
    if islem == "ortak_pay_azalt":
        from .services.nobet import ortak_payi_azalt
        kaynak = c.calistirmalar.filter(pk=_int(p.get("yogunluk"))).first() if p.get("yogunluk") else None
        try:
            messages.success(request, "\n".join(ortak_payi_azalt(c, NY.yogunluk_hesapla(kaynak) if kaynak else None)))
        except Exception as e:  # noqa: BLE001
            messages.error(request, f"Ortak pay azaltılamadı: {e}")
        return redirect(reverse("timetablekopru:ozel", args=[c.pk]) + "#dagitim")
    if islem in ("tekil_uygula", "tekil_ekle", "tekil_sil"):
        return _tekil_post(request, c, islem)
    if islem == "nobetci_cikar":
        c.nobet_gorevleri.filter(pk=_int(p.get("gorev"))).delete()
        return redirect("timetablekopru:ozel", c.pk)
    if islem == "kapsama_istisna_sil":
        gs = {g: dict(v) for g, v in (na.en_az_bos_gun_saat or {}).items()}
        gs.get(p.get("gun", ""), {}).pop(str(p.get("saat", "")), None)
        na.en_az_bos_gun_saat = {g: v for g, v in gs.items() if v}
        na.save(update_fields=["en_az_bos_gun_saat"])
        messages.success(request, "Kapsama istisnası kaldırıldı; yeni üretim/hazırlamada eşik tekrar geçerli olur.")
        return redirect("timetablekopru:ozel", c.pk)
    na.gunluk_nobetci = _int(p.get("gunluk_nobetci"), na.gunluk_nobetci)
    na.min_ders = _int(p.get("min_ders"), na.min_ders)
    na.max_ders = max(na.min_ders, _int(p.get("max_ders"), na.max_ders))
    na.en_az_bos = _int(p.get("en_az_bos"), na.en_az_bos)
    na.otomatik_dagit = bool(p.get("otomatik_dagit"))
    if p.get("namaz_cuma") in dict(na.NAMAZ_CUMA):
        na.namaza_gidene_cuma_yok = p["namaz_cuma"] != "serbest"
        na.namaz_cuma_yumusak = p["namaz_cuma"] == "yumusak"
    na.aktif = bool(p.get("nobet_aktif"))
    na.save()
    saatler = [int(x) for x in p.get("cuma_saatler", "").split(",") if x.strip().isdigit()]
    if saatler:
        ca.kapali_saatler = saatler
    ca.gecerlilik = p.get("gecerlilik", ca.gecerlilik)
    ca.aktif = bool(p.get("cuma_aktif"))
    ca.save()
    gosterilen = {int(x) for x in p.getlist("cuma_gosterilen") if x.isdigit()}
    secili = {int(x) for x in p.getlist("cuma") if x.isdigit()}
    mevcut = set(ca.personel.values_list("id", flat=True))
    ca.personel.set((mevcut - gosterilen) | secili)
    # Cuma'ya nöbeti düşen namaza gidenler: kesin kuralda yasak gün olur, yumuşakta yalnız bilgi
    if na.namaza_gidene_cuma_yok and ca.aktif:
        cakisan = [n.ogretmen.ad for n in c.nobet_gorevleri.filter(gun=ca.gun, ogretmen__in=ca.personel.all())]
        if cakisan and na.namaz_cuma_kesin:
            messages.warning(request, f"Cuma namazına giden ama {ca.gun} nöbetçisi olan: {', '.join(cakisan)}. "
                             "'Nöbeti yeniden dağıt' ile düzeltin.")
        elif cakisan:
            messages.info(request, f"Cuma namazına gidip {ca.gun} nöbetçisi olan (yumuşak kural): {', '.join(cakisan)}. "
                          "Namaz saatleri kapalı kalır; 'Nöbeti yeniden dağıt' mümkünse başka güne alır.")
    c.dokun()
    messages.success(request, "Özel ayarlar kaydedildi.")
    return redirect("timetablekopru:ozel", c.pk)


def _tekil_post(request, c, islem):
    from .services import tekil as T
    p = request.POST
    hedef = reverse("timetablekopru:ozel", args=[c.pk]) + "#tekil"
    if islem == "tekil_sil":
        n, _ = c.kisitlar.filter(tur=T.TUR, pk__in=[_int(x) for x in p.getlist("kisit")]).delete()
        messages.success(request, f"{n} tekil çift kaldırıldı.")
        c.dokun()
        return redirect(hedef)
    analizler = T.analiz(c)
    istekler = []
    if islem == "tekil_uygula":
        for d in p.getlist("cift"):
            sube, a, b = (d.split("#") + ["", "", ""])[:3]
            istekler.append((T.tekil_bul(analizler, sube, a), T.tekil_bul(analizler, sube, b), "oneri"))
    else:
        (sa, a), (sb, b) = [((p.get(x, "") + "#").split("#", 1)[0], (p.get(x, "") + "#").split("#", 1)[1].rstrip("#"))
                            for x in ("a", "b")]
        if sa != sb:
            messages.error(request, "İki ders aynı şubeden olmalı.")
            return redirect(hedef)
        istekler.append((T.tekil_bul(analizler, sa, a), T.tekil_bul(analizler, sb, b), "elle"))
    eklenen, atlanan = [], 0
    for a, b, kaynak in istekler:
        k = T.cift_ekle(c, a, b, kaynak) if a and b else None
        if k:
            eklenen.append(T.cift_metni(k.kapsam))
        else:
            atlanan += 1
    if eklenen:
        c.dokun()
        messages.success(request, f"{len(eklenen)} tekil çift eklendi (FET: aynı gün art arda):\n" + "\n".join(eklenen))
    if atlanan:
        messages.warning(request, f"{atlanan} çift eklenmedi: ders bulunamadı, aynı ders seçildi ya da ders zaten bir çiftte.")
    return redirect(hedef)


# ============================================================ 3.8 Üretim

def uretim(request, pk):
    c = _calisma(pk)
    if request.method == "POST":
        return _uretim_post(request, c)
    calistirmalar = list(c.calistirmalar.exclude(rol="eski")[:10])
    for r in calistirmalar:
        U.durumu_tazele(r)
    asil = c.asil_uretim
    aktif = (c.calistirmalar.filter(pk=_int(request.GET.get("run"))).first() or asil
             or (calistirmalar[0] if calistirmalar else None))
    son_p = (calistirmalar[0].parametreler if calistirmalar else {}) or {}
    p = {**U.VARSAYILAN, **{k: v for k, v in son_p.items() if k in U.VARSAYILAN}}
    return render(request, "timetablekopru/uretim.html", _ctx(
        c, kontroller=D.on_kontrol(c), p=p, komut=U.komut_onizleme(c, p), calistirmalar=calistirmalar, aktif=aktif, asil=asil,
        baska_calisan=U.calisan(), denemeler=_deneme_satirlari(aktif) if aktif else [],
        guncel=_guncel_ozet(aktif) if aktif else None,
        degisen_sayisi=aktif.hucreler.filter(degisti=True).count() if aktif else 0,
        ilerleme=_ilerleme(aktif) if aktif else None,
        gunluk=U.gunluk(aktif, 80) if aktif else ""))


def _guncel_ozet(r: UretimCalistirmasi) -> dict | None:
    """İçe alınmış denemenin iyileştirmelerden sonraki güncel ölçüleri (fet-cl'in ilk sonucundan farklı olabilir)."""
    if not r.secili_deneme or r.durum in ("bekliyor", "suruyor"):
        return None
    try:
        o = I.ozet(I.yukle(r))
    except Exception:  # noqa: BLE001 — dosyalar yoksa satır gösterilmez
        return None
    ilk = (r.metrikler.get("denemeler") or {}).get(r.secili_deneme, {})
    return {"ad": r.secili_deneme, "o": o, "degisti": any(ilk.get(k) != o.get(k) for k in ("bosluk", "bosluk4", "yumusak"))
            } if isinstance(o, dict) else None


def _deneme_satirlari(r: UretimCalistirmasi) -> list[dict]:
    import time
    out = []
    sure = int(r.parametreler.get("sure", 600))
    bas = r.metrikler.get("timetable_baslangic")
    onerilen = U.onerilen_deneme(r.metrikler.get("denemeler") or {}) if r.durum != "suruyor" else ""
    for ad, d in sorted((r.metrikler.get("denemeler") or {}).items(), key=lambda x: int(x[0][1:])):
        x = dict(d)
        x["onerilen"] = ad == onerilen
        x["ayni_ile"] = ""
        if x["durum"] == "suruyor":
            gecen = time.time() - bas if bas and r.durum == "suruyor" else 0
            x["yuzde"] = min(99, round(100 * gecen / sure)) if sure else 0
            canli = U.canli_yerlesen(r, ad)
            anlik = U.anlik_yerlesen(r, ad) if r.durum == "suruyor" else None
            x["yerlesen"] = canli or 0
            x["canli"] = canli is not None
            x["anlik"] = anlik
            x["anlik_yuzde"] = round(100 * anlik / x["toplam"]) if anlik is not None and x.get("toplam") else None
            x["etiket"] = f"{round(gecen)} / {sure} sn" if r.durum == "suruyor" else "durdu"
        else:
            x["yuzde"] = round(100 * x.get("yerlesen", 0) / x["toplam"]) if x.get("toplam") else 0
            x["etiket"] = "Bitti" if x["durum"] == "bitti" else f"Takıldı · {x.get('yerlesen')}/{x.get('toplam')}"
        out.append(x)
    ilk: dict[tuple, str] = {}      # ölçütleri aynı biten denemeler: sonrakiler ilkiyle aynı diye işaretlenir
    for x in out:
        if x.get("durum") == "bitti":
            k = tuple(x.get(a) for a in ("yerlesen", "bosluk", "bosluk4", "yumusak", "zorunlu", "nobet_uygun", "nobet_gun"))
            x["ayni_ile"] = "" if k not in ilk else ilk[k]
            ilk.setdefault(k, x["ad"])
    return out


def _ilerleme(r) -> dict | None:
    """Tek süre çubuğu: denemeler aynı anda başlayıp aynı süre sınırıyla çalışır. Altında durum özeti."""
    d = r.metrikler.get("denemeler") or {}
    if not d:
        return None
    sure = int(r.parametreler.get("sure", 600))
    bas = r.metrikler.get("timetable_baslangic")
    sayac = Counter(x.get("durum") for x in d.values())
    if r.durum == "suruyor":
        gecen = min(sure, round(time.time() - bas)) if bas else 0
        yuzde, etiket = (min(99, round(100 * gecen / sure)) if sure else 0), f"{gecen} / {sure} sn"
    else:
        yuzde, etiket = 100, ("durdu" if r.durum in ("durduruldu", "hata") else f"{sure} sn doldu"
                              if sayac.get("takildi") and not sayac.get("bitti") else "tamamlandı")
    parcalar = [f"{sayac[k]} {ad}" for k, ad in (("bitti", "tam çözüm"), ("takildi", "takıldı"), ("suruyor", "sürüyor"))
                if sayac.get(k)]
    renk = "ok" if sayac.get("bitti") else ("uyari" if r.durum != "suruyor" else "")
    return {"yuzde": yuzde, "etiket": etiket, "ozet": f"{len(d)} deneme: " + " · ".join(parcalar), "renk": renk}


def uretim_durum(request, pk, rid):
    r = get_object_or_404(UretimCalistirmasi, calisma_id=pk, pk=rid)
    U.durumu_tazele(r)
    return JsonResponse({"durum": r.durum, "durum_ad": r.get_durum_display(), "denemeler": _deneme_satirlari(r),
                         "ilerleme": _ilerleme(r),
                         "gunluk": U.gunluk(r, 40), "bitti": r.durum not in ("bekliyor", "suruyor")})


def _uretim_post(request, c):
    p = request.POST
    islem = p.get("islem")
    if islem == "baslat":
        parametreler = {"sure": _int(p.get("sure"), 600), "paralel": _int(p.get("paralel"), 4),
                        "html": _int(p.get("html"), 0), "tohum": p.get("tohum", "otomatik"),
                        "hatalara_ragmen": bool(p.get("hatalara_ragmen"))}
        kaynak = c.calistirmalar.filter(pk=_int(p.get("kaynak"))).first()
        try:
            r = U.baslat(c, parametreler, kaynak)
        except RuntimeError as e:
            messages.error(request, str(e))
            return redirect("timetablekopru:uretim", c.pk)
        messages.success(request, f"run_{r.no} başlatıldı.")
        return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={r.pk}")
    r = get_object_or_404(UretimCalistirmasi, calisma=c, pk=_int(p.get("run")))
    if islem == "durdur":
        U.durdur(r)
        messages.info(request, f"run_{r.no} durduruluyor.")
        return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={r.pk}")
    if islem == "ice_al":
        deneme = p.get("deneme", "")
        try:
            n = U.ice_al(r, deneme)
        except RuntimeError as e:
            messages.error(request, str(e))
            return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={r.pk}")
        na = getattr(c, "nobet_ayari", None)
        messages.success(request, f"run_{r.no} / {deneme}: {n} etkinlik içe alındı.")
        try:
            I.oneriler_hesapla(r)
        except Exception as e:  # noqa: BLE001
            messages.warning(request, f"Öneriler hesaplanamadı: {e}")
        if na and na.otomatik_dagit:
            messages.info(request, "Nöbet çizelgesi bu programa göre yeniden değerlendirilebilir: Özel Ayarlar → Dağıt.")
        return redirect("timetablekopru:iyilestirme", c.pk, r.pk)
    return HttpResponseBadRequest("Bilinmeyen işlem")


def fet_indir(request, pk):
    """Çalışmanın güncel hâlinden kaynak .fet (ya da ?run= ile o çalıştırmanın hazır .fet'i)."""
    c = _calisma(pk)
    r = c.calistirmalar.filter(pk=_int(request.GET.get("run"))).first()
    if r:
        yol = U.hazir_fet(r) if request.GET.get("tur") != "kaynak" else U.kaynak_fet(r)
        if not yol:
            raise Http404
        return FileResponse(open(yol, "rb"), as_attachment=True, filename=yol.name)
    from .services.timetable_disa import disa_aktar
    d = disa_aktar(c, Path(tempfile.mkdtemp()))
    return FileResponse(open(d.fet, "rb"), as_attachment=True, filename=d.fet.name)


# ============================================================ 3.9 İyileştirmeler

def iyilestirme(request, pk, rid):
    c = _calisma(pk)
    r = get_object_or_404(UretimCalistirmasi, calisma=c, pk=rid)
    if request.method == "POST":
        return _iyilestirme_post(request, c, r)
    if not r.secili_deneme:
        messages.info(request, "Önce Üretim ekranında bir denemeyi 'İçe al ve incele' ile alın.")
        return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={r.pk}")
    try:
        b = I.yukle(r)
        ozet = I.ozet(b)
    except Exception as e:  # noqa: BLE001
        messages.error(request, f"Program yüklenemedi: {e}")
        return redirect("timetablekopru:uretim", c.pk)
    hucreler = list(r.hucreler.all())
    # Kartta yalnız güncel öneriler: uygulanmış / kilitlenmiş / eskimiş geçmiş satırları gösterilmez
    oneriler = list(r.oneriler.filter(durum="oneri").exclude(tur="elle"))
    secili_oneri = None
    elle = list(r.oneriler.filter(tur="elle").order_by("-id")[:8])
    from timetableprogram.timetable.iyilestir import AMACLAR
    oa = (r.calisma.kisitlar.filter(tur="ogle_arasi", aktif=True).exists())
    amaclar = [{"kod": k, "ad": ad_, "aciklama": ac, "w": w, "kapali": kip == "gerekli" and not oa}
               for k, (ad_, ac, w, kip) in AMACLAR.items()]
    otomatik = I.otomatik_isler(r)
    otomatik_suruyor = any(i["durum"] == "suruyor" for i in otomatik)
    # Odaklı (öğretmen pencere) iş: sonucu içe alınmayı bekleyen en yeni hazır iş; kartta ayrı düğmeyle alınır
    odak_is = next((i for i in otomatik if i["bilgi"].get("odak") and i["durum"] == "hazir" and not i["alindi"]
                    and (not i["deneme"] or i["deneme"] == r.secili_deneme)), None)
    odak_son = next((i for i in otomatik if i["bilgi"].get("odak")), None)
    asama_ayar = I.son_asamali_ayar(r, otomatik)
    # Kart: sürenler ve içe alınmayı bekleyenler açık; alınmış / iyileşme yok / hatalı işler "Geçmiş işler" altında katlanır
    asama = I.asama_olcutleri(b)
    return render(request, "timetablekopru/iyilestirme.html", _ctx(
        c, r=r, ozet=ozet, oneriler=oneriler, secili_oneri=secili_oneri,
        elle=elle, kilitli_sayisi=sum(1 for h in hucreler if h.kilitli), toplam=len(hucreler),
        degisen=sum(1 for h in hucreler if h.degisti), baska_calisan=U.calisan(), amaclar=amaclar,
        otomatik=otomatik, otomatik_suruyor=otomatik_suruyor, asama_ayar=asama_ayar, yedekler=U.yedekler(r)[:10], odak_adaylari=_odak_adaylari(c, b),
        odak_is=odak_is, odak_son=odak_son,
        agresiflikler=I.AGRESIFLIKLER, tavan_secenekleri=range(1, 7),
        tavan_secili=(asama_ayar or {}).get("tavan") or 2,
        asama=asama, ogle_var=oa))


def denetim(request, pk, rid):
    """İncelenen programın FET'ten bağımsız denetimi (zorunlu ihlaller, yumuşak ihlaller, özet)."""
    c = _calisma(pk)
    r = get_object_or_404(UretimCalistirmasi, calisma=c, pk=rid)
    if not r.secili_deneme:
        raise Http404
    b = I.yukle(r)
    rapor = b.denetim()
    return render(request, "timetablekopru/denetim.html", _ctx(c, r=r, rapor=rapor))


def D_duzey(s: str) -> int:
    from .services.timetable_ice import duzey_bul
    return duzey_bul(s)


def _program_tablosu(c, b, hucreler, gorunum, ad, oneri) -> dict:
    H = {h: i for i, h in enumerate(c.saatler)}
    izgara = [[None for _ in c.gunler] for _ in c.saatler]
    G = {g: i for i, g in enumerate(c.gunler)}
    for h in hucreler:
        if not h.gun or h.saat not in H:
            continue
        ilgili = ad in h.ogretmen_listesi if gorunum == "ogretmen" else ad in h.sube.split(",")
        if not ilgili:
            continue
        for k in range(h.sure):
            if H[h.saat] + k < len(c.saatler):
                izgara[H[h.saat] + k][G[h.gun]] = {"h": h, "ilk": k == 0}
    kapali = set()
    if gorunum == "ogretmen":
        kapali = {(g, H[s]) for g, s in b.na.get(ad, set()) if s in H}
    hedefler = {}
    if oneri:
        for t in oneri.degisiklik.get("tasima") or []:
            hedefler[(t["gun"], H.get(t["saat"], -1))] = t["id"]
    oneri_ids = {t["id"] for t in (oneri.degisiklik.get("tasima") or [])} if oneri else set()
    satirlar = []
    for i, saat in enumerate(c.saatler):
        hucre = []
        for j, g in enumerate(c.gunler):
            x = izgara[i][j]
            hucre.append({"gun": g, "saat": saat, "x": x, "kapali": (g, i) in kapali,
                          "oneri": (x and x["h"].etkinlik_id in oneri_ids) or (g, i) in hedefler})
        satirlar.append({"no": c.saat_nolari[i], "hucreler": hucre})
    tam_kapali = {g for g in c.gunler if all((g, i) in kapali for i in range(len(c.saatler)))}
    nobet = None
    if gorunum == "ogretmen":
        # çalıştırmanın kendi nöbet listesi (programın üretildiği düzen); bir öğretmenin tek nöbet günü olur
        n = next((x for x in b.nargs[0] if x.ogretmen == ad), None)
        if n and n.gun in G:
            nobet = {"gun": n.gun, "yer": n.yer}
    return {"satirlar": satirlar, "tam_kapali": tam_kapali, "nobet": nobet}


def _odak_adaylari(c, b) -> list[tuple[str, int]]:
    """Pencereli öğretmenler (ad, pencere sayısı; nöbet günü hariç), en çok pencereli önce; odaklı iyileştirme listesi için."""
    from .services.olcum import odak_pencereleri
    try:
        bos = odak_pencereleri(b.veri, b.yer, b.kurallar)
    except Exception:  # noqa: BLE001
        return []
    return sorted(((t, n) for t, n in bos.items() if n > 0), key=lambda x: (-x[1], tr_sira(x[0])))


def _iyilestirme_post(request, c, r, sayfa="iyilestirme"):
    p = request.POST
    islem = p.get("islem")
    geri = reverse(f"timetablekopru:{sayfa}", args=[c.pk, r.pk])
    sorgu = "?" + "&".join(f"{k}={p[k]}" for k in ("gorunum", "ad") if p.get(k))
    try:
        if islem == "oneriler":
            n = I.oneriler_hesapla(r)
            messages.success(request, f"{n} öneri bulundu.")
        elif islem == "yedekten_yukle":
            deneme, n = U.yedekten_yukle(r, p.get("yedek", ""))
            messages.success(request, f"Yedek geri yüklendi: {deneme} + {n} değişmiş ders. (Önceki hâl de yedeklendi.)")
        elif islem == "kabul_geri_yukle":
            deneme, n = I.kabul_cozumden_yukle(r)
            messages.success(request, f"Onaylı çözüm geri yüklendi: {deneme} + {n} iyileştirilmiş ders.")
        elif islem == "asil_yap":
            eski = I.asil_yap(r)
            messages.success(request, f"run_{r.no} asıl üretim oldu"
                             + (f"; run_{eski.no} ve diğer çatallar arşive alındı." if eski else ".")
                             + " Uygulamak için önce “Onayla ve yayınla” ile çözümü onaylayın.")
            return redirect("timetablekopru:iyilestirme", c.pk, r.pk)
        elif islem == "uygula":
            o = get_object_or_404(r.oneriler, pk=_int(p.get("oneri")))
            messages.success(request, I.uygula(o))
        elif islem == "kilitle":
            o = get_object_or_404(r.oneriler, pk=_int(p.get("oneri")))
            messages.success(request, I.kilitle(o))
        elif islem == "tasi":
            ok, msg = I.elle_tasi(r, _int(p.get("etkinlik")), p.get("gun", ""), p.get("saat", ""))
            if request.headers.get("x-requested-with") == "fetch":
                return JsonResponse({"ok": ok, "mesaj": msg})
            (messages.success if ok else messages.error)(request, msg)
        elif islem == "hucre_kilit":
            h = get_object_or_404(r.hucreler, etkinlik_id=_int(p.get("etkinlik")))
            h.kilitli = not h.kilitli
            h.save(update_fields=["kilitli"])
            if request.headers.get("x-requested-with") == "fetch":
                return JsonResponse({"kilitli": h.kilitli})
        elif islem == "tumunu_kilitle":
            r.hucreler.update(kilitli=True)
            messages.success(request, "Tüm dersler kilitlendi.")
        elif islem == "serbest_birak":
            messages.success(request, I.ogretmenleri_serbest_birak(
                r, p.getlist("sb_ogretmen"), [g for g in p.getlist("sb_gun") if g in c.gunler],
                sube_dahil=bool(p.get("sb_sube"))))
        elif islem == "kilit_kaldir":
            r.hucreler.update(kilitli=False)
            messages.success(request, "Kilitler kaldırıldı.")
        elif islem == "yeniden_uret":
            if r.rol != "asil":
                raise RuntimeError("Çatal yalnızca asıl üretimden oluşturulabilir; bu üretim asıl değil.")
            if not r.hucreler.filter(kilitli=True).exists():
                raise RuntimeError("Kilitli ders yok: önce sabit kalacak dersleri kilitleyin (öneride 'Kilitle' "
                                   "ya da 'Tümünü kilitle' sonra serbest kalacakların kilidini açın).")
            parametreler = {**r.parametreler, "sure": _int(p.get("sure"), r.parametreler.get("sure", 600))}
            yeni = U.baslat(c, parametreler, kaynak=r)
            messages.success(request, f"Çatal run_{yeni.no} oluşturuldu: {r.hucreler.filter(kilitli=True).count()} kilitli ders asıl üretimden (run_{r.no}) alındı.")
            return redirect(reverse("timetablekopru:uretim", args=[c.pk]) + f"?run={yeni.pk}")
        elif islem == "otomatik_baslat":
            tavan = max(1, min(6, _int(p.get("tavan"), 0))) if p.get("tavan", "").strip() else None
            cok_baslangic = max(1, min(8, _int(p.get("cok_baslangic"), 1)))
            kesif_tur = max(1, min(10, _int(p.get("kesif_tur"), 2)))
            alt_sure = max(3, min(600, _int(p.get("alt_sure"), 0))) if p.get("alt_sure", "").strip() else None
            import re as _re
            sinif_araligi = p.get("sinif_araligi", "").strip()
            sinif_araligi = sinif_araligi if _re.fullmatch(r"\d{1,2},\d{1,2}", sinif_araligi) else None
            agirlik = None
            if p.get("ozel_agirlik"):
                agirlik = {k: max(0, min(5000, _int(p.get(f"w_{k}"), 0))) for k in ("pencere", "denge", "uzun", "ogle")
                           if p.get(f"w_{k}", "").strip()}
            if p.get("onerilen"):   # önerilen akış: tavan (LNS + takas) → pencere (takas)
                from timetableprogram.timetable.asamali import ONERILEN
                ad = I.otomatik_baslat(r, amac="asamali", yontem="cpsat" if p.get("yontem") == "cpsat" else ONERILEN["yontem"], asamalar=ONERILEN["asamalar"],
                                       lns_adimlar=ONERILEN["lns_adimlar"], adim=1_000_000, tur=max(1, min(500, _int(p.get("tur"), 20))), paralel=8, tavan=tavan,
                                       cok_baslangic=cok_baslangic, kesif_tur=kesif_tur, alt_sure=alt_sure, sinif_araligi=sinif_araligi)
                messages.success(request, f"Önerilen akış başladı ({ad}). Bitince 'Sonucu içe al' ile tabloya alın.")
            else:
                ad = I.otomatik_baslat(r, odak=p.getlist("odak"), amac=p.get("amac", "tumu"),
                                       yontem=p.get("yontem") if p.get("yontem") in ("takas", "lns", "cpsat") else "takas",
                                       adim=max(10000, min(10_000_000, _int(p.get("adim"), 2_000_000))),
                                       tur=max(1, min(500, _int(p.get("tur"), 10))),
                                       paralel=max(1, min(16, _int(p.get("paralel"), 8))), agirlik=agirlik,
                                       asamalar=p.getlist("asama"), agresiflik=p.get("agresiflik", "dengeli"), tavan=tavan,
                                       cok_baslangic=cok_baslangic, kesif_tur=kesif_tur, alt_sure=alt_sure, sinif_araligi=sinif_araligi)
                messages.success(request, f"Otomatik iyileştirme başladı ({ad}). Bitince 'Sonucu içe al' ile tabloya alın.")
        elif islem == "otomatik_durdur":
            I.otomatik_durdur(r, p.get("is", ""))
            messages.info(request, "İyileştirme durduruluyor.")
        elif islem == "otomatik_ice_al":
            kural_degisti = any(i["kural_degisti"] for i in I.otomatik_isler(r) if i["ad"] == p.get("is", ""))
            n = I.otomatik_ice_al(r, p.get("is", ""))
            messages.success(request, f"İyileştirilmiş yerleşim alındı: {n} ders yer değiştirdi.")
            if kural_degisti:
                messages.warning(request, "Bu iş başladıktan sonra kısıt / nöbet ayarları değişmişti; sonuç eski kurallara göre "
                                          "üretildi. Denetim raporunu kontrol edin.")
        elif islem == "onayla":
            ad = I.onayla_ve_yayinla(r)
            messages.success(request, f"Program onaylandı ve proje çözümlerine eklendi: {ad}. "
                             "Haftalık programlar, e-Okul aktarımı ve sunucuya yayın bu çözümden yapılır.")
            return redirect("timetablekopru:ana", c.pk)
        else:
            return HttpResponseBadRequest("Bilinmeyen işlem")
    except RuntimeError as e:
        messages.error(request, str(e))
    return redirect(geri + sorgu)
