from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.hazirla import YapilandirmaHatasi, hazirla


class Command(BaseCommand):
    help = ("kurallar.json'daki tüm kuralları (genel, öğretmen, nöbet, derslik) kaynak .fet'e uygular, "
            "ön kontrolleri yapar; --calistir ile fet-cl'de dener ve nöbet raporu verir.")

    def add_arguments(self, parser):
        parser.add_argument("yapilandirma", nargs="?", default="kurallar/kurallar.json")
        parser.add_argument("-k", "--kaynak", help="Kaynak .fet (yapılandırmadaki 'kaynak'ı geçersiz kılar)")
        parser.add_argument("-o", "--cikti", help="Çıktı .fet (varsayılan: ~/tmp/timetable_calismalar/<ad>_hazir.fet)")
        parser.add_argument("--calistir", action="store_true", help="Hazırlanan dosyayı fet-cl ile çalıştır")
        parser.add_argument("-s", "--sure", type=int, default=300)
        parser.add_argument("-p", "--paralel", type=int, default=4)
        parser.add_argument("--zorla", action="store_true", help="Ön kontrolde HATA olsa da çalıştır")
        parser.add_argument("--ayrinti", action="store_true", help="Tüm dönüşüm adımlarını yazdır")

    def handle(self, *args, **o):
        try:
            s = hazirla(o["yapilandirma"], o["kaynak"], o["cikti"], cikti_koku=settings.TIMETABLE_CALISMA_DIZINI)
        except (YapilandirmaHatasi, ValueError, FileNotFoundError) as e:
            raise CommandError(str(e))

        for satir in s.rapor.satirlar:
            if o["ayrinti"] or not satir.startswith("  ") or "UYARI" in satir or "İSTİSNA" in satir:
                self.stdout.write(satir)
        aktif = s.veri.aktif_etkinlikler
        self.stdout.write(f"\nEtkinlik: {len(aktif)} ({sum(e.sure for e in aktif)} saat), "
                          f"zaman kısıtı: {sum(k.aktif for k in s.veri.zaman_kisitlari)}, "
                          f"mekân kısıtı: {sum(k.aktif for k in s.veri.mekan_kisitlari)}")
        for u in s.uyarilar:
            self.stdout.write(self.style.WARNING(f"[UYARI] {u}"))
        for h in s.hatalar:
            self.stdout.write(self.style.ERROR(f"[HATA] {h}"))
        renk = self.style.SUCCESS if not s.hatalar else self.style.ERROR
        self.stdout.write(renk(f"Ön kontrol: {len(s.hatalar)} hata, {len(s.uyarilar)} uyarı"))
        self.stdout.write(self.style.SUCCESS(f"Yazıldı: {s.hedef}"))

        if o["calistir"]:
            if s.hatalar and not o["zorla"]:
                raise CommandError("Ön kontrolde hata var; fet-cl çalıştırılmadı (yine de denemek için --zorla).")
            yap_nobet = None
            if s.nobet:
                from timetableprogram.timetable.hazirla import _yol, yapilandirma_oku
                yap, kok = yapilandirma_oku(o["yapilandirma"])
                yap_nobet = str(_yol(yap["nobet"]["dosya"], kok))
            self.stdout.write("")
            call_command("timetable_calistir", str(s.hedef), sure=o["sure"], paralel=o["paralel"],
                         nobet=yap_nobet, stdout=self.stdout._out)
