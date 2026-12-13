import gzip  # noqa: F401
from timetablekopru.tests import _GirisliIstemci, _TestCase


class YedeklemeTesti(_TestCase):
    """Yedekleme sayfası ve servisi (gerçek DB'ye dokunmadan: yedek dizini geçici)."""

    def setUp(self):
        import tempfile
        from django.test import override_settings
        self._d = tempfile.TemporaryDirectory()
        self._o = override_settings(YEDEK_DIZINI=self._d.name)
        self._o.enable()
        self.c = _GirisliIstemci()

    def tearDown(self):
        self._o.disable()
        self._d.cleanup()

    def test_sayfa_acilir_ve_menude_baglanti_var(self):
        self.assertEqual(self.c.get("/yedekleme/").status_code, 200)
        self.assertContains(self.c.get("/"), "/yedekleme/")

    def test_yedek_al_indir_sil(self):
        from unittest import mock
        from yedekle import servis as YD
        with mock.patch.object(YD, "_dump_postgres", return_value=b"SELECT 1;"), \
             mock.patch.object(YD, "_dump_sqlite", return_value=b"SQLITE"):
            self.c.post("/yedekleme/", {"islem": "al"})
        liste = YD.listele()
        self.assertEqual(len(liste), 1)
        ad = liste[0]["ad"]
        self.assertEqual(self.c.get(f"/yedekleme/indir/{ad}").status_code, 200)
        self.c.post("/yedekleme/", {"islem": "sil", "ad": ad})
        self.assertEqual(YD.listele(), [])

    def test_yol_gezintisi_reddedilir(self):
        self.assertEqual(self.c.get("/yedekleme/indir/..%2F..%2Fetc%2Fpasswd").status_code, 404)
        self.assertEqual(self.c.get("/yedekleme/indir/x.gz").status_code, 404)

    def test_geri_yukle_onay_ister(self):
        from unittest import mock
        from yedekle import servis as YD
        with mock.patch.object(YD, "geri_yukle") as g:
            self.c.post("/yedekleme/", {"islem": "yukle", "ad": "fetokul_20260101_000000.sql.gz", "onay": ""})
            g.assert_not_called()
            self.c.post("/yedekleme/", {"islem": "yukle", "ad": "fetokul_20260101_000000.sql.gz", "onay": "YÜKLE"})
            g.assert_called_once()

    def test_geri_yukle_oncesi_yedek_alir_ve_tur_denetler(self):
        from unittest import mock
        from yedekle import servis as YD
        import gzip
        yol = YD.dizin() / "fetokul_20260101_000000.sqlite3.gz"
        with gzip.open(yol, "wb") as f:
            f.write(b"SQLite format 3\x00" + b"x" * 50)
        with mock.patch.object(YD, "motor", return_value="postgresql"):
            with self.assertRaises(YD.YedekHatasi):
                YD.geri_yukle(yol.name)


class TamYedekTesti(_TestCase):
    """Tam yedek, doğrulama, saklama kuralı ve dosyaların geri konması (geçici dizinlerle)."""

    SQL = b"--\n-- PostgreSQL database dump\n--\nSELECT 1;\n--\n-- PostgreSQL database dump complete\n--\n"

    def setUp(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        self._d = tempfile.TemporaryDirectory()
        k = Path(self._d.name)
        (k / "ciktilar" / "c1").mkdir(parents=True)
        (k / "ciktilar" / "c1" / "a.fet").write_text("fet", encoding="utf-8")
        (k / "kural.json").write_text("{}", encoding="utf-8")
        (k / "env").write_text("PAROLA=1", encoding="utf-8")
        self.k = k
        self._o = override_settings(YEDEK_DIZINI=str(k / "yedekler"), YEDEK_SAKLA=2, YEDEK_DOSYALARI=[
            ("timetable_ciktilar", k / "ciktilar"), ("kurallar", k / "kural.json"), (".env", k / "env"), ("yok", k / "olmayan")])
        self._o.enable()

    def tearDown(self):
        self._o.disable()
        self._d.cleanup()

    def _tam(self):
        from unittest import mock
        from yedekle import servis as YD
        with mock.patch.object(YD, "_dump_postgres", return_value=self.SQL), \
             mock.patch.object(YD, "motor", return_value="postgresql"):
            return YD.tam_al()

    def test_tam_yedek_icerik_ve_dogrulama(self):
        import tarfile
        from yedekle import servis as YD
        yol = self._tam()
        with tarfile.open(yol) as t:
            adlar = set(t.getnames())
        self.assertIn("veritabani.sql", adlar)
        self.assertIn("bilgi.json", adlar)
        self.assertIn("dosyalar/timetable_ciktilar/c1/a.fet", adlar)
        self.assertIn("dosyalar/.env", adlar)
        self.assertFalse(any("olmayan" in a or a.startswith("dosyalar/yok") for a in adlar))   # olmayan kaynak atlanır
        r = YD.dogrula(yol.name)
        self.assertEqual(r["tur"], "tam")
        self.assertEqual(r["dosyalar"]["timetable_ciktilar"], 1)

    def test_bozuk_yedek_dogrulanmaz(self):
        from yedekle import servis as YD
        yol = YD.dizin() / "fetokul_tam_20260101_000000.tar.gz"
        yol.write_bytes(b"bozuk")
        with self.assertRaises(YD.YedekHatasi):
            YD.dogrula(yol.name)

    def test_saklama_kurali_turleri_ayri_sayar(self):
        import time
        from yedekle import servis as YD
        for _ in range(4):
            self._tam()
            time.sleep(1.05)                # dosya adı saniye çözünürlüklü
        tamlar = [y for y in YD.listele() if y["tur"] == "Tam"]
        self.assertEqual(len(tamlar), 2)    # YEDEK_SAKLA=2
        with self.assertRaises(YD.YedekHatasi):
            YD.temizle(0)

    def test_dosyalar_yerine_konur_var_olan_ezilmez(self):
        from yedekle import servis as YD
        yol = self._tam()
        (self.k / "ciktilar" / "c1" / "a.fet").unlink()
        (self.k / "kural.json").write_text("YENI", encoding="utf-8")
        (self.k / "env").write_text("DEGISTI", encoding="utf-8")
        n = YD._dosyalari_koy(yol)
        self.assertEqual((self.k / "ciktilar" / "c1" / "a.fet").read_text(encoding="utf-8"), "fet")   # eksik olan geri geldi
        self.assertEqual((self.k / "kural.json").read_text(encoding="utf-8"), "YENI")                   # var olan ezilmedi
        self.assertEqual((self.k / "env").read_text(encoding="utf-8"), "DEGISTI")                       # .env'e dokunulmaz
        self.assertEqual(n, 1)

    def test_sayfadan_tam_yedek_ve_dogrula(self):
        from unittest import mock
        from yedekle import servis as YD
        c = _GirisliIstemci()
        with mock.patch.object(YD, "_dump_postgres", return_value=self.SQL), mock.patch.object(YD, "motor", return_value="postgresql"):
            c.post("/yedekleme/", {"islem": "tam"})
        ad = YD.listele()[0]["ad"]
        self.assertTrue(ad.startswith("fetokul_tam_"))
        r = c.post("/yedekleme/", {"islem": "dogrula", "ad": ad}, follow=True)
        self.assertContains(r, "sağlam")


class KopyaTesti(_TestCase):
    """Dış kopya (USB dizini / rsync) ve zamanlanmış komut."""

    SQL = TamYedekTesti.SQL

    def setUp(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        self._d = tempfile.TemporaryDirectory()
        self.k = Path(self._d.name)
        (self.k / "usb").mkdir()
        self._o = override_settings(YEDEK_DIZINI=str(self.k / "yedekler"), YEDEK_SAKLA=2, YEDEK_DOSYALARI=[],
                                    YEDEK_KOPYA_DIZINI=str(self.k / "usb"), YEDEK_KOPYA_SSH="")
        self._o.enable()

    def tearDown(self):
        self._o.disable()
        self._d.cleanup()

    def _al(self):
        from unittest import mock
        from yedekle import servis as YD
        with mock.patch.object(YD, "_dump_postgres", return_value=self.SQL), mock.patch.object(YD, "motor", return_value="postgresql"):
            return YD.al()

    def test_dizine_kopyalar_ve_tekrar_kopyalamaz(self):
        from yedekle import servis as YD
        yol = self._al()
        r = YD.kopyala()
        self.assertEqual(r[0]["kopyalanan"], 1)
        self.assertEqual(r[0]["hata"], "")
        self.assertTrue((self.k / "usb" / yol.name).is_file())
        self.assertEqual(YD.kopyala()[0]["kopyalanan"], 0)           # ikinci kez: zaten orada
        self.assertIn("kopya", YD.durum_oku())

    def test_usb_takili_degilse_dizin_olusturulmaz(self):
        from django.test import override_settings
        from yedekle import servis as YD
        self._al()
        with override_settings(YEDEK_KOPYA_DIZINI=str(self.k / "yok" / "usb")):
            r = YD.kopyala()
        self.assertIn("bulunamadı", r[0]["hata"])
        self.assertFalse((self.k / "yok").exists())

    def test_hedefte_de_saklama_kurali_uygulanir(self):
        import time
        from yedekle import servis as YD
        for _ in range(3):
            self._al()
            YD.kopyala()
            time.sleep(1.05)
        self.assertEqual(len(list((self.k / "usb").glob("fetokul_*.gz"))), 2)

    def test_ssh_rsync_komutu(self):
        from unittest import mock
        from django.test import override_settings
        from yedekle import servis as YD
        self._al()
        cp = mock.Mock(returncode=0, stdout=b">f+++++++++ fetokul_x.sql.gz\n", stderr=b"")
        with override_settings(YEDEK_KOPYA_DIZINI="", YEDEK_KOPYA_SSH="u@host:/yedek/fetokul"), \
             mock.patch.object(YD.subprocess, "run", return_value=cp) as run:
            r = YD.kopyala()
        self.assertEqual(r[0]["kopyalanan"], 1)
        komut = run.call_args[0][0]
        self.assertEqual(komut[0], "rsync")
        self.assertIn("--ignore-existing", komut)
        self.assertNotIn("--delete", komut)
        self.assertEqual(komut[-1], "u@host:/yedek/fetokul/")

    def test_komut_yedek_alir_ve_kopyalar_hata_olursa_cikis_hatasi(self):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from django.test import override_settings
        from yedekle import servis as YD
        with mock.patch.object(YD, "_dump_postgres", return_value=self.SQL), mock.patch.object(YD, "motor", return_value="postgresql"):
            call_command("yedekle_calistir", "--kopyala", stdout=StringIO())
            self.assertEqual(len(list((self.k / "usb").glob("fetokul_*.gz"))), 1)
            with override_settings(YEDEK_KOPYA_DIZINI=str(self.k / "yok")):
                with self.assertRaises(CommandError):
                    call_command("yedekle_calistir", "--kopyala", stdout=StringIO(), stderr=StringIO())

    def test_sayfa_hedefi_ve_kopyala_dugmesini_gosterir(self):
        c = _GirisliIstemci()
        r = c.get("/yedekleme/")
        self.assertContains(r, "Şimdi Kopyala")
        self.assertContains(r, str(self.k / "usb"))


class GeriYuklemeKomutuTesti(_TestCase):
    """Başka kullanıcıdan alınan tam yedekte yolların uyarlanması (veritabanı yazmadan: _psql sahte)."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        self._d = tempfile.TemporaryDirectory()
        self.k = Path(self._d.name)
        (self.k / "kurallar").mkdir()
        (self.k / "kurallar" / "k.json").write_text('{"yol": "/home/eski/tmp/x"}', encoding="utf-8")
        self._o = override_settings(YEDEK_DIZINI=str(self.k / "y"), YEDEK_DOSYALARI=[("kurallar", self.k / "kurallar")])
        self._o.enable()

    def tearDown(self):
        self._o.disable()
        self._d.cleanup()

    def test_yollar_uyarlanir(self):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        from yedekle import servis as YD
        sql = b"--\n-- PostgreSQL database dump\n--\nCOPY t FROM stdin;\n/home/eski/tmp/c\n--\n-- PostgreSQL database dump complete\n--\n"
        with mock.patch.object(YD, "_dump_postgres", return_value=sql), mock.patch.object(YD, "motor", return_value="postgresql"), \
             mock.patch.object(YD.Path, "home", return_value=self.k / "yeniev"):
            arsiv = YD.tam_al()
            self.assertEqual(YD.arsiv_evi(arsiv.name), self.k.as_posix() + "/yeniev/")
        (self.k / "kurallar" / "k.json").unlink()
        gonderilen = []
        with mock.patch.object(YD, "_dump_postgres", return_value=sql), mock.patch.object(YD, "motor", return_value="postgresql"), \
             mock.patch.object(YD, "_psql", side_effect=lambda b, **k: gonderilen.append(b)):
            call_command("yedekle_geri_yukle", str(arsiv), "--evet", "--yol-eski", "/home/baska/", "--yol-yeni", "/home/okul/", stdout=StringIO())
            self.assertEqual((self.k / "kurallar" / "k.json").read_text(encoding="utf-8"), '{"yol": "/home/eski/tmp/x"}')   # eşleşmeyen önek: değişmez
            (self.k / "kurallar" / "k.json").unlink()
            call_command("yedekle_geri_yukle", str(arsiv), "--evet", "--yol-eski", "/home/eski/", "--yol-yeni", "/home/okul/", stdout=StringIO())
        self.assertTrue(any(b"/home/okul/tmp/c" in b for b in gonderilen))
        self.assertEqual((self.k / "kurallar" / "k.json").read_text(encoding="utf-8"), '{"yol": "/home/okul/tmp/x"}')

    def test_bozuk_dosya_reddedilir(self):
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        bozuk = self.k / "fetokul_tam_20260101_000000.tar.gz"
        bozuk.write_bytes(b"bozuk")
        with self.assertRaises(CommandError):
            call_command("yedekle_geri_yukle", str(bozuk), "--evet", stdout=StringIO())


class DisaridanYuklemeTesti(_TestCase):
    """Dışarıdan yedek yükleme: tür tanıma, ad üretimi, doğrulama, güvenlik."""

    SQL = TamYedekTesti.SQL

    def setUp(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        self._d = tempfile.TemporaryDirectory()
        self.k = Path(self._d.name)
        self._o = override_settings(YEDEK_DIZINI=str(self.k / "y"), YEDEK_DOSYALARI=[], YEDEK_YUKLEME_SINIRI=10 * 2**20)
        self._o.enable()
        self.c = _GirisliIstemci()

    def tearDown(self):
        self._o.disable()
        self._d.cleanup()

    def _gz(self, veri: bytes, ad="dis.bin"):
        import gzip
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(ad, gzip.compress(veri))

    def test_sql_dokumu_yuklenir_ve_adlandirilir(self):
        from yedekle import servis as YD
        r = self.c.post("/yedekleme/", {"islem": "yukle_dosya", "yedek": self._gz(self.SQL, "baska-ad.gz")}, follow=True)
        self.assertContains(r, "yüklendi ve doğrulandı")
        liste = YD.listele()
        self.assertEqual(len(liste), 1)
        self.assertTrue(liste[0]["ad"].endswith(".sql.gz"))
        self.assertEqual(liste[0]["tur"], "PostgreSQL")

    def test_tam_yedek_yuklenir(self):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        from yedekle import servis as YD
        with mock.patch.object(YD, "_dump_postgres", return_value=self.SQL), mock.patch.object(YD, "motor", return_value="postgresql"):
            tam = YD.tam_al()
        veri = tam.read_bytes()
        tam.unlink()
        self.c.post("/yedekleme/", {"islem": "yukle_dosya", "yedek": SimpleUploadedFile("x.tar.gz", veri)})
        liste = YD.listele()
        self.assertEqual(len(liste), 1)
        self.assertTrue(liste[0]["ad"].startswith("fetokul_tam_"))

    def test_gecersiz_dosyalar_reddedilir_ve_iz_birakmaz(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from yedekle import servis as YD
        gecersiz = {
            "gzip değil": SimpleUploadedFile("a.gz", b"gzip degil"),
            "tanınmayan içerik": self._gz(b"rastgele metin"),
            "sahte sqlite": self._gz(b"SQLite format 3\x00" + b"x" * 10),
            "sonu eksik döküm": self._gz(b"--\n-- PostgreSQL database dump\n--\nSELECT 1;\n"),
        }
        for ad, dosya in gecersiz.items():
            r = self.c.post("/yedekleme/", {"islem": "yukle_dosya", "yedek": dosya}, follow=True)
            self.assertContains(r, "yüklenemedi", msg_prefix=ad)
        self.assertEqual(YD.listele(), [])
        self.assertEqual([f.name for f in YD.dizin().iterdir() if f.name.startswith(".yukleniyor")], [])

    def test_gercek_sqlite_yuklenir(self):
        import sqlite3
        from pathlib import Path
        from yedekle import servis as YD
        f = self.k / "g.sqlite3"
        con = sqlite3.connect(f); con.execute("create table t (a)"); con.commit(); con.close()
        yol, r = YD.yukle_dosya([__import__("gzip").compress(f.read_bytes())])
        self.assertTrue(yol.name.endswith(".sqlite3.gz"))

    def test_psql_meta_komutu_reddedilir(self):
        from yedekle import servis as YD
        kotu = b"--\n-- PostgreSQL database dump\n--\n\\! touch /tmp/x\nSELECT 1;\n--\n-- PostgreSQL database dump complete\n--\n"
        with self.assertRaises(YD.YedekHatasi):
            YD.yukle_dosya([__import__("gzip").compress(kotu)])
        self.assertEqual(YD.listele(), [])

    def test_copy_verisindeki_ters_egik_cizgi_serbest(self):
        from yedekle import servis as YD
        iyi = b"--\n-- PostgreSQL database dump\n--\nCOPY t (a) FROM stdin;\n\\N\n\\tx\n\\.\n--\n-- PostgreSQL database dump complete\n--\n"
        yol, r = YD.yukle_dosya([__import__("gzip").compress(iyi)])
        self.assertEqual(r["tur"], "db")

    def test_boyut_siniri(self):
        from yedekle import servis as YD
        with self.assertRaises(YD.YedekHatasi):
            YD.yukle_dosya([b"x" * 100], sinir=10)
