from django.contrib import messages
from django.http import HttpResponseRedirect
from django.urls import reverse

from .models import Calisma, Okul

# Uygulanmış çalışmada yazma (POST) işlemlerine izin verilen görünümler
SERBEST = {"calisma_durum", "uygula", "cozum_yeni_calisma"}   # yeni çalışma kaynağı değiştirmez
# Uygulanmış çalışmada da çalışan, çalışma verisini değiştirmeyen işlemler: (görünüm, islem).
# "Önerileri yenile" yalnız öneri satırlarını yeniden hesaplar; tablo, kısıt ve üretim verisine dokunmaz.
SALT_OKUNUR_ISLEMLER = {("iyilestirme", "oneriler"), ("whatsapp_gonder", "telefon")}   # telefon: program verisi değil


class UygulamaKilidi:
    """Uygulanan çalışmanın verisi (atama, kısıt, üretim...) değiştirilemez; önce uygulama geri alınmalı
    ya da çalışma kopyalanmalıdır."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        m = request.resolver_match
        if request.method != "POST" or not m or m.app_name != "timetablekopru" or m.url_name in SERBEST:
            return None
        if (m.url_name, request.POST.get("islem")) in SALT_OKUNUR_ISLEMLER:
            return None
        pk = view_kwargs.get("pk")
        if pk and Calisma.objects.filter(pk=pk, uygulama__isnull=False).exists():
            messages.error(request, "Bu çalışma uygulandı ve kilitli. Düzenlemek için Çözümler sayfasından uygulamayı "
                                    "geri alın ya da çalışmayı kopyalayıp yeni bir çalışma açın.")
            return HttpResponseRedirect(reverse("timetablekopru:cozumler", args=[pk]))
        return None


OKUL_SECIMI_MUAF = {"giris", "cikis", "okul_sec"}


def _okul_olustur_otomatik():
    """Tanımlı okul yoksa Okul Yönetim'den (salt okuma) okulu ve aktif eğitim yılı/dönemi alır; ulaşılamazsa
    okul_sec sayfası elle oluşturma formunu gösterir."""
    from .services.okul_kaydi import okul_aktar
    from timetableprogram.okul_yonetim import AktarimHatasi
    try:
        okul_aktar()
    except AktarimHatasi:
        pass


class OkulSecimi:
    """Giriş sonrası okul seçilmeden uygulama açılmaz. Seçilen okul oturumda (`okul_id`) tutulur; tek okul varsa
    otomatik seçilir. Bir çalışma yalnız kendi okulu seçiliyken açılır."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        m = request.resolver_match
        if not request.user.is_authenticated or not m or m.url_name in OKUL_SECIMI_MUAF or m.route.startswith("admin/"):
            return None
        okul_id = request.session.get("okul_id")
        if okul_id and not Okul.objects.filter(pk=okul_id).exists():
            okul_id = request.session.pop("okul_id", None) and None
        if not okul_id:
            if not Okul.objects.exists():
                _okul_olustur_otomatik()
            tek = list(Okul.objects.all()[:2])
            if len(tek) == 1:
                request.session["okul_id"] = okul_id = tek[0].pk
            else:
                return HttpResponseRedirect(f"{reverse('okul_sec')}?next={request.get_full_path()}")
        request.okul = Okul.objects.get(pk=okul_id)
        pk = view_kwargs.get("pk")
        if m.app_name == "timetablekopru" and pk and not Calisma.objects.filter(pk=pk, okul_id=okul_id).exists():
            messages.error(request, "Bu çalışma seçili okula ait değil.")
            return HttpResponseRedirect(reverse("timetablekopru:baslangic"))
        return None
