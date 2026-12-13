from django.urls import path, re_path

from . import views

app_name = "eokul"

urlpatterns = [
    path("isler/", views.isler_sayfasi, name="isler"),
    path("is/<str:kimlik>/", views.is_sayfasi, name="is"),
    path("is/<str:kimlik>/durum/", views.is_durumu, name="is_durumu"),
    path("is/<str:kimlik>/devam/", views.is_devam, name="is_devam"),
    path("is/<str:kimlik>/durdur/", views.is_durdur, name="is_durdur"),
    re_path(r"^cozum/(?P<kimlik>.+)/excel/$", views.excel, name="excel"),
    re_path(r"^cozum/(?P<kimlik>.+)/baslat/$", views.baslat, name="baslat"),
    re_path(r"^cozum/(?P<kimlik>.+)/$", views.onizleme, name="onizleme"),
]
