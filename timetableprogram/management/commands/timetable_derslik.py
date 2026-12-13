from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.derslik import derslik_doluluk_kontrolu, derslikleri_uygula, yapilandirma_oku
from timetableprogram.timetable.donusum import DonusumRaporu
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = "Derslik yapılandırmasını (JSON) .fet'e işler: gerçek/sanal derslikler ve etkinlik-derslik atamaları."

    def add_arguments(self, parser):
        parser.add_argument("dosya", help="Kaynak .fet")
        parser.add_argument("yapilandirma", help="Derslik JSON (ör. kurallar/derslikler.json)")
        parser.add_argument("-o", "--cikti", help="Yeni .fet (varsayılan: <ad>_derslik.fet)")

    def handle(self, *args, **o):
        kaynak = Path(o["dosya"]).resolve()
        hedef = Path(o["cikti"] or kaynak.with_name(f"{kaynak.stem}_derslik.fet")).resolve()
        if hedef == kaynak:
            raise CommandError("Çıktı yolu kaynakla aynı olamaz.")
        veri = oku(kaynak)
        yap = yapilandirma_oku(o["yapilandirma"])
        rapor = DonusumRaporu()
        try:
            derslikleri_uygula(veri, yap, rapor)
        except ValueError as e:
            raise CommandError(str(e))
        for u in derslik_doluluk_kontrolu(veri, yap):
            self.stdout.write(self.style.ERROR(f"[HATA] {u}"))
        veri.kaydet(hedef)
        for s in rapor.satirlar:
            self.stdout.write(s)
        self.stdout.write(self.style.SUCCESS(f"Yazıldı: {hedef}"))
