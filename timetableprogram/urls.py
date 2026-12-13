from django.urls import path, re_path

from . import views

app_name = "timetableprogram"

# kimlik eğik çizgi içerir (timetable_ciktilar'a göre çözüm dizini); sonekli kalıplar genel olandan önce gelmeli.
TUR = r"(?P<tur>ogretmen|sinif|derslik)"

urlpatterns = [
    path("okul-guncelle/", views.okul_guncelle, name="okul_guncelle"),
    re_path(r"^fet-ac/(?P<kimlik>.+)/$", views.fet_ac, name="fet_ac"),
    re_path(rf"^cozum/(?P<kimlik>.+)/liste/{TUR}/$", views.liste, name="liste"),
    re_path(rf"^cozum/(?P<kimlik>.+)/program/{TUR}/$", views.program, name="program"),
    re_path(rf"^cozum/(?P<kimlik>.+)/yazdir/{TUR}/$", views.toplu, name="toplu"),
    re_path(r"^cozum/(?P<kimlik>.+)/yururluk/$", views.yururluk_kaydet, name="yururluk_kaydet"),
    re_path(r"^cozum/(?P<kimlik>.+)/nobet-cizelgesi/$", views.nobet_cizelgesi, name="nobet_cizelgesi"),
    re_path(r"^cozum/(?P<kimlik>.+)/tebligat/$", views.tebligat, name="tebligat"),
    re_path(r"^cozum/(?P<kimlik>.+)/tebligat-sinif/$", views.tebligat_sinif, name="tebligat_sinif"),
    re_path(r"^cozum/(?P<kimlik>.+)/yayina-al/$", views.yayina_al, name="yayina_al"),
    re_path(r"^cozum/(?P<kimlik>.+)/denetim/$", views.denetim, name="denetim"),
    path("cozum/<path:kimlik>/", views.liste, {"tur": "ogretmen"}, name="cozum"),
]
