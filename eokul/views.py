import tempfile

from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from timetableprogram.timetable.sonuclar import TURLER, cozum_getir, cozumleri_bul, yukle

from . import isler
from .program import excel_yaz, program_olustur


def _cozum(kimlik):
    c = cozum_getir(kimlik)
    if c is None or not c.kabul_edildi:   # E-Okul'a yalnızca kabul edilmiş çözüm girilir
        raise Http404("Kabul edilmiş çözüm bulunamadı")
    return yukle(c)


def _is(kimlik):
    i = isler.is_getir(kimlik)
    if i is None:
        raise Http404("İş bulunamadı")
    return i


def onizleme(request, kimlik):
    y = _cozum(kimlik)
    ep = program_olustur(y)
    # eokul_gir çalıştırma adını da kabul eder; tek çözüme karşılık geliyorsa kısa adı göster
    ayni = [c for c in cozumleri_bul() if c.calisma == y.cozum.calisma]
    komut_adi = y.cozum.calisma if len(ayni) == 1 else y.cozum.kimlik
    from django.urls import reverse

    from timetablekopru.models import UygulananCalisma
    u = UygulananCalisma.objects.filter(cozum_kimlik=y.cozum.kimlik).first()
    return render(request, "eokul/eokul_aktar.html", {
        "geri_url": reverse("timetablekopru:raporlar", args=[u.calisma_id]) if u else reverse("timetablekopru:baslangic"),
        "y": y, "ep": ep, "turler": TURLER, "sayfa": "eokul", "komut_adi": komut_adi,
        "eksik": y.yerlesen != y.toplam,
        "calisan": isler.calisan_is(),
        "son_isler": [i for i in isler.isleri_listele() if i.bilgi.get("cozum") == y.cozum.kimlik][:5],
    })


def excel(request, kimlik):
    y = _cozum(kimlik)
    ep = program_olustur(y)
    if ep.hatalar:
        raise Http404("Program hatalı; önce önizlemedeki hataları giderin.")
    f = tempfile.NamedTemporaryFile(suffix=".xlsx")
    excel_yaz(ep, f.name)
    f.seek(0)
    return FileResponse(f, as_attachment=True, filename=f"eokul_program_{y.cozum.calisma}.xlsx")


@require_POST
def baslat(request, kimlik):
    y = _cozum(kimlik)
    ep = program_olustur(y)
    zorla = request.POST.get("zorla") == "1"
    if ep.hatalar or y.yerlesen != y.toplam:
        messages.error(request, "Program hatalı ya da eksik; giriş başlatılmadı.")
        return redirect("eokul:onizleme", kimlik=kimlik)
    if y.cozum.gecersiz and not zorla:
        messages.error(request, "Bu çözüm GECERSIZ olarak işaretli; başlatmak için onay kutusunu işaretleyin.")
        return redirect("eokul:onizleme", kimlik=kimlik)
    if request.POST.get("kapsam") == "hepsi":
        subeler = None
    else:
        subeler = [s for s in request.POST.getlist("sube") if s in ep.subeler]
        if not subeler:
            messages.error(request, "En az bir şube seçin.")
            return redirect("eokul:onizleme", kimlik=kimlik)
    try:
        i = isler.baslat(y.cozum.kimlik, subeler, zorla)
    except RuntimeError as e:
        messages.error(request, str(e))
        return redirect("eokul:onizleme", kimlik=kimlik)
    return redirect("eokul:is", kimlik=i.kimlik)


def is_sayfasi(request, kimlik):
    i = _is(kimlik)
    c = cozum_getir(i.bilgi.get("cozum", ""))
    return render(request, "eokul/is.html", {
        "is": i, "y": yukle(c) if c else None, "turler": TURLER, "sayfa": "eokul",
    })


def is_durumu(request, kimlik):
    i = _is(kimlik)
    return JsonResponse({
        "durum": i.durum, "bekleme": i.bekleme_mesaji, "bekleme_no": i.bekleme_no, "cikti": i.cikti()[-60000:],
        "sonuc": i.sonuc,
    })


@require_POST
def is_devam(request, kimlik):
    _is(kimlik).devam_et()
    return JsonResponse({"ok": True})


@require_POST
def is_durdur(request, kimlik):
    _is(kimlik).durdur()
    return JsonResponse({"ok": True})


def isler_sayfasi(request):
    return render(request, "eokul/isler.html", {
        "isler": isler.isleri_listele()[:50], "turler": TURLER, "sayfa": "eokul_isler",
    })
