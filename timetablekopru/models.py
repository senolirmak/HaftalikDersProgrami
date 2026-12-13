"""
FET haftalık program hazırlama (timetablekopru) — veri modeli.

Her şey bir Çalışma'ya (haftalık program sürümü) bağlıdır. Veri burada tutulur; üretimde
`.fet` dosyasına çevrilir (services/timetable_disa.py), mevcut hazırlama hattından (kurallar.json:
nöbet, Cuma namazı, günlük yük) geçirilir ve fet-cl ile üretilir. Sonuç ProgramHucresi'ne
geri alınır. Tasarım: docs/tasarim/fet-arayuz.md.
"""

from __future__ import annotations

import re

from django.db import models
from django.utils import timezone

GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma"]
SAATLER = [f"{i}. Ders" for i in range(1, 9)]


def parcalar(blok: str) -> list[int]:
    """'2+2+1' -> [2, 2, 1]; boş/hatalı -> []"""
    if not blok:
        return []
    try:
        p = [int(x) for x in re.split(r"\s*\+\s*", blok.strip()) if x]
    except ValueError:
        return []
    return p if all(x > 0 for x in p) else []


def blok_metni(p: list[int]) -> str:
    return "+".join(str(x) for x in p)


def varsayilan_blok(saat: int) -> str:
    """Haftalık saat için önerilen blok yapısı: 1->1, 2->2, 3->2+1, 4->2+2, 5->2+2+1, 6->2+2+2 ..."""
    if saat <= 0:
        return ""
    return blok_metni([2] * (saat // 2) + ([1] if saat % 2 else []))


class Okul(models.Model):
    """Okul Yönetim'deki OkulBilgi kaydının yerel kopyası (timetablekopru_okul_aktar komutuyla eşitlenir)."""
    okul_kodu = models.CharField(max_length=20, blank=True, verbose_name="Okul kodu")
    ad = models.CharField(max_length=200, unique=True, verbose_name="Okul adı")
    mudur = models.CharField(max_length=100, blank=True, verbose_name="Okul müdürü")
    # Okul Yönetim'deki aktif eğitim yılı ve dönem (OkulBilgi); yeni çalışmalar buna bağlanır
    egitim_yili = models.CharField(max_length=9, blank=True, verbose_name="Aktif eğitim yılı")
    donem = models.CharField(max_length=20, blank=True, verbose_name="Aktif dönem")

    class Meta:
        ordering = ["ad"]
        verbose_name = "Okul"
        verbose_name_plural = "Okullar"

    def __str__(self):
        return self.ad

    def aktif_donemde_mi(self, calisma) -> bool:
        """Çalışma okulun aktif eğitim yılı ve dönemine ait mi? (aktif dönem tanımsızsa hepsi aktif sayılır)"""
        return (not self.egitim_yili or calisma.egitim_yili == self.egitim_yili) and (not self.donem or calisma.donem == self.donem)


ADRES_AYRILMIS = {"giris", "cikis", "okul", "eokul", "cozum", "admin", "static", "fet-ac", "okul-guncelle", "yedekleme"}


def kisa_ad_uret(ad: str, pk=None) -> str:
    """Çalışma adından adres adı üretir (Türkçe harfler sadeleşir, en çok ~50 karakter, benzersiz).
    Yalnız rakamdan oluşmaz (çalışma numarasıyla karışmasın) ve diğer adreslerle çakışmaz."""
    import re as _re
    from django.utils.text import slugify
    cevir = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    taban = slugify(ad.translate(cevir).replace("_", "-"))[:50].strip("-") or "calisma"
    if taban.isdigit() or taban in ADRES_AYRILMIS:
        taban = f"calisma-{taban}"
    ad_, n = taban, 1
    while Calisma.objects.filter(kisa_ad=ad_).exclude(pk=pk).exists():
        n += 1
        ad_ = f"{taban}-{n}"
    return ad_


class Calisma(models.Model):
    DURUMLAR = [("taslak", "Taslak"), ("yayinda", "Yayında"), ("arsiv", "Arşiv")]
    DONEMLER = [("1. Dönem", "1. Dönem"), ("2. Dönem", "2. Dönem")]

    okul = models.ForeignKey(Okul, null=True, on_delete=models.PROTECT, related_name="calismalar", verbose_name="Okul")
    ad = models.CharField(max_length=150, verbose_name="Program adı")
    # Adreslerde çalışma numarası yerine görünen kısa ad (örn. /aralik-2026-program/cozumler/). Boşsa addan üretilir.
    kisa_ad = models.SlugField(max_length=60, unique=True, blank=True, verbose_name="Adres adı")
    egitim_yili = models.CharField(max_length=9, verbose_name="Eğitim yılı")
    donem = models.CharField(max_length=20, choices=DONEMLER, default="1. Dönem", verbose_name="Dönem")
    durum = models.CharField(max_length=10, choices=DURUMLAR, default="taslak")
    not_metni = models.CharField(max_length=200, blank=True, verbose_name="Kısa not")
    kaynak_calisma = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="kopyalar", verbose_name="Kaynak çalışma")
    kaynak_fet = models.CharField(max_length=500, blank=True, verbose_name="İçe aktarılan .fet")
    kurum_adi = models.CharField(max_length=200, blank=True)
    gunler = models.JSONField(default=list)
    saatler = models.JSONField(default=list)
    olusturma = models.DateTimeField(auto_now_add=True)
    degisiklik = models.DateTimeField(auto_now=True)
    # Kısıt / nöbet / Cuma namazı ayarlarının son değişiklik zamanı (services/kural_izleme: sinyallerle güncellenir);
    # sürmekte olan ya da biten iyileştirme işinin kurallarından sonra değişiklik yapıldı mı diye karşılaştırılır
    kural_degisiklik = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-degisiklik"]
        verbose_name = "Çalışma"
        verbose_name_plural = "Çalışmalar"

    def __str__(self):
        return self.ad

    def save(self, *a, **k):
        if not self.kisa_ad:
            self.kisa_ad = kisa_ad_uret(self.ad, self.pk)
        if not self.gunler:
            self.gunler = list(GUNLER)
        if not self.saatler:
            self.saatler = list(SAATLER)
        super().save(*a, **k)

    @property
    def saat_nolari(self) -> list[int]:
        return [int(m.group(1)) if (m := re.match(r"\s*(\d+)", s)) else i + 1 for i, s in enumerate(self.saatler)]

    def saat_adi(self, no: int) -> str:
        return dict(zip(self.saat_nolari, self.saatler)).get(no, f"{no}. Ders")

    @property
    def slot_sayisi(self) -> int:
        return len(self.gunler) * len(self.saatler)

    @property
    def asil_uretim(self):
        return self.calistirmalar.filter(rol="asil").first()

    @property
    def catallar(self):
        return self.calistirmalar.filter(rol="catal")

    @property
    def uygulandi(self) -> bool:
        return hasattr(self, "uygulama")

    @property
    def asama(self) -> str:
        """Yaşam döngüsü: hazırlık (veri/kısıt/ayar) → üretim (üretim, iyileştirme) → uygulandı (okulda uygulanan)."""
        if self.uygulandi:
            return "uygulandi"
        return "uretim" if self.calistirmalar.exists() else "hazirlik"

    def dokun(self):
        """Alt kayıt değişince 'son değişiklik' güncellensin."""
        Calisma.objects.filter(pk=self.pk).update(degisiklik=models.functions.Now())


class Sube(models.Model):
    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="subeler")
    ad = models.CharField(max_length=20)                 # FET grup adı: "9/A"
    duzey = models.PositiveSmallIntegerField()           # 9..12
    yil_adi = models.CharField(max_length=30, blank=True)  # FET yıl adı: "9. Sınıf"

    class Meta:
        ordering = ["duzey", "ad"]
        constraints = [models.UniqueConstraint(fields=["calisma", "ad"], name="fk_sube_tekil")]
        verbose_name = "Şube"
        verbose_name_plural = "Şubeler"

    def __str__(self):
        return self.ad


class Derslik(models.Model):
    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="derslikler")
    ad = models.CharField(max_length=50)
    kapasite = models.PositiveIntegerField(default=40)
    sanal = models.BooleanField(default=False, help_text="Gerçek derslik kümelerinden oluşan sanal derslik")
    gercek_kumeler = models.JSONField(default=list, blank=True)   # sanal: [["GS-1","GS-2"], ["MZ-1"]]
    aciklama = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["sanal", "ad"]
        constraints = [models.UniqueConstraint(fields=["calisma", "ad"], name="fk_derslik_tekil")]
        verbose_name = "Derslik"
        verbose_name_plural = "Derslikler"

    def __str__(self):
        return self.ad


class CalismaOgretmen(models.Model):
    GOREVLER = [("kadrolu", "Kadrolu"), ("ucretli", "Ücretli"), ("gorevlendirme", "Görevlendirme"),
                ("mudur_yrd", "Müdür Yrd."), ("mudur", "Müdür")]
    NOBET_TUTMAZ_GOREVLER = ("ucretli", "mudur_yrd", "mudur")
    IDARECI_GOREVLER = ("mudur", "mudur_yrd")   # günlük en az ders kuralından muaf (2 saatlik gün olağan)

    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="ogretmenler")
    ad = models.CharField(max_length=100, verbose_name="Ad soyad")   # FET öğretmen adı = Okul Yönetim adi_soyadi
    kisa_ad = models.CharField(max_length=30, blank=True, verbose_name="FET kısa adı")
    brans = models.CharField(max_length=100, blank=True, verbose_name="Branş")
    gorev = models.CharField(max_length=20, choices=GOREVLER, default="kadrolu", verbose_name="Görev / kadro")
    maks_saat = models.PositiveSmallIntegerField(default=30, verbose_name="Maks. haftalık saat")
    sut_izni = models.BooleanField(default=False, verbose_name="Süt izni")
    nobet_muaf = models.BooleanField(default=False, verbose_name="Nöbetten muaf (elle)")
    cinsiyet = models.CharField(max_length=1, blank=True, choices=[("E", "Erkek"), ("K", "Kadın")])
    personel_durum = models.CharField(max_length=40, blank=True, verbose_name="Okul Yönetim durumu")
    okul_yonetimde = models.BooleanField(default=False, help_text="Okul Yönetim personel listesinde bulundu")
    telefon = models.CharField(max_length=20, blank=True, verbose_name="Cep telefonu",
                               help_text="WhatsApp ile program göndermek için; yalnız bu sunucuda tutulur")
    derslik = models.ForeignKey("Derslik", null=True, blank=True, on_delete=models.SET_NULL, related_name="sabit_ogretmenler",
                                verbose_name="Sabit derslik",
                                help_text="Boş: branş dersliklerinden biri (Müzik → MZ-N, Görsel Sanatlar → GS-N)")

    class Meta:
        ordering = ["ad"]
        constraints = [models.UniqueConstraint(fields=["calisma", "ad"], name="fk_ogretmen_tekil")]
        verbose_name = "Çalışma öğretmeni"
        verbose_name_plural = "Çalışma öğretmenleri"

    def __str__(self):
        return self.ad

    @property
    def kisa(self) -> str:
        """Tablolarda gösterilen kısa ad: FET kısa adı, yoksa 'Ö.SÖN' (ad baş harfleri + soyadın ilk 3 harfi)."""
        if self.kisa_ad:
            return self.kisa_ad
        p = self.ad.split()
        return ("".join(x[0] for x in p[:-1]) + "." + p[-1][:3]) if len(p) > 1 else self.ad[:5]

    @property
    def muafiyet_nedeni(self) -> str:
        if self.gorev in self.NOBET_TUTMAZ_GOREVLER:
            return self.get_gorev_display()
        if self.sut_izni:
            return "Süt izni"
        if self.nobet_muaf:
            return "Elle muaf"
        return ""

    @property
    def nobet_tutar(self) -> bool:
        return not self.muafiyet_nedeni


class TTKEslesme(models.Model):
    """Branş ↔ ders eşleştirmesi (TTKB Öğretmenlik Alanları ve Ders Okutma Esasları). Çalışmadan bağımsızdır."""
    TURLER = [("asil", "Asıl"), ("ek", "Ek ders")]

    brans = models.CharField(max_length=100)
    ders = models.CharField(max_length=200)            # ders adı (FET'teki yazım)
    tur = models.CharField(max_length=4, choices=TURLER, default="asil")
    karar_no = models.CharField(max_length=60, blank=True)
    karar_tarihi = models.DateField(null=True, blank=True)
    kaynak = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["brans", "tur", "ders"]
        constraints = [models.UniqueConstraint(fields=["brans", "ders"], name="fk_ttk_tekil")]
        verbose_name = "TTK eşleştirmesi"
        verbose_name_plural = "TTK eşleştirmeleri"

    def __str__(self):
        return f"{self.brans} → {self.ders} ({self.get_tur_display()})"


class CalismaDers(models.Model):
    TURLER = [("zorunlu", "Zorunlu"), ("secmeli", "Seçmeli")]

    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="dersler")
    ad = models.CharField(max_length=200)
    kisa_ad = models.CharField(max_length=30, blank=True)
    tur = models.CharField(max_length=12, choices=TURLER, default="zorunlu")
    derslik = models.ForeignKey(Derslik, null=True, blank=True, on_delete=models.SET_NULL,
                                verbose_name="Derslik", help_text="Boş: şubenin kendi sınıfı")
    ortak = models.BooleanField(default=False, verbose_name="Ortak ders",
                                help_text="Bir şubeye birden çok öğretmen birlikte girer (ör. Görsel Sanatlar/Müzik)")

    class Meta:
        ordering = ["ad"]
        constraints = [models.UniqueConstraint(fields=["calisma", "ad"], name="fk_ders_tekil")]
        verbose_name = "Okul dersi"
        verbose_name_plural = "Okul dersleri"

    def __str__(self):
        return self.ad

    @property
    def gorunen_kisa(self) -> str:
        return self.kisa_ad or self.ad[:12]


class DersDuzeySaati(models.Model):
    ders = models.ForeignKey(CalismaDers, on_delete=models.CASCADE, related_name="duzeyler")
    duzey = models.PositiveSmallIntegerField()
    haftalik_saat = models.PositiveSmallIntegerField(default=0)
    blok_yapisi = models.CharField(max_length=30, blank=True)

    class Meta:
        ordering = ["duzey"]
        constraints = [models.UniqueConstraint(fields=["ders", "duzey"], name="fk_ders_duzey_tekil")]

    def __str__(self):
        return f"{self.ders} {self.duzey}: {self.haftalik_saat} ({self.blok_yapisi})"


class OgretmenDersYetkisi(models.Model):
    """Öğretmenin okutabildiği ders (TTK'dan otomatik ya da elle). Yalnız işaretliler atamada önerilir."""
    KAYNAKLAR = [("ttk", "TTK"), ("elle", "Elle"), ("atama", "Mevcut atama")]

    ogretmen = models.ForeignKey(CalismaOgretmen, on_delete=models.CASCADE, related_name="yetkiler")
    ders = models.ForeignKey(CalismaDers, on_delete=models.CASCADE, related_name="yetkiler")
    tur = models.CharField(max_length=4, choices=TTKEslesme.TURLER, default="asil")
    kaynak = models.CharField(max_length=6, choices=KAYNAKLAR, default="ttk")
    karar = models.CharField(max_length=200, blank=True)
    isaretli = models.BooleanField(default=True)

    class Meta:
        ordering = ["tur", "ders__ad"]
        constraints = [models.UniqueConstraint(fields=["ogretmen", "ders"], name="fk_yetki_tekil")]


class DersAtama(models.Model):
    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="atamalar")
    ogretmen = models.ForeignKey(CalismaOgretmen, on_delete=models.CASCADE, related_name="atamalar")
    ders = models.ForeignKey(CalismaDers, on_delete=models.CASCADE, related_name="atamalar")
    sube = models.ForeignKey(Sube, null=True, blank=True, on_delete=models.CASCADE, related_name="atamalar",
                             help_text="Boş: öğrencisiz yer tutucu etkinlik")
    saat = models.PositiveSmallIntegerField()
    blok_yapisi = models.CharField(max_length=30, blank=True)
    derslik = models.ForeignKey(Derslik, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Boş: dersin dersliği")

    class Meta:
        ordering = ["ogretmen__ad", "ders__ad", "sube__duzey", "sube__ad"]
        constraints = [models.UniqueConstraint(fields=["ogretmen", "ders", "sube"], name="fk_atama_tekil")]
        verbose_name = "Ders ataması"
        verbose_name_plural = "Ders atamaları"

    def __str__(self):
        return f"{self.ogretmen} | {self.ders} | {self.sube or '-'} | {self.saat}"

    @property
    def parcalar(self) -> list[int]:
        p = parcalar(self.blok_yapisi)
        return p if sum(p) == self.saat else parcalar(varsayilan_blok(self.saat))

    @property
    def etkin_derslik(self):
        return self.derslik or self.ders.derslik


class AtanmamisDers(models.Model):
    """Öğretmeni olmayan şube dersi (havuz): öğretmenden kaldırılan atama buraya düşer, başka öğretmene atanınca
    silinir. .fet'e yazılmaz; ön kontrolde uyarı olarak görünür."""
    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="atanmamislar")
    ders = models.ForeignKey(CalismaDers, on_delete=models.CASCADE, related_name="atanmamislar")
    sube = models.ForeignKey(Sube, on_delete=models.CASCADE, related_name="atanmamislar")
    saat = models.PositiveSmallIntegerField()
    blok_yapisi = models.CharField(max_length=30, blank=True)
    derslik = models.ForeignKey(Derslik, null=True, blank=True, on_delete=models.SET_NULL)
    onceki_ogretmen = models.CharField(max_length=150, blank=True)
    olusturma = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sube__duzey", "sube__ad", "ders__ad"]
        verbose_name = "Atanmamış ders"
        verbose_name_plural = "Atanmamış dersler"

    def __str__(self):
        return f"{self.ders} | {self.sube} | {self.saat} (önce: {self.onceki_ogretmen or '-'})"


class Kisit(models.Model):
    KATEGORILER = [("ogretmen", "Öğretmen"), ("sube", "Şube"), ("ders", "Ders-etkinlik"), ("derslik", "Derslik")]

    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="kisitlar")
    kategori = models.CharField(max_length=10, choices=KATEGORILER)
    tur = models.CharField(max_length=40)              # services/kisitlar.py KATALOG anahtarı
    kapsam = models.JSONField(default=dict, blank=True)
    agirlik = models.FloatField(default=100)
    aktif = models.BooleanField(default=True)
    aciklama = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["kategori", "tur", "id"]
        verbose_name = "Kısıt"
        verbose_name_plural = "Kısıtlar"

    def __str__(self):
        return f"{self.tur} {self.kapsam}"


class NobetAyari(models.Model):
    calisma = models.OneToOneField(Calisma, on_delete=models.CASCADE, related_name="nobet_ayari")
    gunluk_nobetci = models.PositiveSmallIntegerField(default=10, verbose_name="Günlük nöbetçi sayısı")
    min_ders = models.PositiveSmallIntegerField(default=3, verbose_name="Nöbet günü en az ders")
    max_ders = models.PositiveSmallIntegerField(default=4, verbose_name="Nöbet günü en fazla ders")
    en_az_bos = models.PositiveSmallIntegerField(default=4, verbose_name="Her saatte en az boş nöbetçi")
    en_az_bos_saat = models.JSONField(default=dict, blank=True)     # {"7": 3, "8": 3}
    en_az_bos_gun_saat = models.JSONField(default=dict, blank=True)  # {"Cuma": {"6": 3, "8": 1}}: gün+saat istisnası (eşiğin altı)
    yasak_gunler = models.JSONField(default=dict, blank=True)       # {"AD SOYAD": ["Cuma"]}
    istisnalar = models.JSONField(default=dict, blank=True)         # {"AD SOYAD": [3, 5]}
    namaza_gidene_cuma_yok = models.BooleanField(default=True, verbose_name="Cuma namazına gidene Cuma nöbeti yok")
    namaz_cuma_yumusak = models.BooleanField(
        default=True, verbose_name="Namaza gidene Cuma nöbeti yalnız mümkünse verilmesin (yumuşak)",
        help_text="Açıkken dağıtım Cuma'dan kaçınır ama gerekirse verir; namaz saatleri nöbet günü de kapalı kalır")
    otomatik_dagit = models.BooleanField(default=False,
                                         verbose_name="Üretimden sonra nöbet çizelgesini otomatik dağıt (adil sırayla)")
    aktif = models.BooleanField(default=True, verbose_name="Nöbet kuralları üretimde uygulansın")

    NAMAZ_CUMA = [("serbest", "verilebilir"), ("yumusak", "mümkünse verilmesin"), ("kesin", "verilmesin")]

    @property
    def namaz_cuma(self) -> str:
        """Namaza gidene Cuma nöbeti: serbest / yumusak (kaçınılır) / kesin (yasak)."""
        if not self.namaza_gidene_cuma_yok:
            return "serbest"
        return "yumusak" if self.namaz_cuma_yumusak else "kesin"

    @property
    def namaz_cuma_kesin(self) -> bool:
        return self.namaz_cuma == "kesin"


class NobetGorevi(models.Model):
    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="nobet_gorevleri")
    ogretmen = models.ForeignKey(CalismaOgretmen, on_delete=models.CASCADE, related_name="nobetler")
    gun = models.CharField(max_length=20)
    yer = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["gun", "ogretmen__ad"]
        constraints = [models.UniqueConstraint(fields=["calisma", "ogretmen"], name="fk_nobet_tekil")]


class CumaNamaziAyari(models.Model):
    GECERLILIK = [("kis", "Kış saati"), ("tum", "Tüm yıl")]

    calisma = models.OneToOneField(Calisma, on_delete=models.CASCADE, related_name="cuma_ayari")
    aktif = models.BooleanField(default=True)
    gun = models.CharField(max_length=20, default="Cuma")
    kapali_saatler = models.JSONField(default=list, blank=True)     # [5, 6]
    gecerlilik = models.CharField(max_length=3, choices=GECERLILIK, default="kis")
    personel = models.ManyToManyField(CalismaOgretmen, blank=True, related_name="cuma_namazi")


class UretimCalistirmasi(models.Model):
    DURUMLAR = [("bekliyor", "Bekliyor"), ("suruyor", "Sürüyor"), ("bitti", "Bitti"), ("takildi", "Takıldı"),
                ("durduruldu", "Durduruldu"), ("hata", "Hata")]

    # Rol: çalışmanın tek ASIL üretimi; yalnız asıldan türeyen ÇATALlar (kendi iyileştirmeleriyle); yerine geçilmiş
    # ESKİ üretimler (arşiv); nöbet SİMÜLASYONU (ders yoğunluğu kaynağı, asıl/çatal değil).
    ROLLER = [("asil", "Asıl üretim"), ("catal", "Çatal"), ("eski", "Eski"), ("simulasyon", "Nöbet simülasyonu")]

    calisma = models.ForeignKey(Calisma, on_delete=models.CASCADE, related_name="calistirmalar")
    rol = models.CharField(max_length=12, choices=ROLLER, default="eski")
    no = models.PositiveIntegerField(default=1)
    parametreler = models.JSONField(default=dict, blank=True)
    durum = models.CharField(max_length=12, choices=DURUMLAR, default="bekliyor")
    baslangic = models.DateTimeField(null=True, blank=True)
    bitis = models.DateTimeField(null=True, blank=True)
    cikti_klasoru = models.CharField(max_length=500, blank=True)
    pid = models.IntegerField(null=True, blank=True)
    metrikler = models.JSONField(default=dict, blank=True)          # {"denemeler": [...], "hazirlama": {...}}
    kaynak_calistirma = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name="yeniden_uretimler")
    secili_deneme = models.CharField(max_length=10, blank=True)    # İçe alınan deneme: "p1"
    kabul_cozum = models.CharField(max_length=300, blank=True)    # Onaylanınca timetable_ciktilar çözüm kimliği
    kabul_notu = models.CharField(max_length=200, blank=True)     # Çözümler sayfasında kullanıcının verdiği not/etiket
    kural_kaydi = models.JSONField(default=dict, blank=True, editable=False)   # Üretim başındaki kısıt/nöbet kuralları (services/kural_kaydi.py)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["calisma"], condition=models.Q(rol="asil"),
                                               name="fk_tek_asil_uretim")]
        verbose_name = "Üretim çalıştırması"
        verbose_name_plural = "Üretim çalıştırmaları"

    def __str__(self):
        return f"{self.calisma} · run {self.no}"


class UygulananCalisma(models.Model):
    """Çalışmanın yaşam döngüsünü bitiren kayıt: üretim/iyileştirme sonucu onaylanan ve okulda uygulanan çözüm.

    Bir çalışmanın en çok bir uygulaması olur; aynı eğitim yılı ve dönemde yalnız biri `aktif` kalır
    (yenisi uygulanınca öncekiler pasife düşer, kayıtları tarihçe olarak durur). Uygulanan çalışma kilitlidir:
    veri, kısıt, atama ve üretim düzenlemesi için önce uygulama geri alınır ya da çalışma kopyalanır."""

    calisma = models.OneToOneField(Calisma, on_delete=models.CASCADE, related_name="uygulama")
    calistirma = models.ForeignKey(UretimCalistirmasi, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="uygulamalar", verbose_name="Uygulanan üretim/iyileştirme")
    cozum_kimlik = models.CharField(max_length=300, verbose_name="Çözüm kimliği")
    ozet = models.JSONField(default=dict, blank=True,
                            help_text="Uygulama anındaki sayılar (etkinlik, ders saati, öğretmen...)")
    aktif = models.BooleanField(default=True, help_text="Eğitim yılı + dönem için geçerli (güncel) uygulama")
    uygulama_tarihi = models.DateTimeField(default=timezone.now)
    yururluk_tarihi = models.DateField(null=True, blank=True, verbose_name="Yürürlük tarihi",
                                       help_text="Haftalık programın okulda başlayacağı gün (Tebliğ yazılarındaki uygulama tarihi)")
    eokul_aktarim = models.DateTimeField(null=True, blank=True, verbose_name="e-Okul'a aktarıldı")
    not_metni = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-uygulama_tarihi"]
        verbose_name = "Uygulanan çalışma"
        verbose_name_plural = "Uygulanan çalışmalar"

    def __str__(self):
        return f"{self.calisma} · {'aktif' if self.aktif else 'pasif'}"


class ProgramHucresi(models.Model):
    calistirma = models.ForeignKey(UretimCalistirmasi, on_delete=models.CASCADE, related_name="hucreler")
    etkinlik_id = models.PositiveIntegerField()
    atama = models.ForeignKey(DersAtama, null=True, blank=True, on_delete=models.SET_NULL)
    parca = models.PositiveSmallIntegerField(default=0)            # atamanın kaçıncı blok parçası
    ogretmenler = models.CharField(max_length=300)                 # " + " ile ayrılmış
    sube = models.CharField(max_length=20, blank=True)
    ders = models.CharField(max_length=200)
    gun = models.CharField(max_length=20, blank=True)
    saat = models.CharField(max_length=20, blank=True)             # başlangıç saati adı
    sure = models.PositiveSmallIntegerField(default=1)
    derslik = models.CharField(max_length=100, blank=True)
    kilitli = models.BooleanField(default=False)
    degisti = models.BooleanField(default=False)                   # içe alımdan sonra elle/öneriyle taşındı

    class Meta:
        ordering = ["etkinlik_id"]
        constraints = [models.UniqueConstraint(fields=["calistirma", "etkinlik_id"], name="fk_hucre_tekil")]

    @property
    def ogretmen_listesi(self) -> list[str]:
        return [x for x in self.ogretmenler.split(" + ") if x]


class IyilestirmeOnerisi(models.Model):
    TURLER = [("yer_degistir", "Ders yer değiştir"), ("gun_birlestir", "Gün birleştir"),
              ("ayni_gun", "Aynı gün tekrar"), ("elle", "Elle düzenleme")]
    DURUMLAR = [("oneri", "Öneri"), ("uygulandi", "Uygulandı"), ("kilitlendi", "Kilitlendi"), ("eskidi", "Eskidi")]

    calistirma = models.ForeignKey(UretimCalistirmasi, on_delete=models.CASCADE, related_name="oneriler")
    tur = models.CharField(max_length=15, choices=TURLER)
    aciklama = models.CharField(max_length=400)
    degisiklik = models.JSONField(default=dict, blank=True)
    kazanc = models.IntegerField(default=0)                        # boşluk azalması vb.
    durum = models.CharField(max_length=12, choices=DURUMLAR, default="oneri")

    class Meta:
        ordering = ["durum", "-kazanc", "id"]
