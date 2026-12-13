from django.urls import path

from . import views

app_name = "yedekle"

urlpatterns = [
    path("yedekleme/", views.yedekleme, name="yedekleme"),
    path("yedekleme/indir/<str:ad>", views.yedek_indir, name="yedek_indir"),
]
