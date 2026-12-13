"""Zamanlanmış yedek: `manage.py yedekle_calistir [--tam] [--kopyala]` (systemd zamanlayıcısı bunu çağırır).
Hata olursa sıfırdan farklı çıkış verir; böylece systemd günlüğünde ve `systemctl --user status` çıktısında görünür."""
from django.core.management.base import BaseCommand, CommandError

from yedekle import servis as YD


class Command(BaseCommand):
    help = "Yedek alır (varsayılan veritabanı; --tam: dosyalarla birlikte), --kopyala: USB/başka bilgisayara kopyalar."

    def add_arguments(self, parser):
        parser.add_argument("--tam", action="store_true", help="Tam yedek (veritabanı + dosyalar)")
        parser.add_argument("--kopyala", action="store_true", help="Yedekten sonra ayarlı kopya hedeflerine kopyala")

    def handle(self, *a, **o):
        hatalar = []
        try:
            yol = YD.tam_al() if o["tam"] else YD.al()
        except YD.YedekHatasi as e:
            YD.durum_yaz("yedek", {"hata": str(e)})
            raise CommandError(f"Yedek alınamadı: {e}")
        YD.durum_yaz("yedek", {"ad": yol.name, "hata": ""})
        self.stdout.write(f"Yedek alındı: {yol}")
        if o["kopyala"]:
            if not YD.kopya_hedefleri():
                self.stdout.write("Kopya hedefi tanımlı değil (YEDEK_KOPYA_DIZINI / YEDEK_KOPYA_SSH).")
            for r in YD.kopyala():
                if r["hata"]:
                    hatalar.append(r["hata"])
                    self.stderr.write(f"Kopya hatası: {r['hata']}")
                else:
                    self.stdout.write(f"Kopyalandı ({r['hedef']}): {r['kopyalanan']} dosya")
        if hatalar:
            raise CommandError("Yedek alındı ama kopyalanamadı.")
