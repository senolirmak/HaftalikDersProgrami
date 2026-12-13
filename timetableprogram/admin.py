from django.contrib import admin

from .models import DersKisaAdi, DersSaati, OgretmenBransi, OkulVeriAktarimi, SinifRehberOgretmeni, SosyalKulupDanismani


@admin.register(OkulVeriAktarimi)
class OkulVeriAktarimiAdmin(admin.ModelAdmin):
    list_display = ("zaman", "egitim_yili", "kulup_sayisi", "rehber_sayisi", "ders_saati_sayisi", "brans_sayisi")


@admin.register(SosyalKulupDanismani)
class SosyalKulupDanismaniAdmin(admin.ModelAdmin):
    list_display = ("ogretmen", "kulup", "egitim_yili")
    list_filter = ("egitim_yili", "kulup")
    search_fields = ("ogretmen", "kulup")


@admin.register(SinifRehberOgretmeni)
class SinifRehberOgretmeniAdmin(admin.ModelAdmin):
    list_display = ("sinif", "ogretmen", "egitim_yili")
    list_filter = ("egitim_yili",)
    search_fields = ("ogretmen", "sinif")


@admin.register(DersKisaAdi)
class DersKisaAdiAdmin(admin.ModelAdmin):
    list_display = ("ders_adi", "kisa_ad")
    list_editable = ("kisa_ad",)
    search_fields = ("ders_adi", "kisa_ad")


@admin.register(DersSaati)
class DersSaatiAdmin(admin.ModelAdmin):
    list_display = ("no", "baslangic", "bitis")


@admin.register(OgretmenBransi)
class OgretmenBransiAdmin(admin.ModelAdmin):
    list_display = ("ogretmen", "brans")
    list_filter = ("brans",)
    search_fields = ("ogretmen",)
