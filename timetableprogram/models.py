"""
Okul Yönetim Sisteminden (nobet_proje) alınan öğretmen görevleri.

Öğretmenler FET'te adıyla tanındığı için kişi, Okul Yönetim'deki `Personel.adi_soyadi` ile
aynı yazımda ad olarak tutulur. Veri `manage.py okul_aktar` (ya da web'deki düğme) ile
aktif eğitim-öğretim yılı için topluca yenilenir; elle düzenlenmez.
"""

from django.db import models


class OkulVeriAktarimi(models.Model):
    zaman = models.DateTimeField(auto_now_add=True, verbose_name="Aktarım Zamanı")
    egitim_yili = models.CharField(max_length=9, verbose_name="Eğitim-Öğretim Yılı")
    okul_adi = models.CharField(max_length=200, blank=True, verbose_name="Okul Adı")
    donem = models.CharField(max_length=20, blank=True, verbose_name="Dönem")   # ör. "1. Dönem"
    kulup_sayisi = models.PositiveIntegerField(default=0)
    rehber_sayisi = models.PositiveIntegerField(default=0)
    ders_saati_sayisi = models.PositiveIntegerField(default=0)
    brans_sayisi = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-zaman"]
        verbose_name = "Okul Yönetim Aktarımı"
        verbose_name_plural = "Okul Yönetim Aktarımları"

    def __str__(self):
        return f"{self.egitim_yili} · {self.zaman:%d.%m.%Y %H:%M}"

    @classmethod
    def son(cls):
        return cls.objects.first()

    @property
    def baslik(self) -> str:
        """<Okul Adı> <Eğitim Öğretim Yılı> <Dönem> Haftalık Ders Programları"""
        return " ".join(x for x in (self.okul_adi, self.egitim_yili, self.donem, "Haftalık Ders Programları") if x)


class SosyalKulupDanismani(models.Model):
    egitim_yili = models.CharField(max_length=9, verbose_name="Eğitim-Öğretim Yılı")
    ogretmen = models.CharField(max_length=100, verbose_name="Öğretmen")
    kulup = models.CharField(max_length=150, verbose_name="Sosyal Kulüp")

    class Meta:
        ordering = ["egitim_yili", "ogretmen", "kulup"]
        verbose_name = "Sosyal Kulüp Danışmanı"
        verbose_name_plural = "Sosyal Kulüp Danışmanları"
        constraints = [models.UniqueConstraint(fields=["egitim_yili", "ogretmen", "kulup"],
                                               name="kulup_danismani_tekil")]

    def __str__(self):
        return f"{self.kulup} — {self.ogretmen} ({self.egitim_yili})"


class SinifRehberOgretmeni(models.Model):
    egitim_yili = models.CharField(max_length=9, verbose_name="Eğitim-Öğretim Yılı")
    sinif = models.CharField(max_length=10, verbose_name="Sınıf/Şube")   # FET grup adıyla aynı: "9/A"
    ogretmen = models.CharField(max_length=100, verbose_name="Rehber Öğretmen")

    class Meta:
        ordering = ["egitim_yili", "sinif"]
        verbose_name = "Sınıf Rehber Öğretmeni"
        verbose_name_plural = "Sınıf Rehber Öğretmenleri"
        constraints = [models.UniqueConstraint(fields=["egitim_yili", "sinif"], name="sinif_rehber_tekil")]

    def __str__(self):
        return f"{self.sinif} — {self.ogretmen} ({self.egitim_yili})"


class DersKisaAdi(models.Model):
    """Program tablolarında gösterilen kısa ders adları. Yönetim panelinden düzenlenir; tanımsız ders tam adıyla görünür."""

    ders_adi = models.CharField(max_length=200, unique=True, verbose_name="Ders Adı")
    kisa_ad = models.CharField(max_length=30, verbose_name="Kısa Ad")

    class Meta:
        ordering = ["ders_adi"]
        verbose_name = "Ders Kısa Adı"
        verbose_name_plural = "Ders Kısa Adları"

    def __str__(self):
        return f"{self.ders_adi} → {self.kisa_ad}"


class OgretmenBransi(models.Model):
    """Okul Yönetim'deki personel branşları; öğretmen programında branşa özel derslikleri süzmek için."""

    ogretmen = models.CharField(max_length=100, unique=True, verbose_name="Öğretmen")
    brans = models.CharField(max_length=50, verbose_name="Branş")

    class Meta:
        ordering = ["ogretmen"]
        verbose_name = "Öğretmen Branşı"
        verbose_name_plural = "Öğretmen Branşları"

    def __str__(self):
        return f"{self.ogretmen} ({self.brans})"


class DersSaati(models.Model):
    """Okul Yönetim'deki ders saatleri (başlangıç/bitiş); program tablosunun "Ders Saati" sütununda gösterilir."""

    no = models.PositiveSmallIntegerField(unique=True, verbose_name="Ders No")
    baslangic = models.TimeField(verbose_name="Başlangıç")
    bitis = models.TimeField(verbose_name="Bitiş")

    class Meta:
        ordering = ["no"]
        verbose_name = "Ders Saati"
        verbose_name_plural = "Ders Saatleri"

    def __str__(self):
        return f"{self.no}. Ders {self.aralik}"

    @property
    def aralik(self) -> str:
        return f"{self.baslangic:%H.%M}-{self.bitis:%H.%M}"


class Yayin(models.Model):
    """Kabul edilmiş bir çözümün Okul Yönetim sunucusuna gönderilmesi (ya da paket olarak indirilmesi)."""

    GONDERIM, INDIRME = "gonderim", "indirme"
    zaman = models.DateTimeField(auto_now_add=True, verbose_name="Zaman")
    cozum = models.CharField(max_length=300, verbose_name="Çözüm")
    uygulama_tarihi = models.DateField(verbose_name="Uygulama Tarihi")
    islem = models.CharField(max_length=10, choices=((GONDERIM, "Sunucuya gönderildi"), (INDIRME, "Paket indirildi")))
    basarili = models.BooleanField(default=False)
    sunucu_id = models.PositiveIntegerField(null=True, blank=True, verbose_name="Sunucudaki Kayıt")
    mesaj = models.TextField(blank=True)

    class Meta:
        ordering = ["-zaman"]
        verbose_name = "Yayın"
        verbose_name_plural = "Yayınlar"

    def __str__(self):
        return f"{self.cozum} → {self.uygulama_tarihi:%d.%m.%Y} ({self.get_islem_display()})"
