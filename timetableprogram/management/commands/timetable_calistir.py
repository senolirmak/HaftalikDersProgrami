import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.core.management.base import BaseCommand

from timetableprogram.timetable.calistirici import calistir
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = "fet-cl ile .fet dosyasından ders programı üretir ve sonucu özetler."

    def add_arguments(self, parser):
        parser.add_argument("dosya", help=".fet dosyasının yolu")
        parser.add_argument("-s", "--sure", type=int, default=600, help="Süre sınırı, saniye (varsayılan 600)")
        parser.add_argument("-o", "--cikti", help="Çıktı dizini (varsayılan: settings.TIMETABLE_CALISMA_DIZINI/<ad>_<zaman>)")
        parser.add_argument("--html", action="store_true", help="HTML tabloları da üret (FET arayüzündeki gibi)")
        parser.add_argument("--nobet", help="Nöbet çizelgesi .xlsx: sonuçta saat bazlı boş nöbetçi raporu")
        parser.add_argument("-p", "--paralel", type=int, default=1,
                            help="Farklı rastgele tohumlarla aynı anda N çalıştırma; en iyisi raporlanır")

    def handle(self, *args, **o):
        veri = oku(o["dosya"])
        self.stdout.write(f"fet-cl başlatılıyor (süre sınırı {o['sure']} sn)...")
        n = max(1, o["paralel"])
        if n == 1:
            s = calistir(o["dosya"], sure_siniri=o["sure"], cikti_dizini=o["cikti"], html=o["html"])
        else:
            from django.conf import settings
            from datetime import datetime
            kok = Path(o["cikti"] or Path(settings.TIMETABLE_CALISMA_DIZINI) /
                       f"{Path(o['dosya']).stem}_{datetime.now():%Y%m%d_%H%M%S}")

            def bir(i):
                tohum = tuple(random.randint(1, 4_000_000_000) for _ in range(6))
                return calistir(o["dosya"], sure_siniri=o["sure"], cikti_dizini=kok / f"p{i + 1}",
                                html=o["html"], tohum=tohum)

            with ThreadPoolExecutor(n) as ex:
                sonuclar = list(ex.map(bir, range(n)))
            for i, r in enumerate(sonuclar, 1):
                self.stdout.write(f"  p{i}: {r.durum:10} {r.yerlesen_sayisi}/{len(veri.aktif_etkinlikler)}  {r.sure_sn:.0f} sn")
            s = max(sonuclar, key=lambda r: (r.basarili, r.yerlesen_sayisi))

        toplam = len(veri.aktif_etkinlikler)
        renk = self.style.SUCCESS if s.basarili else self.style.ERROR
        self.stdout.write(renk(
            f"Durum: {s.durum}  |  {s.yerlesen_sayisi}/{toplam} etkinlik yerleşti  |  {s.sure_sn:.0f} sn"))
        self.stdout.write(f"Çıktı dizini: {s.cikti_dizini}")
        if s.sonuc_dizini:
            self.stdout.write(f"Sonuç tabloları: {s.sonuc_dizini}")

        if not s.basarili:
            yerlesmeyen = [veri.etkinlik(i) for i, y in s.yerlesimler.items() if not y.gun]
            yerlesmeyen = [e for e in yerlesmeyen if e]
            if yerlesmeyen:
                self.stdout.write(self.style.WARNING(f"\nYerleşmeyen {len(yerlesmeyen)} etkinlik:"))
                for e in yerlesmeyen:
                    self.stdout.write(f"  {e.kisa()}")
                sayac = defaultdict(int)
                for e in yerlesmeyen:
                    for t in e.ogretmenler:
                        sayac[t] += 1
                self.stdout.write("\nYerleşmeyenlerde en çok geçen öğretmenler: " + ", ".join(
                    f"{t} ({n})" for t, n in sorted(sayac.items(), key=lambda x: -x[1])[:8]))
            if s.zor_etkinlikler_metni:
                self.stdout.write(self.style.WARNING("\nFET'in zor bulduğu etkinlik (difficult_activities.txt):"))
                self.stdout.write("\n".join(s.zor_etkinlikler_metni.splitlines()[:4]))
        elif s.yumusak_catismalar_metni:
            self.stdout.write("\nYumuşak çatışmalar (ilk satırlar):")
            self.stdout.write("\n".join(s.yumusak_catismalar_metni.splitlines()[:15]))

        if o["nobet"] and s.yerlesimler:
            self.nobet_raporu(veri, o["nobet"], s)

    def nobet_raporu(self, veri, xlsx, s):
        from timetableprogram.timetable.nobet import gunlere_gore, nobet_dagilimi, nobet_oku

        nobet = nobet_oku(xlsx)
        d = nobet_dagilimi(veri, nobet, s.yerlesimler)
        kisa = [h.split(".")[0] for h in veri.saatler]
        self.stdout.write(self.style.MIGRATE_HEADING("\n== Saat bazlı boş nöbetçi sayısı =="))
        self.stdout.write(f"{'Gün':10} " + " ".join(f"{k:>3}" for k in kisa) + "   en az")
        for gun in veri.gunler:
            if gun not in gunlere_gore(nobet):
                continue
            sayilar = [len(d["bos"][(gun, h)]) for h in veri.saatler]
            self.stdout.write(f"{gun:10} " + " ".join(f"{n:>3}" for n in sayilar) + f"   {min(sayilar):>4}")
        kural_disi = {t: n for t, n in d["ders_sayisi"].items() if not 3 <= n <= 4}
        if kural_disi:
            self.stdout.write(self.style.WARNING(
                "Nöbet gününde 3-4 ders dışında kalanlar (kısmi programda yerleşmemiş dersler olabilir): "
                + ", ".join(f"{t} ({n})" for t, n in kural_disi.items())))
