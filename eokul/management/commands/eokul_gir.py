from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from eokul.giris import Kayit, calistir
from eokul.kodlar import DERSLER, SUBELER
from eokul.program import GUNLER, excel_yaz, program_olustur
from timetableprogram.timetable.sonuclar import calisma_koku, cikti_koku, cozumleri_bul, yukle


def cozum_sec(secim: str):
    """'son', tam kimlik, çalıştırma adı (timetable_ciktilar/<ad>) ya da çözüm dizini yolu kabul eder."""
    cozumler = cozumleri_bul()
    if not cozumler:
        raise CommandError("timetable_ciktilar altında kabul edilmiş çözüm yok.")
    if secim == "son":
        gecerli = [c for c in cozumler if not c.gecersiz]
        if not gecerli:
            raise CommandError("Geçerli (GECERSIZ olmayan) çözüm yok.")
        return gecerli[0]
    yol = Path(secim).expanduser()
    if yol.exists():
        yol = yol.resolve()
        if yol.is_file():
            yol = yol.parent
        if calisma_koku() in yol.parents or yol == calisma_koku():
            raise CommandError(f"{yol} kabul edilmemiş (bekleme dizininde). Önce web'de 'Kabul et' ile proje "
                               "dizinine alın.")
        try:
            secim = yol.relative_to(cikti_koku()).as_posix()
        except ValueError:
            raise CommandError(f"{yol} timetable_ciktilar altında değil.")
    secim = secim.strip("/")
    adaylar = [c for c in cozumler if c.kimlik == secim] or \
              [c for c in cozumler if c.calisma == secim or c.kimlik.startswith(secim + "/")]
    if len(adaylar) == 1:
        return adaylar[0]
    if not adaylar:
        raise CommandError(f"'{secim}' adlı çözüm bulunamadı. Mevcut çözümler:\n  " +
                           "\n  ".join(c.kimlik for c in cozumler))
    raise CommandError(f"'{secim}' birden çok çözümle eşleşiyor, tam kimlik verin:\n  " +
                       "\n  ".join(c.kimlik for c in adaylar))


class Command(BaseCommand):
    help = ("Seçilen FET çözümünün sınıf programlarını E-Okul OOK11002 (Ders Programı) sayfasına "
            "Playwright ile girer. Çözüm: 'son', çalıştırma adı (ör. cozum_20261121_v2), tam kimlik "
            "ya da çözüm dizini.")

    def add_arguments(self, parser):
        parser.add_argument("cozum", help="'son' | çalıştırma adı | çözüm kimliği/dizini")
        parser.add_argument("subeler", nargs="*", help="girilecek şubeler, ör. 9/A 10/C")
        parser.add_argument("--hepsi", action="store_true", help="tüm şubeleri gir")
        parser.add_argument("--kontrol", action="store_true",
                            help="yalnızca programı üret ve göster; tarayıcı açma")
        parser.add_argument("--excel", metavar="CIKTI", help="kontrol listesini Excel'e yaz")
        parser.add_argument("--zorla", action="store_true", help="GECERSIZ işaretli çözümü de kabul et")
        parser.add_argument("--evet", action="store_true", help="giriş öncesi onay sorma")
        parser.add_argument("--is-dizini", help="web'den başlatılan iş dizini (onaylar web'den gelir)")

    def execute(self, *args, **o):
        is_dizini = o.get("is_dizini")
        if not is_dizini:
            return super().execute(*args, **o)
        from eokul.isler import sonuc_yaz
        self._sonuclar = []
        try:
            super().execute(*args, **o)
        except BaseException as e:
            mesaj = "durduruldu" if isinstance(e, (KeyboardInterrupt, SystemExit)) else str(e)
            sonuc_yaz(Path(is_dizini), 1, self._sonuclar, mesaj)
            self.stderr.write(f"İŞ BİTTİ (hata): {e}")
            raise SystemExit(1)
        sorunlu = any(d != "tamam" for _, d, _ in self._sonuclar)
        sonuc_yaz(Path(is_dizini), 1 if sorunlu else 0, self._sonuclar)
        iyi = sum(1 for _, d, _ in self._sonuclar if d == "tamam")
        self.stdout.write(f"İŞ BİTTİ: {iyi}/{len(self._sonuclar)} şube sorunsuz.")

    def handle(self, *args, **o):
        c = cozum_sec(o["cozum"])
        if c.gecersiz and not o["zorla"]:
            raise CommandError(f"{c.kimlik} GECERSIZ olarak işaretli. Yine de kullanmak için --zorla.")
        y = yukle(c)
        self.stdout.write(f"Çözüm: {c.kimlik}  ({c.tarih:%d.%m.%Y %H:%M}, {y.yerlesen}/{y.toplam} etkinlik)")
        if y.yerlesen != y.toplam:
            raise CommandError("Çözümde yerleşmemiş etkinlik var; E-Okul'a eksik program girilmez.")

        ep = program_olustur(y)
        if ep.hatalar:
            for h in ep.hatalar:
                self.stdout.write(self.style.ERROR(f"[HATA] {h}"))
            raise CommandError(f"{len(ep.hatalar)} hata; tarayıcı açılmadı.")

        if o["excel"]:
            n = excel_yaz(ep, o["excel"])
            self.stdout.write(self.style.SUCCESS(f"{o['excel']}: {n} satır yazıldı"))

        program = ep.kodlar()
        if o["hepsi"]:
            secili = list(program)
        elif o["subeler"]:
            bilinmeyen = [s for s in o["subeler"] if s not in program]
            if bilinmeyen:
                raise CommandError(f"Programda olmayan şube: {', '.join(bilinmeyen)}")
            secili = o["subeler"]
        elif o["kontrol"] or o["excel"]:
            secili = list(program)
        else:
            raise CommandError("Şube adı verin (ör. 9/A) ya da --hepsi kullanın.")

        for sube in secili:
            adlar = DERSLER[ep.subeler[sube].duzey]
            self.stdout.write(f"--- {sube} ({SUBELER[sube]}) ---")
            for gun in GUNLER:
                self.stdout.write(f"  {gun:10} " + " | ".join(adlar.get(k, "-")[:12] for k in program[sube][gun]))
        self.stdout.write(self.style.SUCCESS(f"\n{len(secili)} şube kontrol edildi, hata yok."))
        if o["kontrol"]:
            return

        if not o["evet"]:
            input(f"\n{len(secili)} şube E-Okul'a girilecek. Devam için Enter, vazgeçmek için Ctrl+C...")
        kayit = Kayit(Path(getattr(settings, "EOKUL_KAYIT_DIZINI", settings.BASE_DIR / "eokul_kayitlar")),
                      yaz=lambda s: (self.stdout.write(s), self.stdout.flush()))
        kayit(f"Kaynak çözüm: {c.kimlik}")
        girdi = input
        if o.get("is_dizini"):
            from eokul.isler import WebOnayi
            girdi = WebOnayi(Path(o["is_dizini"]))
        sonuclar = calistir(program, SUBELER, secili, kayit, girdi=girdi,
                            gorunur=getattr(settings, "EOKUL_TARAYICI_GORUNUR", True),
                            baslangic=getattr(settings, "EOKUL_BASLANGIC_ADRESI",
                                              "https://mebbis.meb.gov.tr/default.aspx"))
        self._sonuclar = [list(x) for x in sonuclar]
        if any(d != "tamam" for _, d, _ in sonuclar):
            raise CommandError(f"Sorunlu şubeler var; ayrıntı: {kayit.dosya}")
