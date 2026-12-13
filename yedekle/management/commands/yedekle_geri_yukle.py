"""Yedekten geri yükleme (yeni kurulum ya da felaket sonrası): `manage.py yedekle_geri_yukle <yedek> [--evet]`.

<yedek>: yedek dizinindeki dosya adı ya da başka bir yerdeki dosya yolu (yedek dizinine kopyalanır).
Başka bir kullanıcının ev dizininden alınmış tam yedekte mutlak yollar otomatik bu kullanıcının ev dizinine uyarlanır
(eski yedekte bilgi yoksa `--yol-eski` verilir). Mevcut veri DEĞİŞİR; önce otomatik bir 'öncesi' yedeği alınır."""
import shutil
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from yedekle import servis as YD


class Command(BaseCommand):
    help = "Seçilen yedeği (veritabanı ya da tam) geri yükler."

    def add_arguments(self, parser):
        parser.add_argument("yedek", help="yedek dosya adı ya da dosya yolu")
        parser.add_argument("--evet", action="store_true", help="onay sorma")
        parser.add_argument("--yol-eski", help="yedekteki eski ev dizini öneki (örn. /home/kullanici/)")
        parser.add_argument("--yol-yeni", help="yeni ev dizini öneki (varsayılan: bu kullanıcının ev dizini)")

    def handle(self, *a, **o):
        kaynak = Path(o["yedek"]).expanduser()
        try:
            if kaynak.is_file():
                hedef = YD.dizin() / kaynak.name
                if kaynak.resolve() != hedef.resolve():
                    shutil.copyfile(kaynak, hedef)
                ad = hedef.name
            else:
                ad = o["yedek"]
            r = YD.dogrula(ad)
            eski = o["yol_eski"] or YD.arsiv_evi(ad)
            yeni = o["yol_yeni"] or Path.home().as_posix().rstrip("/") + "/"
            donusum = (eski, yeni) if eski and eski != yeni else None
            self.stdout.write(f"Yedek: {ad} ({r['tur']}); dosyalar: {r['dosyalar'] or '-'}")
            self.stdout.write(f"Yol dönüşümü: {donusum[0]} → {donusum[1]}" if donusum else "Yol dönüşümü yok.")
            if not o["evet"]:
                if input("Mevcut veri değiştirilecek. Devam? [e/H] ").strip().lower() != "e":
                    raise CommandError("İptal edildi.")
            oncesi = YD.geri_yukle(ad, donusum)
        except YD.YedekHatasi as e:
            raise CommandError(str(e))
        self.stdout.write(f"Geri yüklendi. Önceki veri: {oncesi.name}")
