from django.urls import path, register_converter

from . import views
from .converters import CalismaDonusturucu

register_converter(CalismaDonusturucu, "calisma")

app_name = "timetablekopru"

urlpatterns = [
    path("", views.baslangic, name="baslangic"),
    path("<calisma:pk>/", views.ana, name="ana"),
    path("<calisma:pk>/calisma/", views.calisma_durum, name="calisma_durum"),
    path("<calisma:pk>/uretim-iyilestirme/", views.uretim_iyilestirme, name="uretim_iyilestirme"),
    path("<calisma:pk>/cozumler/", views.cozumler, name="cozumler"),
    path("<calisma:pk>/cozumler/yeni-calisma/", views.cozum_yeni_calisma, name="cozum_yeni_calisma"),
    path("<calisma:pk>/cozumler/duzenle/", views.cozum_duzenle, name="cozum_duzenle"),
    path("<calisma:pk>/cozumler/sil/", views.cozum_sil, name="cozum_sil"),
    path("<calisma:pk>/cozumler/iyilestir/", views.cozum_iyilestir, name="cozum_iyilestir"),
    path("<calisma:pk>/uygula/", views.uygula, name="uygula"),
    path("<calisma:pk>/raporlar/", views.raporlar, name="raporlar"),
    path("<calisma:pk>/ogretmenler/", views.ogretmenler, name="ogretmenler"),
    path("<calisma:pk>/dersler/", views.dersler, name="dersler"),
    path("<calisma:pk>/atama/ogretmen/", views.atama_ogretmen, name="atama_ogretmen"),
    path("<calisma:pk>/atama/sube/", views.atama_sube, name="atama_sube"),
    path("<calisma:pk>/kisitlar/", views.kisitlar, name="kisitlar"),
    path("<calisma:pk>/ozel/", views.ozel, name="ozel"),
    path("<calisma:pk>/uretim/", views.uretim, name="uretim"),
    path("<calisma:pk>/uretim/<int:rid>/durum/", views.uretim_durum, name="uretim_durum"),
    path("<calisma:pk>/fet/", views.fet_indir, name="fet_indir"),
    path("<calisma:pk>/iyilestirme/<int:rid>/", views.iyilestirme, name="iyilestirme"),
    path("<calisma:pk>/iyilestirme/<int:rid>/denetim/", views.denetim, name="denetim"),
    path("<calisma:pk>/iyilestirme/<int:rid>/nobet/", views.nobet_cizelgesi, name="nobet_cizelgesi"),
    path("<calisma:pk>/iyilestirme/<int:rid>/program/", views.program, name="program"),
    path("<calisma:pk>/cozumler/whatsapp/", views.whatsapp_gonder, name="whatsapp_gonder"),
    path("<calisma:pk>/cozumler/whatsapp/zip/", views.whatsapp_zip, name="whatsapp_zip"),
    path("<calisma:pk>/cozumler/whatsapp/sinif.png", views.whatsapp_sinif_png, name="whatsapp_sinif_png"),
    path("<calisma:pk>/cozumler/whatsapp/sinif-zip/", views.whatsapp_sinif_zip, name="whatsapp_sinif_zip"),
    path("<calisma:pk>/cozumler/whatsapp/<int:oid>.png", views.whatsapp_png, name="whatsapp_png"),
]
