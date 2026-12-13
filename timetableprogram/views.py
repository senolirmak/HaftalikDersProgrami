from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import surec
from .timetable.sonuclar import TURLER, cozum_getir, program_kur, tum_programlar, yukle
from .okul_yonetim import AktarimHatasi, OgretmenGorevleri, guncelle


def _cozum(kimlik: str):
    c = cozum_getir(kimlik)
    if c is None:
        raise Http404("Çözüm bulunamadı")
    return yukle(c)


def _baglam(y, tur, gorevler, **ek):
    return {"y": y, "tur": tur, "tur_adi": TURLER[tur][0], "tur_cogul": TURLER[tur][1],
            "turler": TURLER, "gorevler": gorevler, **ek}


@require_POST
def fet_ac(request, kimlik):
    """Çözümün <ad>_data_and_timetable.fet dosyasını bu bilgisayarda FET arayüzüyle açar."""
    import shutil
    import subprocess

    c = cozum_getir(kimlik)
    if c is None:
        raise Http404("Çözüm bulunamadı")
    dosya = c.dizin / f"{c.ad}_data_and_timetable.fet"
    fet = shutil.which("fet")
    if not fet:
        messages.error(request, "FET arayüzü (fet) bu bilgisayarda bulunamadı.")
    elif not dosya.exists():
        messages.error(request, f"{dosya.name} bulunamadı.")
    else:
        subprocess.Popen([fet, str(dosya)], cwd=c.dizin, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **surec.secenekler())
        messages.success(request, f"{c.calisma} FET ile açılıyor ({dosya.name}).")
    geri = request.POST.get("geri", "")
    return redirect(geri if url_has_allowed_host_and_scheme(geri, allowed_hosts={request.get_host()}) else "/")


def _yururluk(kimlik: str):
    """Çözümün yayındaki (aktif uygulanmış) çalışmasının kaydı; yoksa None."""
    from timetablekopru.models import UygulananCalisma

    return UygulananCalisma.objects.filter(cozum_kimlik=kimlik.removeprefix("bekleyen/"), aktif=True).first()


def liste(request, kimlik, tur):
    y = _cozum(kimlik)
    g = OgretmenGorevleri()
    u = _yururluk(kimlik)
    return render(request, "timetableprogram/liste.html", _baglam(
        y, tur, g, sayfa="liste", programlar=g.isle(tum_programlar(y, tur)),
        yayinda=u is not None, yururluk=u.yururluk_tarihi.isoformat() if u and u.yururluk_tarihi else ""))


@require_POST
def yururluk_kaydet(request, kimlik):
    """Yayındaki programın yürürlük tarihini (Tebliğ yazılarındaki uygulama tarihi) kaydeder. POST: tarih=YYYY-AA-GG."""
    import datetime

    from django.http import JsonResponse

    u = _yururluk(kimlik)
    if u is None:
        return JsonResponse({"tamam": False, "mesaj": "Bu çözüm yayında değil; tarih yalnız yayındaki program için kaydedilir."},
                            status=400)
    try:
        u.yururluk_tarihi = datetime.date.fromisoformat(request.POST.get("tarih", ""))
    except ValueError:
        return JsonResponse({"tamam": False, "mesaj": "Geçersiz tarih."}, status=400)
    u.save(update_fields=["yururluk_tarihi"])
    return JsonResponse({"tamam": True, "tarih": u.yururluk_tarihi.strftime("%d.%m.%Y")})


def program(request, kimlik, tur):
    y = _cozum(kimlik)
    adlar = y.adlar(tur)
    ad = request.GET.get("ad", "")
    if ad not in adlar:
        raise Http404(f"{TURLER[tur][0]} bulunamadı")
    i = adlar.index(ad)
    g = OgretmenGorevleri()
    return render(request, "timetableprogram/program.html", _baglam(
        y, tur, g, sayfa="program",
        p=g.isle([program_kur(y, tur, ad)])[0],
        adlar=adlar,
        onceki=adlar[i - 1] if i > 0 else None,
        sonraki=adlar[i + 1] if i + 1 < len(adlar) else None,
    ))


def toplu(request, kimlik, tur):
    if tur in ("ogretmen", "sinif"):      # öğretmen/sınıf raporları A4 yazı biçiminde (Tebliğ / Sınıf Programları)
        from django.urls import reverse

        ad = "tebligat" if tur == "ogretmen" else "tebligat_sinif"
        return redirect(reverse(f"timetableprogram:{ad}", args=[kimlik]) + ("?" + request.GET.urlencode() if request.GET else ""))
    y = _cozum(kimlik)
    g = OgretmenGorevleri()
    return render(request, "timetableprogram/toplu.html", _baglam(
        y, tur, g, sayfa="toplu", programlar=g.isle(tum_programlar(y, tur))))


def _mudur_adi() -> str:
    """Yayındaki (yoksa en son değişen) çalışmanın müdürü; bulunamazsa boş."""
    from timetablekopru.models import Calisma, CalismaOgretmen

    c = Calisma.objects.filter(durum="yayinda").first() or Calisma.objects.first()
    o = CalismaOgretmen.objects.filter(calisma=c, gorev="mudur").first() if c else None
    return o.ad if o else ""


def _brans_dersi(g, ogretmen: str, ders: str) -> str:
    """Ortak ders adında ("BEDEN EĞİTİMİ VE SPOR/GÖRSEL SANATLAR/MÜZİK") öğretmenin branşına uyan parça."""
    from .okul_yonetim import _ders_anahtari

    brans = g.branslar.get(_ders_anahtari(ogretmen))
    if brans and "/" in ders:
        def tr(x: str) -> str:        # Türkçe büyük harf (i → İ, ı → I)
            return x.replace("i", "İ").replace("ı", "I").upper()
        b = tr(brans)
        for parca in ders.split("/"):
            if tr(parca).strip().startswith(b):
                return parca.strip()
    return ders


def _kisa_ogretmen(ad: str) -> str:
    """"AYŞE ÖRNEK" -> "A.ÖRN" (ilk adın baş harfi + soyadın ilk 3 harfi)."""
    p = ad.split()
    return ad if len(p) < 2 else f"{p[0][0]}.{p[-1][:3]}"


def tebligat_sinif_baglami(y, kimlik, ad="", tarih="", mudur="", arac=True) -> dict:
    """tebligat_sinif.html bağlamı: ad boşsa tüm sınıflar. Web sayfası ve WhatsApp resimleri ortak kullanır."""
    from datetime import date


    g = OgretmenGorevleri()
    if ad and ad not in y.adlar("sinif"):
        raise Http404("Sınıf bulunamadı")
    programlar = g.isle([program_kur(y, "sinif", ad)] if ad else tum_programlar(y, "sinif"))
    for p in programlar:
        sayac: dict[tuple[str, str], int] = {}
        odalar: dict[tuple[str, str], set[str]] = {}
        p.toplam = 0          # ders saati hücre başına bir kez (ortak ders: birden çok öğretmen aynı saati paylaşır)
        p.ortak = False
        for _, hucreler in p.satirlar:
            for h in hucreler:
                if h.durum != "ders":
                    continue
                hocalar = h.ogretmenler or []
                p.toplam += 1
                p.ortak = p.ortak or len(hocalar) > 1
                tam = _brans_dersi(g, hocalar[0], h.ders) if len(hocalar) == 1 else h.ders
                if tam != h.ders:
                    h.ders, h.kisa = tam, g.kisa_ad(tam)
                h.gorunen = (h.kisa or h.ders).replace("/", "/\u200b")     # satır yalnız "/" yerinde kırılsın
                h.hoca_kisa = " ".join(_kisa_ogretmen(o) for o in hocalar)
                for o in hocalar or [""]:
                    k = (_brans_dersi(g, o, h.ders) if o else h.ders, o)     # listede öğretmenin branşındaki ad
                    sayac[k] = sayac.get(k, 0) + 1
                    odalar.setdefault(k, set()).update(h.odalar or [])
        p.ders_listesi = [(d, n, o, ", ".join(sorted(odalar[(d, o)]))) for (d, o), n in sorted(sayac.items())]
    return {
        "programlar": programlar, "y": y,
        "tarih": tarih or _kayitli_tarih(kimlik),
        "yazi_tarihi": date.today().strftime("%d.%m.%Y"),
        "mudur": mudur or _resmi_ad(_mudur_adi()),
        "arac": arac,
    }


def tebligat_sinif(request, kimlik):
    """Sınıf ders programları: A4 dikey, resmi yazı başlıklı; tabloda ders kısa adı + öğretmen kısa adı (renkli),
    altında ders / haftalık saat / öğretmen / derslik listesi. ?ad=<sınıf>, ?tarih=gg.aa.yyyy, ?mudur=<ad>."""
    y = _cozum(kimlik)
    return render(request, "timetableprogram/tebligat_sinif.html", tebligat_sinif_baglami(
        y, kimlik, request.GET.get("ad", ""), request.GET.get("tarih", ""), request.GET.get("mudur", "")))


def _resmi_ad(ad: str) -> str:
    """"AYŞE ÖRNEK YILMAZ" -> "Ayşe Örnek YILMAZ" (adlar baş harfi büyük, soyadı büyük harf)."""
    parcalar = ad.split()
    if len(parcalar) < 2:
        return ad
    def bas(x: str) -> str:
        x = x.replace("İ", "i").replace("I", "ı").lower()
        return (x[:1].replace("i", "İ").upper() + x[1:])
    return " ".join([*(bas(x) for x in parcalar[:-1]), parcalar[-1]])


def _kayitli_tarih(kimlik: str) -> str:
    """Tebliğ yazısındaki uygulama tarihi: yayındaki programın kayıtlı yürürlük tarihi (gg.aa.yyyy), yoksa boş."""
    u = _yururluk(kimlik)
    return u.yururluk_tarihi.strftime("%d.%m.%Y") if u and u.yururluk_tarihi else ""


def tebligat_baglami(y, kimlik, ad="", tarih="", mudur="", renkli=False, arac=True) -> dict:
    """tebligat.html bağlamı (Haftalık Ders Programı, A4 yazı): ad boşsa tüm öğretmenler. Web sayfası ve WhatsApp
    resimleri aynı bağlamı kullanır; arac=False araç çubuğunu gizler."""
    from datetime import date

    g = OgretmenGorevleri()
    if ad and ad not in y.adlar("ogretmen"):
        raise Http404("Öğretmen bulunamadı")
    programlar = g.isle([program_kur(y, "ogretmen", ad)] if ad else tum_programlar(y, "ogretmen"))

    brans_dersi = lambda ogr, ders: _brans_dersi(g, ogr, ders)   # noqa: E731

    for p in programlar:      # tablonun altındaki ders listesi: (ders, sınıf/şube, saat)
        sayac: dict[tuple[str, str, str], int] = {}
        for _, hucreler in p.satirlar:
            for h in hucreler:
                if h.durum == "ders":
                    tam = brans_dersi(p.ad, h.ders)
                    if tam != h.ders:
                        h.ders, h.kisa = tam, g.kisa_ad(tam)
                    ad_ = h.kisa or h.ders          # "/" sonrası satır kırılabilsin (uzun ortak ders adları)
                    h.gorunen, h.uzun = ad_.replace("/", "/\u200b"), len(ad_) > 11
                    a = (h.ders, h.kisa or h.ders, ", ".join(h.siniflar))
                    sayac[a] = sayac.get(a, 0) + 1
        gruplar: dict[tuple[str, str], list[tuple[str, int]]] = {}
        for (d, k, sn), n in sorted(sayac.items()):
            gruplar.setdefault((d, k), []).append((sn, n))
        p.ders_listesi = [(d if d == k else f"{d} ({k})", ", ".join(f"{sn} ({n})" for sn, n in l), sum(n for _, n in l))
                          for (d, k), l in gruplar.items()]
    programlar = [p for p in programlar if p.haftalik_saat]      # dersi olmayan (idare vb.) yazı almaz
    return {
        "programlar": programlar, "y": y,
        "tarih": tarih or _kayitli_tarih(kimlik),
        "yazi_tarihi": date.today().strftime("%d.%m.%Y"),
        "mudur": mudur or _resmi_ad(_mudur_adi()),
        "egitim_yili": (g.egitim_yili or "2026-2027").replace("-", " - "),
        "renkli": renkli, "ad": ad, "arac": arac,
    }


def tebligat(request, kimlik):
    """Öğretmenlerin haftalık ders programı: A4 dikey, her öğretmen ayrı sayfada resmi yazı.
    ?ad=<öğretmen> tek öğretmen; ?renkli=1 derslere göre renkli; ?tarih=gg.aa.yyyy uygulama tarihi; ?mudur=<ad> imza sahibi."""
    y = _cozum(kimlik)
    return render(request, "timetableprogram/tebligat.html", tebligat_baglami(
        y, kimlik, request.GET.get("ad", ""), request.GET.get("tarih", ""), request.GET.get("mudur", ""),
        request.GET.get("renkli") == "1"))


def nobet_cizelgesi(request, kimlik):
    """Haftalık Nöbet Çizelgesi: A4 yatay resmi yazı; satırlar nöbet yeri, sütunlar gün (çözümün NobetciListesi.xlsx'i).
    ?tarih=gg.aa.yyyy uygulama tarihi (yoksa yayının kayıtlı yürürlük tarihi); ?mudur=<ad> imza sahibi."""
    from datetime import date

    from .timetable.nobet import nobet_oku
    from .timetable.sonuclar import _tr_sira as tr_sira

    c = cozum_getir(kimlik)
    if c is None:
        raise Http404("Çözüm bulunamadı")
    nd = c.nobet_dosyasi()
    if nd is None:
        raise Http404("Çözümün nöbet listesi (NobetciListesi.xlsx) bulunamadı")
    nobet = nobet_oku(nd)
    sira = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
    gunler = [g for g in sira if any(n.gun == g for n in nobet)] + sorted({n.gun for n in nobet} - set(sira))
    yerler = sorted({n.yer for n in nobet}, key=lambda t: (not t[:1].isdigit(), tr_sira(t)))
    tablo = {(n.yer, n.gun): n.ogretmen for n in nobet}
    satirlar = [(yer, [tablo.get((yer, g), "") for g in gunler]) for yer in yerler]
    return render(request, "timetableprogram/nobet_cizelgesi.html", {
        "c": c, "gunler": gunler, "satirlar": satirlar,
        "sayilar": [sum(1 for n in nobet if n.gun == g) for g in gunler], "toplam": len(nobet),
        "tarih": request.GET.get("tarih") or _kayitli_tarih(kimlik),
        "yazi_tarihi": date.today().strftime("%d.%m.%Y"),
        "mudur": request.GET.get("mudur") or _resmi_ad(_mudur_adi()),
    })


def denetim(request, kimlik):
    """Bir çözümün FET'ten bağımsız denetimi (timetable_dogrula ile aynı): zorunlu ihlaller, yumuşak ihlaller, özet.
    Kurallar ve nöbet listesi çözümün kendi dizininden alınır."""
    from .timetable.dogrulama import denetle, yerlesim_oku
    from .timetable.nobet import nobet_oku
    from .timetable.ogle import cozum_kurallari, cozum_ogle_ayari
    from .timetable.olcut import nobet_parametreleri
    from .timetable.veri import oku

    c = cozum_getir(kimlik)
    if c is None:
        raise Http404("Çözüm bulunamadı")
    y = yukle(c)
    yap = cozum_kurallari(c.dizin, c.kok) or {}
    nd = c.nobet_dosyasi()
    oa = cozum_ogle_ayari(c.dizin, c.kok)
    rapor = denetle(oku(c.fet), yerlesim_oku(c.xml), *nobet_parametreleri(yap, nobet=nobet_oku(nd) if nd else []),
                    ogle_sonra=oa["sonra"] if oa else None)
    return render(request, "timetableprogram/denetim.html", {
        **_baglam(y, "ogretmen", OgretmenGorevleri()), "sayfa": "denetim", "c": c, "rapor": rapor, "nobet_dosyasi": nd})


@require_POST
def okul_guncelle(request):
    """Okul Yönetim'den sosyal kulüp ve sınıf rehber öğretmeni verisini yeniden alır."""
    try:
        a = guncelle()
        messages.success(request, f"Okul Yönetim'den alındı ({a.egitim_yili}): {a.kulup_sayisi} kulüp "
                                  f"danışmanlığı, {a.rehber_sayisi} sınıf rehber öğretmeni, {a.ders_saati_sayisi} ders saati, {a.brans_sayisi} öğretmen branşı.")
    except AktarimHatasi as e:
        messages.error(request, str(e))
    geri = request.POST.get("geri", "")
    if not url_has_allowed_host_and_scheme(geri, allowed_hosts={request.get_host()}):
        geri = "/"
    return redirect(geri)


def yayina_al(request, kimlik):
    """Kabul edilmiş çözümü (nöbet listesiyle) Okul Yönetim sunucusuna gönderir (şablon: sunucuya_yayinla.html)."""
    import datetime

    from django.conf import settings
    from .models import Yayin
    from .yayin import (YayinHatasi, gonder, nobet_listesi, paket_adi, paket_olustur, sunucu_ayarli_mi,
                        varsayilan_uygulama_tarihi)

    c = cozum_getir(kimlik)
    if c is None or not c.kabul_edildi:
        raise Http404("Kabul edilmiş çözüm bulunamadı")
    tarih = varsayilan_uygulama_tarihi(c)
    if request.method == "POST":
        try:
            tarih = datetime.date.fromisoformat(request.POST.get("uygulama_tarihi", ""))
        except ValueError:
            messages.error(request, "Geçersiz uygulama tarihi.")
            return redirect("timetableprogram:yayina_al", kimlik=kimlik)
        try:
            paket = paket_olustur(c, tarih)
            sonuc = gonder(paket, paket_adi(c, tarih))
        except YayinHatasi as e:
            Yayin.objects.create(cozum=c.kimlik, uygulama_tarihi=tarih, islem=Yayin.GONDERIM, mesaj=str(e))
            messages.error(request, str(e))
        else:
            Yayin.objects.create(cozum=c.kimlik, uygulama_tarihi=tarih, islem=Yayin.GONDERIM, basarili=True,
                                 sunucu_id=sonuc.get("id"),
                                 mesaj="yeni paket" if sonuc.get("yeni") else "sunucuda zaten vardı")
            if sonuc.get("yeni"):
                messages.success(request, f"Gönderildi. Okul Yönetim'de FET Köprüsü → 'Gelen FET programları' "
                                          f"listesinde bekliyor (kayıt #{sonuc.get('id')}). İçeri almak oradan yapılır.")
            else:
                messages.info(request, f"Bu paket sunucuda zaten var (kayıt #{sonuc.get('id')}, durum: "
                                       f"{sonuc.get('durum')}).")
        return redirect("timetableprogram:yayina_al", kimlik=kimlik)

    try:
        nobetler, nobet_hatasi = nobet_listesi(c), ""
    except YayinHatasi as e:
        nobetler, nobet_hatasi = [], str(e)
    from django.urls import reverse

    from timetablekopru.models import UygulananCalisma
    u = UygulananCalisma.objects.filter(cozum_kimlik=c.kimlik).select_related("calisma", "calisma__okul").first()
    from .models import Yayin as _Y
    gecmis = list(_Y.objects.filter(cozum=c.kimlik, islem=_Y.GONDERIM)[:15])   # yalnız bu Haftalık Programın yayınları
    return render(request, "sunucuya_yayinla.html", {
        "calisma": u.calisma if u else None, "uygulama": u, "program_adi": c.calisma, "cozum": c,
        "geri_url": reverse("timetablekopru:raporlar", args=[u.calisma_id]) if u else reverse("timetablekopru:baslangic"),
        "kimlik": c.kimlik, "tarih": tarih, "nobet_sayisi": len(nobetler), "nobet_hatasi": nobet_hatasi,
        "sunucu_ayarli": sunucu_ayarli_mi(), "gecmis": gecmis,
        # özet görünüm: yayınlanacak programın sayıları ve gönderim bilgisi
        "yayin_ozeti": u.ozet if u else {},
        "y": yukle(c), "nobet_dosyasi": c.nobet_dosyasi(), "sunucu_url": settings.OKUL_YONETIM_URL,
        "son_gonderim": Yayin.objects.filter(cozum=c.kimlik, islem=Yayin.GONDERIM, basarili=True).first(),
    })
