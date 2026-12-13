from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.analiz import BILGI, HATA, analiz_et
from timetableprogram.timetable.donusum import (DonusumRaporu, genel_kisitlari_pasiflestir, ogretmen_aralik_max_gun,
                                    ogretmen_kapali_ekle, ogretmen_musaitligini_ac, yer_tutuculari_kaldir)
from timetableprogram.timetable.nobet import nobet_dogrula, nobet_kisitlarini_uygula, nobet_oku, nobet_on_kontrol
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = ("Nöbet çizelgesini (Excel) .fet'e işler: nöbet günü müsait-değil saatlerini kaldırır, "
            "nöbet gününde min-max ders ve her saatte yeterli boş nöbetçi kısıtlarını ekler. "
            "Varsayılan olarak genel min gün/min günlük saat kısıtlarını pasifleştirir ve BOŞ yer tutucularını siler.")

    def add_arguments(self, parser):
        parser.add_argument("dosya", help="Kaynak .fet")
        parser.add_argument("nobet", help="Nöbet çizelgesi .xlsx (Gün / Adı Soyadı / Nöbet Yeri)")
        parser.add_argument("-o", "--cikti", help="Yeni .fet (varsayılan: <ad>_nobet.fet, kaynakla aynı dizin)")
        parser.add_argument("--min-ders", type=int, default=3)
        parser.add_argument("--max-ders", type=int, default=4)
        parser.add_argument("--en-az-bos", type=int, default=None,
                            help="Her ders saatinde boşta olması gereken en az nöbetçi sayısı "
                                 "(varsayılan: N - (ceil(max_ders*N/saat)+1), 10 nöbetçi için 4)")
        parser.add_argument("--istisna", action="append", default=[], metavar="'AD SOYAD=MIN-MAX'",
                            help="Öğretmene özel nöbet günü ders aralığı, ör. --istisna 'AYŞE ÖRNEK=3-5' (tekrarlanabilir)")
        parser.add_argument("--musaitlik-ac", action="append", default=[], metavar="'AD SOYAD'",
                            help="Öğretmenin tüm kapalı (müsait değil) saatlerini aç (tekrarlanabilir)")
        parser.add_argument("--kapali", action="append", default=[], metavar="'AD SOYAD=Gün:7-8'",
                            help="Öğretmene sabit kapalı saat ekle, ör. 'AYŞE ÖRNEK=Cuma:7-8'. "
                                 "--musaitlik-ac'tan sonra uygulanır. Tekrarlanabilir.")
        parser.add_argument("--son-saatler-bos", action="append", default=[], metavar="'AD SOYAD=7'",
                            help="Nöbet günü hariç en az bir günde bu saatten itibaren ders olmasın, "
                                 "ör. 'AYŞE ÖRNEK=7' (7. ve 8. saat). Tekrarlanabilir.")
        parser.add_argument("--genel-kisit-birak", action="store_true",
                            help="Genel min gün / min günlük saat kısıtlarını ve BOŞ yer tutucularını koru")

    def handle(self, *args, **o):
        kaynak = Path(o["dosya"]).resolve()
        hedef = Path(o["cikti"] or kaynak.with_name(f"{kaynak.stem}_nobet.fet")).resolve()
        if hedef == kaynak:
            raise CommandError("Çıktı yolu kaynakla aynı olamaz.")
        veri = oku(kaynak)
        nobet = nobet_oku(o["nobet"])
        hatalar = nobet_dogrula(veri, nobet)
        if hatalar:
            raise CommandError("Nöbet listesi hatalı:\n  " + "\n  ".join(hatalar))
        self.stdout.write(f"{len(nobet)} nöbet görevi okundu.")

        rapor = DonusumRaporu()
        if not o["genel_kisit_birak"]:
            genel_kisitlari_pasiflestir(veri, rapor, ["ConstraintTeachersMinDaysPerWeek",
                                                      "ConstraintTeachersMinHoursDaily"])
            yer_tutuculari_kaldir(veri, rapor)
            veri = _yeniden_oku(veri, hedef)

        istisnalar = {}
        for i in o["istisna"]:
            try:
                ad, aralik = i.rsplit("=", 1)
                mn, mx = (int(x) for x in aralik.split("-"))
            except ValueError:
                raise CommandError(f"Geçersiz --istisna: {i!r} (biçim: 'AD SOYAD=3-5')")
            if ad.strip() not in {n.ogretmen for n in nobet}:
                raise CommandError(f"--istisna: {ad.strip()!r} nöbet listesinde yok")
            istisnalar[ad.strip()] = (mn, mx)

        for ad in o["musaitlik_ac"]:
            if ad not in veri.ogretmenler:
                raise CommandError(f"--musaitlik-ac: {ad!r} .fet'te yok")
            ogretmen_musaitligini_ac(veri, ad, rapor)
        for i in o["son_saatler_bos"]:
            ad, saat_no = (x.strip() for x in i.rsplit("=", 1))
            if ad not in veri.ogretmenler:
                raise CommandError(f"--son-saatler-bos: {ad!r} .fet'te yok")
            saat = next((h for h in veri.saatler if h.split(".")[0].strip() == saat_no), None)
            if saat is None:
                raise CommandError(f"--son-saatler-bos: {saat_no!r} saati bulunamadı")
            # FET aralık kısıtı gün seçtiremez, nöbet gününü de sayar. Nöbetçide en fazla
            # (gün sayısı - 2) gün sınırı, en az 2 boş gün ve bunlardan en az birinin nöbet
            # dışı gün olmasını garanti eder (gerekenden 1 gün sıkı, eşdeğer FET kısıtı yok).
            nobetci = any(n.ogretmen == ad for n in nobet)
            max_gun = len(veri.gunler) - (2 if nobetci else 1)
            ogretmen_aralik_max_gun(veri, ad, saat, max_gun, rapor,
                                    yorum=f"{'nöbet günü hariç ' if nobetci else ''}en az bir gün {saat} ve sonrası boş")
        for i in o["kapali"]:
            try:
                ad, gs = (x.strip() for x in i.rsplit("=", 1))
                gun, aralik = (x.strip() for x in gs.split(":"))
                bas, _, bit = aralik.partition("-")
                numaralar = range(int(bas), int(bit or bas) + 1)
            except ValueError:
                raise CommandError(f"Geçersiz --kapali: {i!r} (biçim: 'AD SOYAD=Cuma:7-8')")
            if ad not in veri.ogretmenler or gun not in veri.gunler:
                raise CommandError(f"--kapali: öğretmen ya da gün bulunamadı: {i!r}")
            saatler = [h for h in veri.saatler if h.split(".")[0].strip() in {str(n) for n in numaralar}]
            if any(n.ogretmen == ad and n.gun == gun for n in nobet):
                self.stdout.write(self.style.WARNING(
                    f"UYARI: {ad} için {gun} nöbet günü; nöbet günündeki kapalı saatler kaldırılacağından "
                    f"bu kural etkisiz kalır."))
            ogretmen_kapali_ekle(veri, ad, gun, saatler, rapor)
        if o["musaitlik_ac"] or o["son_saatler_bos"] or o["kapali"]:
            veri = _yeniden_oku(veri, hedef)

        on_hatalar = nobet_on_kontrol(veri, nobet, o["min_ders"], o["max_ders"], istisnalar)
        for u in on_hatalar:
            self.stdout.write(self.style.ERROR(f"[HATA] {u}"))
        nobet_kisitlarini_uygula(veri, nobet, rapor, o["min_ders"], o["max_ders"], o["en_az_bos"], istisnalar)
        veri.kaydet(hedef)
        for s in rapor.satirlar:
            self.stdout.write(s)
        self.stdout.write(self.style.SUCCESS(f"Yazıldı: {hedef}"))

        sonuc = analiz_et(oku(hedef))
        self.stdout.write(f"Ön analiz: {sonuc.say(HATA) + len(on_hatalar)} hata")
        for b in sonuc.bulgular:
            if b.seviye != BILGI:
                self.stdout.write(f"  [{b.seviye}] {b.konu}: {b.mesaj}")


def _yeniden_oku(veri, hedef):
    """Silinen etkinliklerden sonra dataclass görünümünü XML ile eşitle."""
    veri.kaydet(hedef)
    return oku(hedef)
