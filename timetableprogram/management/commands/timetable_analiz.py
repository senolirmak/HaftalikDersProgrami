from django.core.management.base import BaseCommand

from timetableprogram.timetable.analiz import BILGI, HATA, UYARI, analiz_et
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ".fet dosyasını okur, özetler ve FET'e göndermeden önce kapasite/tutarlılık analizi yapar."

    def add_arguments(self, parser):
        parser.add_argument("dosya", help=".fet dosyasının yolu")
        parser.add_argument("--ogretmenler", action="store_true",
                            help="Tüm öğretmenlerin yük/kapasite tablosunu yazdır")
        parser.add_argument("--bilgi", action="store_true", help="BİLGİ seviyesindeki bulguları da göster")

    def handle(self, *args, **o):
        veri = oku(o["dosya"])
        aktif = veri.aktif_etkinlikler
        yaz = self.stdout.write

        yaz(self.style.MIGRATE_HEADING(f"== {veri.kok.findtext('Institution_Name', '')} =="))
        yaz(f"Gün × saat      : {len(veri.gunler)} × {len(veri.saatler)} = {veri.slot_sayisi} slot")
        yaz(f"Öğretmen        : {len(veri.ogretmenler)}")
        yaz(f"Sınıf (grup)    : {len(veri.gruplar)}  ({', '.join(f'{y}: {len(g)}' for y, g in veri.yillar.items())})")
        yaz(f"Ders            : {len(veri.dersler)}")
        yaz(f"Etkinlik        : {len(veri.etkinlikler)} (aktif {len(aktif)}, toplam {sum(e.sure for e in aktif)} saat)")
        yaz(f"  okul-kopru'lu : {sum(1 for e in aktif if e.kopru)}")
        yaz(f"  öğrencisiz    : {sum(1 for e in aktif if not e.ogrenciler)}")
        sayac = {}
        for k in veri.zaman_kisitlari + veri.mekan_kisitlari:
            ad = k.tur if k.aktif else f"{k.tur} (pasif)"
            sayac[ad] = sayac.get(ad, 0) + 1
        yaz("Kısıtlar        :")
        for tur, n in sorted(sayac.items(), key=lambda x: -x[1]):
            yaz(f"   {n:4d}  {tur}")

        sonuc = analiz_et(veri)
        yaz("")
        yaz(self.style.MIGRATE_HEADING(
            f"== Analiz: {sonuc.say(HATA)} hata, {sonuc.say(UYARI)} uyarı, {sonuc.say(BILGI)} bilgi =="))
        stil = {HATA: self.style.ERROR, UYARI: self.style.WARNING, BILGI: lambda s: s}
        for b in sonuc.bulgular:
            if b.seviye == BILGI and not o["bilgi"]:
                continue
            yaz(stil[b.seviye](f"[{b.seviye}] {b.konu}: {b.mesaj}"))

        sinif_max = max(sonuc.sinif_yukleri.items(), key=lambda x: x[1], default=None)
        if sinif_max:
            yaz(f"\nEn yüklü sınıf: {sinif_max[0]} ({sinif_max[1]}/{veri.slot_sayisi} saat)")

        if o["ogretmenler"]:
            yaz("")
            yaz(f"{'Öğretmen':32} {'Yük':>4} {'Müsait':>6} {'Kapas.':>6} {'Doluluk':>8} {'MinG':>4} {'MaxG':>4} {'MinS':>4}")
            for d in sorted(sonuc.ogretmenler.values(), key=lambda d: -d.doluluk if d.yuk else 0):
                if not d.yuk:
                    continue
                yaz(f"{d.ad[:32]:32} {d.yuk:4d} {d.musait_toplam:6d} {d.kapasite():6d} "
                    f"{d.doluluk * 100:7.0f}% {d.min_gun or '-':>4} {d.max_gun or '-':>4} {d.min_gunluk_saat or '-':>4}")
