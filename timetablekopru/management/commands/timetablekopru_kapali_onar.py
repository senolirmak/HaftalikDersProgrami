"""Hazırlanmış bir .fet'ten (çözüm dosyası) kurulmuş çalışmada nöbet günlerinde kaybolan kapalı saatleri geri koyar.

    python manage.py timetablekopru_kapali_onar 8 --fet cozum_data_and_timetable.fet --referans ders_programi.fet [--uygula]

--uygula verilmezse yalnız ne yapılacağını yazar.
"""

from django.core.management.base import BaseCommand, CommandError

from timetablekopru.models import Calisma
from timetablekopru.services.timetable_ice import kapalilari_onar


class Command(BaseCommand):
    help = "Nöbet adımının açtığı (kaybolan) öğretmen kapalı saatlerini çalışmaya geri koyar."

    def add_arguments(self, parser):
        parser.add_argument("calisma", type=int)
        parser.add_argument("--fet", required=True, help="Çalışmanın kurulduğu hazırlanmış/çözüm .fet")
        parser.add_argument("--referans", help="Asıl kaynak .fet (iz yoksa karşılaştırma için)")
        parser.add_argument("--uygula", action="store_true")

    def handle(self, *args, **o):
        c = Calisma.objects.filter(pk=o["calisma"]).first()
        if not c:
            raise CommandError(f"Çalışma {o['calisma']} yok")
        for satir in kapalilari_onar(c, o["fet"], o.get("referans"), o["uygula"]):
            self.stdout.write(satir)
        if not o["uygula"]:
            self.stdout.write(self.style.WARNING("Kuru çalıştırma: yazmak için --uygula ekleyin."))
