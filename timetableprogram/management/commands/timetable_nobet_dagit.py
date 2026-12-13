import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.hazirla import _yol, etkin_yasak_gunler, yapilandirma_oku
from timetableprogram.timetable.nobet import nobet_oku
from timetableprogram.timetable.nobet_dagitim import dagit, excel_yaz, onar, yerleri_ata
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ("Nöbet günlerini yeniden dağıtır: gün başına nöbetçi sayısı ve öğretmenin tam kapalı günü korunur; "
            "en sıkışık ders saatlerindeki müsait öğretmen sayısı artırılır. Yeni nöbet Excel'i yazar.")

    def add_arguments(self, parser):
        parser.add_argument("yapilandirma", nargs="?", default="kurallar/kurallar.json")
        parser.add_argument("-o", "--cikti", help="Yeni nöbet .xlsx (varsayılan: ~/tmp/timetable_calismalar/NobetciListesi_yeni.xlsx)")
        parser.add_argument("--yasak", action="append", default=[], metavar="'AD SOYAD=Gün'",
                            help="Öğretmenin nöbet tutamayacağı gün (tekrarlanabilir)")
        parser.add_argument("--tekrar", type=int, default=30)
        parser.add_argument("--onar", action="store_true",
                            help="Eniyileme yapma; yalnızca yasak güne düşen nöbetçileri tek takasla düzelt")

    def handle(self, *args, **o):
        yap, kok = yapilandirma_oku(o["yapilandirma"])
        veri = oku(_yol(yap["kaynak"], kok))
        nobet = nobet_oku(_yol(yap["nobet"]["dosya"], kok))
        en_az_bos = yap["nobet"].get("en_az_bos", 4)
        ek_yasak = etkin_yasak_gunler(yap)
        for i in o["yasak"]:
            ad, gun = (x.strip() for x in i.rsplit("=", 1))
            ek_yasak.setdefault(ad, set()).add(gun)
        try:
            d = (onar(veri, nobet, en_az_bos=en_az_bos, ek_yasak=ek_yasak) if o["onar"]
                 else dagit(veri, nobet, en_az_bos=en_az_bos, ek_yasak=ek_yasak, tekrar=o["tekrar"]))
        except ValueError as e:
            raise CommandError(str(e))

        yasakli = {t: sorted(g) for t, g in d.yasak.items() if g}
        self.stdout.write(f"Yasak günler: {yasakli}")
        self.stdout.write(f"\nKullanılabilir öğretmen = müsait öğretmen − o günün boşta tutulan {en_az_bos} nöbetçisi "
                          f"(gereken ≥ {len(veri.gruplar)} sınıf)")
        saat_no = range(1, len(veri.saatler) + 1)
        for baslik, m in (("ESKİ", d.eski_musait), ("YENİ", d.musait)):
            self.stdout.write(f"\n{baslik:10} " + " ".join(f"{i:>3}" for i in saat_no) + "   en az")
            for g in veri.gunler:
                satir = [m[(g, i)] for i in saat_no]
                self.stdout.write(f"{g:10} " + " ".join(f"{x:>3}" for x in satir) + f"   {min(satir):>4}")
        en_kotu = lambda m: sorted(m.values())[:10]
        self.stdout.write(f"\nEn sıkışık 10 saat  eski: {en_kotu(d.eski_musait)}\n                    yeni: {en_kotu(d.musait)}")

        yeni = yerleri_ata(nobet, d.atama)
        self.stdout.write(f"\nNöbet günü değişen {len(d.degisenler)} öğretmen:")
        yer = {n.ogretmen: n.yer for n in yeni}
        eski_yer = {n.ogretmen: n.yer for n in nobet}
        for t in sorted(d.degisenler, key=lambda t: (veri.gunler.index(d.eski[t]), t)):
            self.stdout.write(f"  {t:26} {d.eski[t]:10} → {d.atama[t]:10} ({eski_yer[t]} → {yer[t]})")
        sayim = {g: sum(1 for x in d.atama.values() if x == g) for g in veri.gunler}
        self.stdout.write(f"Gün başına nöbetçi: {sayim}")

        hedef = Path(o["cikti"] or Path(settings.TIMETABLE_CALISMA_DIZINI) / "NobetciListesi_yeni.xlsx")
        excel_yaz(yeni, hedef)
        self.stdout.write(self.style.SUCCESS(f"Yazıldı: {hedef}"))
