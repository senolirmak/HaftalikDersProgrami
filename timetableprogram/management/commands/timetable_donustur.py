from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.donusum import DonusumRaporu, genel_gun_saat_kisitlarini_dagit, yer_tutuculari_kaldir
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ("Kaynak .fet'i değiştirmeden dönüştürülmüş yeni bir .fet yazar. "
            "Varsayılan: BOŞ yer tutucularını sil + genel min gün/min saat kısıtlarını öğretmenlere dağıt.")

    def add_arguments(self, parser):
        parser.add_argument("dosya")
        parser.add_argument("-o", "--cikti", help="Yeni .fet yolu (varsayılan: <ad>_timetableokul.fet, aynı dizinde)")
        parser.add_argument("--yer-tutucu-oneki", default="BOŞ")
        parser.add_argument("--yer-tutucu-birak", action="store_true", help="Yer tutucuları silme")
        parser.add_argument("--oncelik", choices=["gun", "saat"], default="gun",
                            help="Düşük yüklü öğretmende hangisi korunsun: gün sayısı mı, günlük saat mi")
        parser.add_argument("--genel-kisit-birak", action="store_true", help="Genel kısıtları dağıtma")

    def handle(self, *args, **o):
        kaynak = Path(o["dosya"]).resolve()
        hedef = Path(o["cikti"] or kaynak.with_name(f"{kaynak.stem}_timetableokul.fet")).resolve()
        if hedef == kaynak:
            raise CommandError("Çıktı yolu kaynakla aynı olamaz.")
        veri = oku(kaynak)
        rapor = DonusumRaporu()
        if not o["yer_tutucu_birak"]:
            yer_tutuculari_kaldir(veri, rapor, o["yer_tutucu_oneki"])
        if not o["genel_kisit_birak"]:
            genel_gun_saat_kisitlarini_dagit(veri, rapor, o["oncelik"])
        veri.kaydet(hedef)
        for s in rapor.satirlar:
            self.stdout.write(s)
        self.stdout.write(self.style.SUCCESS(f"Yazıldı: {hedef}"))
