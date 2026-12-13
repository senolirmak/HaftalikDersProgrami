import json

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.okul_yonetim import AktarimHatasi, disa_aktar, ice_aktar


class Command(BaseCommand):
    help = ("Okul Yönetim Sisteminden (nobet_proje) aktif eğitim yılının sosyal kulüp danışmanlarını ve "
            "sınıf rehber öğretmenlerini alır (yalnızca okur).")

    def add_arguments(self, parser):
        parser.add_argument("--json", metavar="DOSYA", help="Okul Yönetim yerine bu JSON dosyasından al")

    def handle(self, *args, **o):
        try:
            veri = json.load(open(o["json"], encoding="utf-8")) if o["json"] else disa_aktar()
        except AktarimHatasi as e:
            raise CommandError(str(e))
        a = ice_aktar(veri)
        self.stdout.write(self.style.SUCCESS(
            f"{a.egitim_yili}: {a.kulup_sayisi} kulüp danışmanlığı, {a.rehber_sayisi} sınıf rehber öğretmeni alındı."))
