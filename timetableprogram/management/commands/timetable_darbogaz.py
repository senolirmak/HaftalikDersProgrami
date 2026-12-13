from collections import Counter
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.darbogaz import calistir_hepsi, ikinci_tur_varyantlar, ucuncu_tur_varyantlar, varsayilan_varyantlar
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ("Hazırlanmış .fet'in kural gevşetilmiş varyantlarını fet-cl ile aynı koşullarda çalıştırır "
            "ve hangi kuralın kaç etkinliği engellediğini tablo olarak raporlar.")

    def add_arguments(self, parser):
        parser.add_argument("dosya", nargs="?", default=None,
                            help="Hazır .fet (varsayılan: ~/tmp/timetable_calismalar/*_hazir.fet en yenisi)")
        parser.add_argument("-s", "--sure", type=int, default=300)
        parser.add_argument("-t", "--tohum", type=int, default=2, help="Varyant başına çalıştırma sayısı")
        parser.add_argument("-j", "--es-zamanli", type=int, default=16, help="Aynı anda en fazla fet-cl")
        parser.add_argument("--takilan", action="append", default=[],
                            help="V7 için öğretmen adı (tekrarlanabilir). Verilmezse varsayılan liste.")
        parser.add_argument("--tur", type=int, default=1, choices=[1, 2, 3],
                            help="1: kural gevşetme varyantları; 2: --takilan öğretmenlerin kapalı saatlerini "
                                 "tek tek açma + nöbetçi boşluk istisnası; 3: 'farklı günlerde' kısıtını gevşetme (--sinif ile)")
        parser.add_argument("--sinif", action="append", default=[], help="Tur 3: takılan sınıf (tekrarlanabilir)")
        parser.add_argument("--sadece", help="Virgülle varyant adları/önekleri, ör. V0,V2,V6")

    def handle(self, *args, **o):
        kok = Path(settings.TIMETABLE_CALISMA_DIZINI)
        dosya = Path(o["dosya"]) if o["dosya"] else max(kok.glob("*_hazir.fet"), key=lambda p: p.stat().st_mtime)
        veri = oku(dosya)
        takilan = o["takilan"]
        if not takilan:
            raise CommandError("--takilan ile takılan öğretmenleri verin (tekrarlanabilir).")
        varyantlar = {1: lambda: varsayilan_varyantlar(takilan),
                      2: lambda: ikinci_tur_varyantlar(takilan),
                      3: lambda: ucuncu_tur_varyantlar(o["sinif"], takilan)}[o["tur"]]()
        if o["sadece"]:
            istenen = [x.strip() for x in o["sadece"].split(",")]
            varyantlar = [v for v in varyantlar if any(v.ad.startswith(i) for i in istenen)]
        cikti = kok / f"darbogaz_{datetime.now():%Y%m%d_%H%M%S}"
        self.stdout.write(f"Kaynak: {dosya}\nÇıktı: {cikti}\n{len(varyantlar)} varyant × {o['tohum']} tohum, "
                          f"{o['sure']} sn, aynı anda {o['es_zamanli']}")
        sonuclar = calistir_hepsi(dosya, varyantlar, cikti, o["sure"], o["tohum"], o["es_zamanli"])

        toplam = len(veri.aktif_etkinlikler)
        baz = next((vs.en_iyi.yerlesen_sayisi for vs in sonuclar if vs.varyant.ad.startswith("V0")), None)
        self.stdout.write("")
        self.stdout.write(f"{'Varyant':20} {'Değişen':>7} {'En iyi':>9} {'Tümü':>16} {'Fark':>5}  Açıklama")
        for vs in sonuclar:
            e = vs.en_iyi
            tumu = ",".join(str(s.yerlesen_sayisi) for s in vs.sonuclar)
            fark = f"{e.yerlesen_sayisi - baz:+d}" if baz is not None else ""
            durum = " ✔ TAM ÇÖZÜM" if e.basarili else ""
            self.stdout.write(f"{vs.varyant.ad:20} {vs.degisen:7d} {e.yerlesen_sayisi:>4}/{toplam} {tumu:>16} "
                              f"{fark:>5}  {vs.varyant.aciklama}{durum}")
        self.stdout.write("\nYerleşmeyen etkinlikler (varyantın en iyi çalıştırmasında):")
        for vs in sonuclar:
            e = vs.en_iyi
            ids = sorted(i for i, y in e.yerlesimler.items() if not y.gun)
            ozet = Counter(veri.etkinlik(i).ders for i in ids if veri.etkinlik(i))
            self.stdout.write(f"  {vs.varyant.ad:20} {len(ids):3d}: " + ", ".join(f"{d} ({n})" for d, n in ozet.most_common()))
            if e.basarili and e.sonuc_dizini:
                self.stdout.write(self.style.SUCCESS(f"     tam çözüm: {e.sonuc_dizini}"))
