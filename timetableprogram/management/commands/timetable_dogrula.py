from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.dogrulama import denetle, yerlesim_oku
from timetableprogram.timetable.hazirla import _yol, yapilandirma_oku
from timetableprogram.timetable.ogle import ogle_ayari
from timetableprogram.timetable.nobet import nobet_oku
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ("Üretilen programı FET'ten bağımsız denetler: çakışmalar, kapalı saatler, derslikler, gün/boşluk "
            "kısıtları, 'farklı günlerde', nöbet kuralları. Nöbet ayarları kurallar.json'dan okunur.")

    def add_arguments(self, parser):
        parser.add_argument("dosya", help="Programın üretildiği (hazır) .fet")
        parser.add_argument("sonuc", help="activities.xml ya da onu içeren sonuç dizini")
        parser.add_argument("-y", "--yapilandirma", default="kurallar/kurallar.json")

    def handle(self, *args, **o):
        veri = oku(o["dosya"])
        sonuc = Path(o["sonuc"])
        if sonuc.is_dir():
            adaylar = list(sonuc.glob("*_activities.xml"))
            if not adaylar:
                raise CommandError(f"{sonuc} içinde *_activities.xml yok")
            sonuc = adaylar[0]
        yap, kok = yapilandirma_oku(o["yapilandirma"])
        ny = yap.get("nobet") or {}
        nobet = nobet_oku(_yol(ny["dosya"], kok)) if ny else None
        d = denetle(veri, yerlesim_oku(sonuc), nobet, ny.get("min_ders", 3), ny.get("max_ders", 4),
                    ny.get("en_az_bos", 4),
                    {int(k): v for k, v in ny.get("en_az_bos_saat", {}).items() if not k.startswith("_")},
                    ogle_sonra=(ogle_ayari(yap) or {}).get("sonra"))
        for k, v in d.ozet.items():
            self.stdout.write(f"{k:28}: {v}")
        for b in d.bilgiler:
            self.stdout.write(f"[BİLGİ] {b}")
        for h in d.hatalar:
            self.stdout.write(self.style.ERROR(f"[HATA] {h}"))
        renk = self.style.SUCCESS if not d.hatalar else self.style.ERROR
        self.stdout.write(renk(f"Denetim: {len(d.hatalar)} zorunlu kural ihlali, {len(d.bilgiler)} yumuşak ihlal"))
