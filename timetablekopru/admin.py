from django.contrib import admin

from .models import Calisma, TTKEslesme, UretimCalistirmasi


@admin.register(Calisma)
class CalismaAdmin(admin.ModelAdmin):
    list_display = ("ad", "egitim_yili", "donem", "durum", "degisiklik")


@admin.register(TTKEslesme)
class TTKEslesmeAdmin(admin.ModelAdmin):
    list_display = ("brans", "ders", "tur", "karar_no", "kaynak")
    list_filter = ("brans", "tur")
    search_fields = ("brans", "ders")


@admin.register(UretimCalistirmasi)
class UretimAdmin(admin.ModelAdmin):
    list_display = ("calisma", "no", "durum", "baslangic", "bitis", "secili_deneme")
