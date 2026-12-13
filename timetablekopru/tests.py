from django.db import transaction
import json
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import Client
from django.test import TestCase as _TestCase


class _GirisliIstemci(Client):
    """Uygulama giriş ister (LoginRequiredMiddleware); testlerde ilk istekte test kullanıcısıyla oturum açılır."""
    _girdi = False

    def request(self, **kw):
        from .models import Okul
        okul, _ = Okul.objects.get_or_create(ad="Test Okulu")
        Calisma.objects.filter(okul__isnull=True).update(okul=okul)   # testler çalışmayı okulsuz kurar
        if not self._girdi:
            self._girdi = True
            u, _ = get_user_model().objects.get_or_create(username="test_kullanici")
            self.force_login(u)
        return super().request(**kw)


class TestCase(_TestCase):
    client_class = _GirisliIstemci

from .models import (Calisma, CalismaDers, CalismaOgretmen, CumaNamaziAyari, DersAtama, DersDuzeySaati, Kisit,
                     NobetAyari, NobetGorevi, OgretmenDersYetkisi, Sube, parcalar, varsayilan_blok)
from .services.calisma_kopyala import kopyala
from .services.timetable_disa import disa_aktar, kurallar_kur
from .services.timetable_ice import ice_aktar
from .services.kisitlar import kapsam_ozeti
from .services.okul import norm, personeli_uygula, ttk_ders_eslestir, ttk_maddeleri

KAYNAK = Path.home() / "fet-results" / "ders_programi_20261123.fet"
KURALLAR = Path(__file__).resolve().parent.parent / "kurallar" / "kurallar.json"


def ornek_calisma() -> Calisma:
    c = Calisma.objects.create(ad="Deneme", egitim_yili="2026-2027")
    a, b = Sube.objects.create(calisma=c, ad="9/A", duzey=9), Sube.objects.create(calisma=c, ad="9/B", duzey=9)
    mat = CalismaDers.objects.create(calisma=c, ad="MATEMATİK", kisa_ad="MAT")
    gsm = CalismaDers.objects.create(calisma=c, ad="GÖRSEL SANATLAR/MÜZİK", ortak=True)
    DersDuzeySaati.objects.create(ders=mat, duzey=9, haftalik_saat=5, blok_yapisi="2+2+1")
    x = CalismaOgretmen.objects.create(calisma=c, ad="AHMET", brans="Matematik")
    y = CalismaOgretmen.objects.create(calisma=c, ad="AYŞE", brans="Müzik", gorev="mudur_yrd")
    z = CalismaOgretmen.objects.create(calisma=c, ad="ZEKİ", brans="Görsel Sanatlar")
    DersAtama.objects.create(calisma=c, ogretmen=x, ders=mat, sube=a, saat=5, blok_yapisi="2+2+1")
    DersAtama.objects.create(calisma=c, ogretmen=x, ders=mat, sube=b, saat=5, blok_yapisi="2+2+1")
    DersAtama.objects.create(calisma=c, ogretmen=y, ders=gsm, sube=a, saat=2, blok_yapisi="2")
    DersAtama.objects.create(calisma=c, ogretmen=z, ders=gsm, sube=a, saat=2, blok_yapisi="2")
    Kisit.objects.create(calisma=c, kategori="ogretmen", tur="ogretmen_uygun_degil",
                         kapsam={"ogretmen": "AHMET", "kapali": {"Cuma": [7, 8]}})
    Kisit.objects.create(calisma=c, kategori="ogretmen", tur="ogretmen_min_saat",
                         kapsam={"ogretmenler": "tumu", "haric": ["AYŞE"], "deger": 3, "bos_gun_serbest": True})
    Kisit.objects.create(calisma=c, kategori="ders", tur="ders_ayni_gun", agirlik=95, kapsam={"min_gun": 1, "ardisik": True})
    NobetAyari.objects.create(calisma=c)
    NobetGorevi.objects.create(calisma=c, ogretmen=x, gun="Salı", yer="Bahçe")
    ca = CumaNamaziAyari.objects.create(calisma=c, kapali_saatler=[5, 6])
    ca.personel.set([x])
    return c


from .models import UretimCalistirmasi


class Yardimcilar(TestCase):
    def test_blok(self):
        self.assertEqual(parcalar("2+2+1"), [2, 2, 1])
        self.assertEqual(parcalar("2+x"), [])
        self.assertEqual(varsayilan_blok(5), "2+2+1")
        self.assertEqual(varsayilan_blok(1), "1")

    def test_ttk_maddeleri_ve_eslesme(self):
        m = ttk_maddeleri("▪ Felsefe\n▪ Klasik Ahlâk Metinleri\n▪ Bu alana yönelik programlardan\nmezun olmayanlar")
        self.assertEqual(m[1], "Klasik Ahlâk Metinleri")
        self.assertEqual(len(m), 3)
        e = ttk_ders_eslestir(m, "Felsefe", ["FELSEFE", "SEÇMELİ KLASİK AHLAK METİNLERİ", "MATEMATİK",
                                             "REHBERLİK VE YÖNLENDİRME"])
        self.assertEqual(e["FELSEFE"][0], "asil")
        self.assertEqual(e["SEÇMELİ KLASİK AHLAK METİNLERİ"][0], "ek")
        self.assertNotIn("MATEMATİK", e)
        self.assertIn("REHBERLİK VE YÖNLENDİRME", e)
        self.assertIn("YABANCI DİL", ttk_ders_eslestir(["İngilizce"], "İngilizce", ["YABANCI DİL"]))
        self.assertEqual(norm("SEÇMELİ Türk Dili ve Edebiyatı"), "TURK DILI VE EDEBIYATI")

    def test_kapsam_ozeti(self):
        g = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma"]
        self.assertIn("Çarşamba tüm gün", kapsam_ozeti("ogretmen_uygun_degil",
                      {"ogretmen": "X", "kapali": {"Çarşamba": list(range(1, 9))}}, g))
        self.assertIn("hariç", kapsam_ozeti("ogretmen_min_saat", {"ogretmenler": "tumu", "haric": ["M"], "deger": 3}, g))


class DisaAktarim(TestCase):
    def test_fet_yapisi(self):
        c = ornek_calisma()
        with tempfile.TemporaryDirectory() as d:
            sonuc = disa_aktar(c, d, "t")
            kok = ET.parse(sonuc.fet).getroot()
            etk = kok.findall("Activities_List/Activity")
            # 2 şube × 3 parça matematik + 1 ortak GSM etkinliği (iki öğretmen)
            self.assertEqual(len(etk), 7)
            gsm = [a for a in etk if a.findtext("Subject") == "GÖRSEL SANATLAR/MÜZİK"]
            self.assertEqual(len(gsm), 1)
            self.assertEqual(len(gsm[0].findall("Teacher")), 2)
            self.assertFalse(any((a.findtext("Comments") or "").startswith("okul-kopru:") for a in etk))
            zl = kok.find("Time_Constraints_List")
            self.assertEqual(len(zl.findall("ConstraintMinDaysBetweenActivities")), 2)
            # müdür yrd. hariç tutulduğu için öğretmen bazlı min saat (genel değil)
            self.assertEqual(len(zl.findall("ConstraintTeachersMinHoursDaily")), 0)
            kisi = {k.findtext("Teacher") for k in zl.findall("ConstraintTeacherMinHoursDaily")}
            self.assertEqual(kisi, {"AHMET", "ZEKİ"})
            na = zl.findall("ConstraintTeacherNotAvailableTimes")
            self.assertEqual(len(na), 1)
            self.assertEqual(na[0].findtext("Number_of_Not_Available_Times"), "2")
            yap = json.loads(sonuc.kurallar.read_text(encoding="utf-8"))
            self.assertEqual(yap["cuma_namazi"]["ogretmenler"], ["AHMET"])
            self.assertEqual(yap["nobet"]["dosya"], "NobetciListesi.xlsx")
            self.assertTrue((Path(d) / "NobetciListesi.xlsx").exists())

    def test_kurallar_nobet_kapali(self):
        c = ornek_calisma()
        c.nobet_ayari.aktif = False
        c.nobet_ayari.save()
        yap, nobet = kurallar_kur(c, "x.fet")
        self.assertNotIn("nobet", yap)
        self.assertEqual(nobet, [])


class BransDerslikleri(TestCase):
    def test_muzik_ve_gorsel_odalarina_otomatik_dagitim(self):
        from .models import Derslik
        from .services.timetable_disa import etkinlik_plani
        c = ornek_calisma()
        odalar = {ad: Derslik.objects.create(calisma=c, ad=ad) for ad in ("GS-1", "GS-2", "MZ-1", "MZ-2")}
        oda = {g["ders"] + g["sube"]: g["derslik"] for g in etkinlik_plani(c)}
        self.assertEqual(oda["MATEMATİK9/A"], "")
        gsm = Derslik.objects.get(calisma=c, ad=oda["GÖRSEL SANATLAR/MÜZİK9/A"])
        self.assertTrue(gsm.sanal)
        self.assertEqual(gsm.gercek_kumeler, [["GS-1", "GS-2"], ["MZ-1", "MZ-2"]])
        # sabit derslik: Müzik öğretmeni yalnız MZ-1; var olan aynı kümeli sanal derslik yeniden kullanılır
        Derslik.objects.create(calisma=c, ad="GSM-MZ1", sanal=True, gercek_kumeler=[["MZ-1"], ["GS-1", "GS-2"]])
        CalismaOgretmen.objects.filter(calisma=c, ad="AYŞE").update(derslik=odalar["MZ-1"])
        oda = {g["ders"] + g["sube"]: g["derslik"] for g in etkinlik_plani(c)}
        self.assertEqual(oda["GÖRSEL SANATLAR/MÜZİK9/A"], "GSM-MZ1")
        with tempfile.TemporaryDirectory() as d:
            kok = ET.parse(disa_aktar(c, d, "t").fet).getroot()
            self.assertIn("GSM-MZ1", {r.findtext("Name") for r in kok.findall("Rooms_List/Room")})
            self.assertEqual(len(kok.findall("Space_Constraints_List/ConstraintActivityPreferredRoom")), 1)


class Kopyalama(TestCase):
    def test_secili_bolumler(self):
        k = ornek_calisma()
        h = Calisma.objects.create(ad="Yeni", egitim_yili="2026-2027")
        kopyala(k, h, {"atamalar", "ozel"})
        self.assertEqual(h.ogretmenler.count(), 3)          # atama öğretmen ve dersi gerektirir
        self.assertEqual(h.atamalar.count(), 4)
        self.assertEqual(h.kisitlar.count(), 0)
        self.assertEqual(h.nobet_gorevleri.get().ogretmen.ad, "AHMET")
        self.assertEqual(list(h.cuma_ayari.personel.values_list("ad", flat=True)), ["AHMET"])
        self.assertNotEqual(h.atamalar.first().ogretmen.calisma_id, k.pk)


class Personel(TestCase):
    def test_gorev_ve_ttk(self):
        c = ornek_calisma()
        veri = {"personel": [
            {"ad": "AHMET", "gorev": "Öğretmen", "durum": "Görevde", "nobeti_var": True, "brans": "Matematik",
             "cinsiyet": "E", "ttk": "▪ Matematik\n▪ Temel Matematik", "ttk_kaynak": "TTKB"},
            {"ad": "AYŞE", "gorev": "Müdür Yardımcısı", "durum": "Görevde", "nobeti_var": False, "brans": "Müzik",
             "cinsiyet": "K", "ttk": "▪ Müzik", "ttk_kaynak": "TTKB"}]}
        personeli_uygula(c, veri)
        ahmet, ayse = c.ogretmenler.get(ad="AHMET"), c.ogretmenler.get(ad="AYŞE")
        self.assertTrue(ahmet.nobet_tutar)
        self.assertFalse(ayse.nobet_tutar)
        self.assertEqual(ayse.gorev, "mudur_yrd")
        y = OgretmenDersYetkisi.objects.get(ogretmen=ahmet, ders__ad="MATEMATİK")
        self.assertEqual((y.tur, y.kaynak), ("asil", "ttk"))
        # Müzik branşı birleşik "GÖRSEL SANATLAR/MÜZİK" dersinin bir parçasıyla eşleşir
        self.assertEqual(OgretmenDersYetkisi.objects.get(ogretmen=ayse).kaynak, "ttk")
        # ZEKİ'nin Okul Yönetim kaydı/TTK'sı yok: atanmış GSM dersi 'mevcut atama' kaynaklı
        self.assertEqual(OgretmenDersYetkisi.objects.get(ogretmen__ad="ZEKİ").kaynak, "atama")


class Ekranlar(TestCase):
    def test_tum_ekranlar_acilir(self):
        c = ornek_calisma()
        for yol in ["", f"{c.pk}/", f"{c.pk}/ogretmenler/", f"{c.pk}/dersler/", f"{c.pk}/atama/ogretmen/",
                    f"{c.pk}/atama/sube/", f"{c.pk}/kisitlar/", f"{c.pk}/kisitlar/?kategori=ders", f"{c.pk}/ozel/",
                    f"{c.pk}/uretim/"]:
            self.assertEqual(self.client.get("/" + yol).status_code, 200, yol)

    def test_kapali_saat_kaydi_tek_satir(self):
        c = ornek_calisma()
        r = self.client.post(f"/{c.pk}/kisitlar/", {
            "tur": "ogretmen_uygun_degil", "kategori": "ogretmen", "ogretmen": "AHMET",
            "kapali_json": json.dumps({"Çarşamba": [1, 2, 3, 4, 5, 6, 7, 8]})})
        self.assertEqual(r.status_code, 302)
        k = c.kisitlar.filter(tur="ogretmen_uygun_degil", kapsam__ogretmen="AHMET")
        self.assertEqual(k.count(), 1)
        self.assertEqual(k.get().kapsam["kapali"], {"Çarşamba": [1, 2, 3, 4, 5, 6, 7, 8]})

    def test_kisit_formu_ekle_duzenle_sil(self):
        c = ornek_calisma()
        url = f"/{c.pk}/kisitlar/"
        sayfa = self.client.get(url + "?kategori=ogretmen&yeni=ogretmen_max_gun").content.decode()
        self.assertIn('name="k_ogretmenler"', sayfa)
        self.assertNotIn('name="kapsam_json"', sayfa)
        # yeni: seçili öğretmenler (tekrar eden ad bir kez yazılır)
        self.client.post(url, {"tur": "ogretmen_max_gun", "kategori": "ogretmen", "form_modu": "1",
                               "k_deger": "3", "k_ogretmenler_mod": "secili", "k_ogretmenler": ["AHMET", "ZEKİ", "AHMET"]})
        k = c.kisitlar.get(tur="ogretmen_max_gun")
        self.assertEqual(k.kapsam, {"ogretmenler": "tumu", "deger": 3} | {"ogretmenler": ["AHMET", "ZEKİ"]})
        # düzenle: tümü; şemada olmayan anahtar korunur
        k.kapsam["not_alani"] = "x"
        k.save()
        self.client.post(url, {"tur": "ogretmen_max_gun", "kategori": "ogretmen", "form_modu": "1", "kisit": k.pk,
                               "k_deger": "4", "k_ogretmenler_mod": "tumu", "k_ogretmenler": ["AHMET"]})
        k.refresh_from_db()
        self.assertEqual(k.kapsam, {"ogretmenler": "tumu", "deger": 4, "not_alani": "x"})
        # hatalı: gün sayısından büyük, seçili ama boş liste -> kaydedilmez
        for hatali in ({"k_deger": "9", "k_ogretmenler_mod": "tumu"}, {"k_deger": "2", "k_ogretmenler_mod": "secili"}):
            self.client.post(url, {"tur": "ogretmen_max_gun", "kategori": "ogretmen", "form_modu": "1", "kisit": k.pk, **hatali})
            k.refresh_from_db()
            self.assertEqual(k.kapsam["deger"], 4)
        # sil
        self.client.post(url, {"islem": "sil", "kisit": k.pk, "kategori": "ogretmen"})
        self.assertFalse(c.kisitlar.filter(tur="ogretmen_max_gun").exists())

    def test_kisit_formu_istisnalar_ve_haric(self):
        c = ornek_calisma()
        url = f"/{c.pk}/kisitlar/"
        self.client.post(url, {"tur": "ogretmen_max_saat", "kategori": "ogretmen", "form_modu": "1", "k_deger": "6",
                               "k_dengeli": "1", "k_istisnalar_ad": ["AHMET", ""], "k_istisnalar_deger": ["8", ""]})
        self.assertEqual(c.kisitlar.get(tur="ogretmen_max_saat").kapsam,
                         {"deger": 6, "dengeli": True, "istisnalar": {"AHMET": 8}})
        k = c.kisitlar.get(tur="ogretmen_min_saat")
        self.assertIn("AYŞE", self.client.get(url + f"?kategori=ogretmen&duzenle={k.pk}").content.decode())
        self.client.post(url, {"tur": "ogretmen_min_saat", "kategori": "ogretmen", "form_modu": "1", "kisit": k.pk,
                               "k_deger": "2", "k_ogretmenler_mod": "tumu", "k_haric": []})
        k.refresh_from_db()
        self.assertEqual(k.kapsam, {"ogretmenler": "tumu", "haric": [], "deger": 2, "bos_gun_serbest": False})

    def test_atama_ekle_ve_cift_atama_engeli(self):
        c = ornek_calisma()
        mat = c.dersler.get(ad="MATEMATİK")
        zeki = c.ogretmenler.get(ad="ZEKİ")
        s = c.subeler.get(ad="9/A")
        self.client.post(f"/{c.pk}/atama/ogretmen/", {"islem": "ekle", "ogretmen": zeki.pk, "ders": mat.pk,
                                                                "sube": [s.pk]})
        self.assertFalse(c.atamalar.filter(ogretmen=zeki, ders=mat).exists())   # 9/A matematik zaten AHMET'te
        yeni = Sube.objects.create(calisma=c, ad="9/C", duzey=9)
        self.client.post(f"/{c.pk}/atama/ogretmen/", {"islem": "ekle", "ogretmen": zeki.pk, "ders": mat.pk,
                                                                "sube": [yeni.pk]})
        a = c.atamalar.get(ogretmen=zeki, ders=mat)
        self.assertEqual((a.saat, a.blok_yapisi), (5, "2+2+1"))   # düzey saatinden


@skipUnless(KAYNAK.exists() and KURALLAR.exists(), "kaynak .fet bu makinede yok")
class GidisDonus(TestCase):
    """Kaynak .fet + proje kuralları içe aktarılıp dışa aktarılınca, hazırlanmış .fet aynı etkinlik ve kısıtları
    içermeli (mevcut hattın doğrudan ürettiğiyle)."""

    def test_esdeger(self):
        from timetableprogram.timetable.hazirla import hazirla
        c = Calisma.objects.create(ad="gd", egitim_yili="x")
        ice_aktar(c, KAYNAK, KURALLAR)
        with tempfile.TemporaryDirectory() as d:
            sonuc = disa_aktar(c, d)
            h1 = hazirla(KURALLAR, hedef=Path(d) / "orijinal_hazir.fet")
            h2 = hazirla(sonuc.kurallar, hedef=Path(d) / "yeni_hazir.fet")

        def imza(v):
            acts = Counter((tuple(sorted(e.ogretmenler)), e.ders, tuple(e.ogrenciler), e.sure)
                           for e in v.aktif_etkinlikler)
            kis = Counter(k.tur for k in v.zaman_kisitlari + v.mekan_kisitlari if k.aktif)
            return acts, kis
        self.assertEqual(imza(h1.veri), imza(h2.veri))


class AtamaSilme(TestCase):
    def test_tek_sube_silinir_ve_fetten_duser(self):
        c = ornek_calisma()
        ahmet = c.ogretmenler.get(ad="AHMET")
        a9b = c.atamalar.get(ogretmen=ahmet, sube__ad="9/B")
        sayfa = self.client.get(f"/{c.pk}/atama/ogretmen/?ogretmen={ahmet.pk}").content.decode()
        self.assertIn('class="sube-cip"', sayfa)
        self.client.post(f"/{c.pk}/atama/ogretmen/", {"islem": "sil", "ogretmen": ahmet.pk, "atama": a9b.pk})
        self.assertEqual(list(c.atamalar.filter(ogretmen=ahmet).values_list("sube__ad", flat=True)), ["9/A"])
        with tempfile.TemporaryDirectory() as d:
            kok = ET.parse(disa_aktar(c, d, "t").fet).getroot()
        mat = [a for a in kok.findall("Activities_List/Activity") if a.findtext("Subject") == "MATEMATİK"
               and "AHMET" in [t.text for t in a.findall("Teacher")]]
        self.assertTrue(mat and all([s.text for s in a.findall("Students")] == ["9/A"] for a in mat))


class NamazCumaNobeti(TestCase):
    """Yumuşak kural: namaza giden Cuma nöbetçisi olabilir; namaz saatleri kapalı kalır, boş nöbetçi sayılmaz."""

    def test_yumusak_hazirlama_ve_kapali_saat(self):
        from timetableprogram.timetable.hazirla import YapilandirmaHatasi, hazirla
        from timetableprogram.timetable.nobet_dagitim import musait_olmayanlar
        c = ornek_calisma()   # AHMET Cuma namazına gider (5-6. ders)
        CumaNamaziAyari.objects.filter(calisma=c).update(aktif=True)
        NobetGorevi.objects.filter(calisma=c, ogretmen__ad="AHMET").update(gun="Cuma")
        self.assertEqual(c.nobet_ayari.namaz_cuma, "yumusak")
        with tempfile.TemporaryDirectory() as d:
            s = disa_aktar(c, d, "t")
            h = hazirla(s.kurallar, s.fet, Path(d) / "t_hazir.fet")
            na = musait_olmayanlar(h.veri)
            self.assertIn(("Cuma", "5. Ders"), na["AHMET"])
            self.assertIn(("Cuma", "6. Ders"), na["AHMET"])
            es = [k for k in h.veri.kok.find("Time_Constraints_List")
                  .findall("ConstraintActivitiesMaxSimultaneousInSelectedTimeSlots")]
            namazda = [k for k in es if "Cuma namazında" in (k.findtext("Comments") or "")]
            self.assertEqual(len(namazda), 1)
            self.assertEqual(namazda[0].findtext("Max_Number_of_Simultaneous_Activities"), "0")
            # kesin kuralda aynı nöbet hazırlamada hata verir
            na_ = c.nobet_ayari
            na_.namaz_cuma_yumusak = False
            na_.save()
            s = disa_aktar(c, d, "t2")
            with self.assertRaises(YapilandirmaHatasi):
                hazirla(s.kurallar, s.fet, Path(d) / "t2_hazir.fet")

    def test_dagitim_cumadan_kacinir(self):
        from .services.nobet import dagit_ve_kaydet
        c = ornek_calisma()
        CumaNamaziAyari.objects.filter(calisma=c).update(aktif=True)
        na = c.nobet_ayari
        na.gunluk_nobetci = 0
        na.save()
        NobetGorevi.objects.filter(calisma=c).delete()
        dagit_ve_kaydet(c, tekrar=2)
        self.assertNotEqual(c.nobet_gorevleri.get(ogretmen__ad="AHMET").gun, "Cuma")
        # yalnız Cuma izinliyse yumuşak kural yine de verir
        na.yasak_gunler = {"AHMET": [g for g in c.gunler if g != "Cuma"]}
        na.save()
        dagit_ve_kaydet(c, tekrar=2)
        self.assertEqual(c.nobet_gorevleri.get(ogretmen__ad="AHMET").gun, "Cuma")


class BosGunOlamaz(TestCase):
    """Öğretmenin boş günü belli gün olamaz: form → .fet → denetim/iyileştirme → içe aktarma."""

    def test_uc_uca(self):
        from timetableprogram.timetable.dogrulama import denetle
        from timetableprogram.timetable.iyilestir import _Durum
        from timetableprogram.timetable.veri import oku
        c = ornek_calisma()
        url = f"/{c.pk}/kisitlar/"
        sayfa = self.client.get(url + "?kategori=ogretmen&yeni=ogretmen_gelmeli_gun").content.decode()
        self.assertIn('name="k_gunler_gun"', sayfa)
        self.client.post(url, {"tur": "ogretmen_gelmeli_gun", "kategori": "ogretmen", "form_modu": "1", "agirlik": "100",
                               "k_gunler_ad": ["AHMET", "AHMET", "ZEKİ"], "k_gunler_gun": ["Çarşamba", "Pazartesi", "Salı"]})
        k = c.kisitlar.get(tur="ogretmen_gelmeli_gun")
        self.assertEqual(k.kapsam, {"gunler": {"AHMET": ["Pazartesi", "Çarşamba"], "ZEKİ": ["Salı"]}})
        with tempfile.TemporaryDirectory() as d:
            s = disa_aktar(c, d, "t")
            v = oku(s.fet)
            ks = v.kisitlar("ConstraintActivitiesOccupyMinTimeSlotsFromSelection")
            self.assertEqual(len(ks), 3)
            ahmet = {e.id for e in v.aktif_etkinlikler if "AHMET" in e.ogretmenler}
            car = next(x for x in ks if x.eleman.findtext("Comments").endswith("AHMET Çarşamba"))
            self.assertEqual({int(x.text) for x in car.eleman.findall("Activity_Id")}, ahmet)
            self.assertEqual(car.deger("Min_Number_of_Occupied_Time_Slots"), "1")
            self.assertEqual(len(car.eleman.findall("Selected_Time_Slot")), len(c.saatler))
            # AHMET'in tüm dersleri Pazartesi/Salı: Çarşamba boş -> zorunlu ihlal (denetim + arama)
            yer, saat = {}, 0
            for e in sorted(v.aktif_etkinlikler, key=lambda e: e.id):
                gun = "Pazartesi" if saat < 6 else "Salı"
                yer[e.id] = (gun, v.saatler[saat % 6], [])
                saat += e.sure
            hatalar = denetle(v, yer).hatalar
            self.assertTrue(any(h.startswith("Boş gün olamaz: AHMET Çarşamba") for h in hatalar))
            self.assertIn("AHMET", _Durum(v, yer, [], 3, 4, 4, {}).gelmeli)
            def zor(yer):                       # günlük en az ders kuralı bu testin konusu değil
                du = _Durum(v, yer, [], 3, 4, 4, {})
                du.min_saat, du.min_saat_genel = {}, None
                return du.ogretmen_puani("AHMET")[0]
            zor_once = zor(yer)
            ilk = min(ahmet)
            yer[ilk] = ("Çarşamba", v.saatler[0], [])
            self.assertLess(zor(yer), zor_once)
            # içe aktarma kısıtı geri kurar
            c2 = Calisma.objects.create(ad="İçe", egitim_yili="2026-2027")
            ice_aktar(c2, s.fet)
            self.assertEqual(c2.kisitlar.get(tur="ogretmen_gelmeli_gun").kapsam["gunler"],
                             {"AHMET": ["Pazartesi", "Çarşamba"], "ZEKİ": ["Salı"]})


class SerbestBirak(TestCase):
    def test_ogretmen_ve_sube_dersleri_acilir(self):
        from .models import ProgramHucresi, UretimCalistirmasi
        from .services.iyilestirme import ogretmenleri_serbest_birak
        c = ornek_calisma()
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, cikti_klasoru="/yok")
        H = [  # id, öğretmen, şube, gün
            (1, "AHMET", "9/A", "Pazartesi"), (2, "AHMET", "9/B", "Çarşamba"), (3, "AYŞE + ZEKİ", "9/A", "Pazartesi"),
            (4, "ZEKİ", "9/A", "Salı"), (5, "ZEKİ", "9/B", "Çarşamba"), (6, "ZEKİ", "9/B", "Cuma")]
        for i, t, s, g in H:
            ProgramHucresi.objects.create(calistirma=r, etkinlik_id=i, ogretmenler=t, sube=s, ders="X", gun=g, saat="1. Ders")
        def acik():
            return set(r.hucreler.filter(kilitli=False).values_list("etkinlik_id", flat=True))
        ogretmenleri_serbest_birak(r, ["AHMET"], ["Çarşamba"], sube_dahil=False)
        self.assertEqual(acik(), {2})
        ogretmenleri_serbest_birak(r, ["AHMET"], ["Çarşamba"])       # 9/B Çarşamba dersi de açılır
        self.assertEqual(acik(), {2, 5})
        ogretmenleri_serbest_birak(r, ["AHMET"])                     # tüm günler: 9/A Pzt + 9/B Çrş
        self.assertEqual(acik(), {1, 2, 3, 5})
        # ekran üzerinden
        self.client.post(f"/{c.pk}/iyilestirme/{r.pk}/", {"islem": "serbest_birak", "sb_ogretmen": ["ZEKİ"],
                                                                   "sb_gun": ["Cuma"]})
        self.assertEqual(acik(), {6})


class AsamaliGuvenlikAgi(TestCase):
    def test_yeni_ihlal_adimi_disla(self):
        from timetableprogram.timetable.asamali import _yeni_ihlal
        self.assertEqual(_yeni_ihlal(([], 1), [], 1), "")
        self.assertIn("Haftalık boşluk", _yeni_ihlal((["Haftalık boşluk > 5: {'X': 6}"], 1), [], 1))
        self.assertIn("Farklı günlerde", _yeni_ihlal(([], 2), [], 1))


class NobetKapaliIzi(TestCase):
    """Nöbet adımı nöbet günündeki kapalı saatleri açar; hazır dosya yeniden kaynak olunca geri gelmeli."""

    def test_iz_yazilir_ve_geri_yuklenir(self):
        from timetableprogram.timetable.hazirla import hazirla
        from timetableprogram.timetable.veri import oku

        from .services.timetable_ice import _ogretmen_kapalilari, nobet_acilanlari
        c = ornek_calisma()   # AHMET'in nöbeti Salı
        k = c.kisitlar.get(tur="ogretmen_uygun_degil", kapsam__ogretmen="AHMET")
        k.kapsam["kapali"]["Salı"] = [1, 2]
        k.save()
        with tempfile.TemporaryDirectory() as d:
            s = disa_aktar(c, d, "t")
            h = hazirla(s.kurallar, s.fet, Path(d) / "t_hazir.fet")
            h.veri.kaydet(h.hedef)
            hz = oku(h.hedef)
            self.assertNotIn("Salı", _ogretmen_kapalilari(hz.kok, hz.saatler).get("AHMET", {}))
            # pencere sayımında açılan saatler yine kapalıdır (yerleşim için açık)
            from timetableprogram.timetable.nobet_dagitim import musait_olmayanlar, pencere_kapalilari
            self.assertNotIn(("Salı", "1. Ders"), musait_olmayanlar(hz)["AHMET"])
            self.assertIn(("Salı", "1. Ders"), pencere_kapalilari(hz)["AHMET"])
            ekler, _ = nobet_acilanlari(hz.kok, hz.saatler)
            self.assertEqual(ekler, {"AHMET": {"Salı": [1, 2]}})
            # hazır dosya yeniden kaynak: kapalı saatler geri gelir, nöbet günü yine açılır
            h2 = hazirla(s.kurallar, h.hedef, Path(d) / "t_hazir2.fet")
            self.assertTrue(any("geri konuldu" in x for x in h2.rapor.satirlar))
            self.assertEqual(_ogretmen_kapalilari(h2.veri.kok, h2.veri.saatler).get("AHMET"),
                             _ogretmen_kapalilari(hz.kok, hz.saatler).get("AHMET"))

            # izi olmayan eski dosya: referans yoksa uyarı, varsa eski nöbet günü referanstan tamamlanır
            raw = h.hedef.read_text(encoding="utf-8").replace("; nöbet günü açılan kapalı saatler: 1. Ders|2. Ders", "")
            raw = raw.replace("; nöbet günü açılan kapalı saatler: ", "")
            eski = Path(d) / "eski_hazir.fet"
            eski.write_text(raw, encoding="utf-8")
            ev = oku(eski)
            ekler, rapor = nobet_acilanlari(ev.kok, ev.saatler)
            self.assertEqual(ekler, {})
            self.assertTrue(any(x.startswith("UYARI") for x in rapor))
            ekler, _ = nobet_acilanlari(ev.kok, ev.saatler, referans=s.fet, kaynak_yolu=eski)
            self.assertEqual(ekler, {"AHMET": {"Salı": [1, 2]}})
            h3 = hazirla(s.kurallar, eski, Path(d) / "t_hazir3.fet")
            self.assertTrue(any("izi yok" in x for x in h3.hatalar))


class AtanmamisDersler(TestCase):
    def test_silinen_havuza_duser_ve_baska_ogretmene_atanir(self):
        c = ornek_calisma()
        ahmet, zeki = c.ogretmenler.get(ad="AHMET"), c.ogretmenler.get(ad="ZEKİ")
        a9b = c.atamalar.get(ogretmen=ahmet, sube__ad="9/B")
        url = f"/{c.pk}/atama/ogretmen/"
        self.client.post(url, {"islem": "sil", "ogretmen": ahmet.pk, "atama": a9b.pk})
        h = c.atanmamislar.get()
        self.assertEqual((h.ders.ad, h.sube.ad, h.saat, h.blok_yapisi, h.onceki_ogretmen),
                         ("MATEMATİK", "9/B", 5, "2+2+1", "AHMET"))
        sayfa = self.client.get(url + f"?ogretmen={ahmet.pk}").content.decode()
        self.assertIn('id="atanmamis"', sayfa)
        self.assertIn("bu dersi okutuyor", sayfa)   # AHMET başka şubede matematik okutuyor
        from .services.durum import on_kontrol
        self.assertTrue(any("öğretmensiz" in x["metin"] for x in on_kontrol(c)))
        self.client.post(url, {"islem": "havuz_ata", "ogretmen": ahmet.pk, "havuz": h.pk, "atanacak": zeki.pk})
        self.assertFalse(c.atanmamislar.exists())
        yeni = c.atamalar.get(ders__ad="MATEMATİK", sube__ad="9/B")
        self.assertEqual((yeni.ogretmen.ad, yeni.saat, yeni.blok_yapisi), ("ZEKİ", 5, "2+2+1"))

    def test_listeden_cikar_ve_formdan_atama_havuzu_temizler(self):
        c = ornek_calisma()
        ahmet = c.ogretmenler.get(ad="AHMET")
        url = f"/{c.pk}/atama/ogretmen/"
        for a in c.atamalar.filter(ogretmen=ahmet):
            self.client.post(url, {"islem": "sil", "ogretmen": ahmet.pk, "atama": a.pk})
        self.assertEqual(c.atanmamislar.count(), 2)
        self.client.post(url, {"islem": "havuz_sil", "ogretmen": ahmet.pk, "havuz": c.atanmamislar.get(sube__ad="9/A").pk})
        mat = c.dersler.get(ad="MATEMATİK")
        self.client.post(url, {"islem": "ekle", "ogretmen": ahmet.pk, "ders": mat.pk,
                               "sube": [c.subeler.get(ad="9/B").pk]})
        self.assertFalse(c.atanmamislar.exists())


class BransNobetGunleri(TestCase):
    def test_matris_kaydi_yasak_gunlere_yazilir(self):
        c = ornek_calisma()   # AHMET Matematik, nöbeti Salı; AYŞE Müzik, ZEKİ Görsel Sanatlar
        url = f"/{c.pk}/ozel/"
        ayse, zeki = c.ogretmenler.get(ad="AYŞE"), c.ogretmenler.get(ad="ZEKİ")
        ayse.gorev = "kadrolu"
        ayse.save()
        sayfa = self.client.get(url).content.decode()
        self.assertIn('id="nobet-gunleri"', sayfa)
        self.assertIn(f'name="ng_{ayse.pk}"', sayfa)
        izinli = [g for g in c.gunler if g not in ("Pazartesi", "Cuma")]
        self.client.post(url, {"islem": "nobet_gunleri", "ng_ogretmen": [ayse.pk, zeki.pk],
                               f"ng_{ayse.pk}": izinli, f"ng_{zeki.pk}": c.gunler, "brans": ["Müzik"]})
        c.nobet_ayari.refresh_from_db()
        self.assertEqual(c.nobet_ayari.yasak_gunler.get("AYŞE"), ["Pazartesi", "Cuma"])
        self.assertNotIn("ZEKİ", c.nobet_ayari.yasak_gunler)
        sayfa = self.client.get(url).content.decode()
        self.assertNotIn(">serbest<", sayfa.split("AYŞE", 1)[1].split("</tr>", 1)[0])
        # hepsi işaretlenince ya da hiçbiri işaretlenmeyince kısıt kalkar (serbest)
        for gunler in (c.gunler, []):
            self.client.post(url, {"islem": "nobet_gunleri", "ng_ogretmen": [ayse.pk], f"ng_{ayse.pk}": ["Salı"]})
            self.client.post(url, {"islem": "nobet_gunleri", "ng_ogretmen": [ayse.pk], f"ng_{ayse.pk}": gunler})
            c.nobet_ayari.refresh_from_db()
            self.assertNotIn("AYŞE", c.nobet_ayari.yasak_gunler)
        self.assertIn(">serbest<", self.client.get(url).content.decode())


class NobetGunDengesi(TestCase):
    def test_her_gune_hedef_kadar_nobetci_zincirleme_tasima(self):
        from collections import Counter

        from .services.nobet import gunleri_dengele
        gunler = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma"]
        atama, izinli = {}, {}
        for g, n in zip(gunler, [11, 10, 9, 10, 11]):
            for i in range(n):
                atama[f"{g}{i}"] = g
                izinli[f"{g}{i}"] = [g]
        izinli["Cuma0"] = ["Cuma", "Salı"]          # Çarşamba'ya doğrudan gelen yok:
        izinli["Salı0"] = ["Salı", "Çarşamba"]      # Cuma0 → Salı, Salı0 → Çarşamba
        tasimalar, eksik = gunleri_dengele(atama, izinli, gunler, 10)
        self.assertEqual(eksik, [])
        self.assertTrue(all(n >= 10 for n in Counter(atama.values()).values()))
        self.assertEqual(sorted(tasimalar), [("Cuma0", "Cuma", "Salı"), ("Salı0", "Salı", "Çarşamba")])
        # imkânsızsa gün raporlanır
        izinli["Cuma0"] = ["Cuma"]
        atama2 = {t: g for t, g in atama.items()}
        atama2["Salı0"] = "Salı"
        atama2["Cuma0"] = "Cuma"
        atama2["Çarşamba0"] = "Pazartesi"
        izinli["Çarşamba0"] = ["Pazartesi"]
        _, eksik = gunleri_dengele(atama2, izinli, gunler, 10)
        self.assertIn("Çarşamba", eksik)


class NobetYerleri(TestCase):
    def test_tekrarli_ve_bos_yer_duzeltilir(self):
        from .services.nobet import yerleri_duzelt
        c = ornek_calisma()
        ayse, zeki = c.ogretmenler.get(ad="AYŞE"), c.ogretmenler.get(ad="ZEKİ")
        veli = c.ogretmenler.create(ad="VELİ")
        c.nobet_gorevleri.filter(ogretmen__ad="AHMET").update(gun="Pazartesi", yer="Giriş")
        c.nobet_gorevleri.create(ogretmen=veli, gun="Pazartesi", yer="")          # boş yer
        c.nobet_gorevleri.create(ogretmen=ayse, gun="Salı", yer="Bahçe")
        c.nobet_gorevleri.create(ogretmen=zeki, gun="Salı", yer="Bahçe")          # tekrar
        rapor = yerleri_duzelt(c)
        yer = dict(c.nobet_gorevleri.values_list("ogretmen__ad", "yer"))
        self.assertEqual(yer, {"AHMET": "Giriş", "VELİ": "Bahçe", "AYŞE": "Bahçe", "ZEKİ": "Giriş"})
        self.assertEqual(len(rapor), 2)
        # yerden fazla nöbetçi: uyarı
        c.nobet_gorevleri.create(ogretmen=c.ogretmenler.create(ad="ALİ"), gun="Salı", yer="")
        c.nobet_gorevleri.create(ogretmen=c.ogretmenler.create(ad="NURİ"), gun="Salı", yer="")   # ek yer de doldu
        self.assertTrue(any(x.startswith("UYARI") for x in yerleri_duzelt(c)))

    def test_gunluk_en_az_ders_denetimi(self):
        from timetableprogram.timetable.dogrulama import denetle
        from timetableprogram.timetable.veri import oku
        c = ornek_calisma()
        c.kisitlar.filter(tur="ogretmen_min_saat").update(aktif=True)
        with tempfile.TemporaryDirectory() as d:
            v = oku(disa_aktar(c, d, "t").fet)
            yer, saat = {}, 0
            for e in sorted(v.aktif_etkinlikler, key=lambda e: e.id):
                yer[e.id] = ("Pazartesi" if saat < 6 else "Salı", v.saatler[saat % 6], [])
                saat += e.sure
            self.assertTrue(any("günde en az 3 ders" in h for h in denetle(v, yer).hatalar))
            c.kisitlar.filter(tur="ogretmen_min_saat").update(aktif=False)
            v2 = oku(disa_aktar(c, d, "t2").fet)
            self.assertFalse(any("günde en az" in h for h in denetle(v2, yer).hatalar))

    def test_ek_yer_yalniz_yer_yetmeyince(self):
        from .services.nobet import yerleri_duzelt
        c = ornek_calisma()
        c.nobet_gorevleri.all().delete()
        adlar = [c.ogretmenler.create(ad=f"T{i}") for i in range(3)]
        for t, y in zip(adlar, ["A", "B", "GİRİŞ ORTA"]):          # Pazartesi: 3 nöbetçi, 2 normal yer
            c.nobet_gorevleri.create(ogretmen=t, gun="Pazartesi", yer=y)
        c.nobet_gorevleri.create(ogretmen=c.ogretmenler.create(ad="U"), gun="Salı", yer="A")
        c.nobet_gorevleri.create(ogretmen=c.ogretmenler.create(ad="V"), gun="Salı", yer="GİRİŞ ORTA")
        yerleri_duzelt(c)
        self.assertEqual(sorted(c.nobet_gorevleri.filter(gun="Pazartesi").values_list("yer", flat=True)),
                         ["A", "B", "GİRİŞ ORTA"])                 # 3 > 2: ek yer kullanılır
        self.assertEqual(sorted(c.nobet_gorevleri.filter(gun="Salı").values_list("yer", flat=True)),
                         ["A", "B"])                               # 2 nöbetçi: ek yer boşaltılır


class NobetYogunlugu(TestCase):
    def test_ceza_ve_ozet(self):
        from .services.nobet_yogunluk import Yogunluk, ceza_fonksiyonu, ozet, uzaklik
        self.assertEqual((uzaklik(1, 3, 4), uzaklik(3.5, 3, 4), uzaklik(6, 3, 4)), (2, 0.0, 2))
        gunler = ["Pazartesi", "Salı"]
        # A Pazartesi 6 ders, Salı 3 ders; B Pazartesi 3, Salı 6 -> doğru dağılım A:Salı, B:Pazartesi
        y = Yogunluk(kaynak="t", ornek=1, saat_sayisi=2,
                     ders={("A", "Pazartesi"): 6, ("A", "Salı"): 3, ("B", "Pazartesi"): 3, ("B", "Salı"): 6})
        c = ceza_fonksiyonu(y, gunler, 3, 4, 0)
        self.assertLess(c({"A": "Salı", "B": "Pazartesi"}), c({"A": "Pazartesi", "B": "Salı"}))
        self.assertEqual(ozet(y, {"A": "Salı", "B": "Pazartesi"}, 3, 4, 0)["uyan"], 2)

    def test_dagit_yogunluga_gore_takas_yapar(self):
        from timetableprogram.timetable.nobet import NobetGorevi as NG
        from timetableprogram.timetable.nobet_dagitim import dagit

        from .services.nobet_yogunluk import Yogunluk, ceza_fonksiyonu
        c = ornek_calisma()
        with tempfile.TemporaryDirectory() as d:
            from timetableprogram.timetable.veri import oku
            veri = oku(disa_aktar(c, d, "t").fet)
        y = Yogunluk(kaynak="t", ornek=1, saat_sayisi=len(veri.saatler),
                     ders={("AHMET", "Pazartesi"): 6, ("AHMET", "Salı"): 3,
                           ("ZEKİ", "Pazartesi"): 3, ("ZEKİ", "Salı"): 1})
        eski = [NG(gun="Pazartesi", ogretmen="AHMET", yer=""), NG(gun="Salı", ogretmen="ZEKİ", yer="")]
        sonuc = dagit(veri, eski, en_az_bos=0, tekrar=2, ek_ceza=ceza_fonksiyonu(y, c.gunler, 3, 4, 0))
        self.assertEqual(sonuc.atama, {"AHMET": "Salı", "ZEKİ": "Pazartesi"})


class CanliYerlesen(TestCase):
    def test_suren_denemede_yerlesen_sayisi_gosterilir(self):
        import time as _t

        from .models import UretimCalistirmasi
        c = ornek_calisma()
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "p1" / "logs"
            log.mkdir(parents=True)
            (log / "max_placed_activities.txt").write_text(
                "﻿This is the list...\n\n0 Saat 0 Dakika 2 Saniyede 299 ders yerleştirildi\n"
                "0 Saat 0 Dakika 3 Saniyede 300 ders yerleştirildi\n", encoding="utf-8")
            r = UretimCalistirmasi.objects.create(
                calisma=c, no=1, durum="suruyor", cikti_klasoru=d, parametreler={"sure": 600, "paralel": 2},
                metrikler={"timetable_baslangic": _t.time() - 10, "toplam": 636, "denemeler": {
                    "p1": {"ad": "p1", "durum": "suruyor", "yerlesen": 0, "toplam": 636},
                    "p2": {"ad": "p2", "durum": "suruyor", "yerlesen": 0, "toplam": 636}}})
            (Path(d) / "p1" / "canli.txt").write_text("287\n", encoding="utf-8")
            j = self.client.get(f"/{c.pk}/uretim/{r.pk}/durum/").json()
            p1, p2 = j["denemeler"]
            self.assertEqual((p1["yerlesen"], p1["canli"]), (300, True))
            self.assertNotIn("/636", p1["etiket"])     # kartta yalnız süre
            self.assertEqual(j["ilerleme"]["ozet"], "2 deneme: 2 sürüyor")
            self.assertTrue(j["ilerleme"]["etiket"].endswith("/ 600 sn"))
            self.assertEqual(p1["anlik"], 287)
            self.assertFalse(p2["canli"])
            sayfa = self.client.get(f"/{c.pk}/uretim/?run={r.pk}").content.decode()
            self.assertIn("300/636", sayfa)
            self.assertIn("–/636", sayfa)
            self.assertIn("(şu an 287)", sayfa)


class GunlukBosluk(TestCase):
    def test_gunluk_bosluk_fete_yazilir(self):
        from timetableprogram.timetable.hazirla import hazirla
        c = ornek_calisma()
        k = Kisit.objects.create(calisma=c, kategori="ogretmen", tur="ogretmen_max_bosluk_gunluk", agirlik=100,
                                 kapsam={"deger": 2, "istisnalar": {}})
        self.assertIn("günde en fazla 2 boş saat", kapsam_ozeti(k.tur, k.kapsam, c.gunler))
        with tempfile.TemporaryDirectory() as d:
            s = disa_aktar(c, d, "t")
            tl = hazirla(s.kurallar, s.fet, Path(d) / "h.fet").veri.kok.find("Time_Constraints_List")
            self.assertEqual([x.findtext("Max_Gaps") for x in tl.findall("ConstraintTeachersMaxGapsPerDay")
                              if x.findtext("Active") == "true"], ["2"])
            k.kapsam["istisnalar"] = {"AHMET": 3}
            k.save()
            s = disa_aktar(c, Path(d) / "2", "t")
            tl = hazirla(s.kurallar, s.fet, Path(d) / "h2.fet").veri.kok.find("Time_Constraints_List")
            ozel = {x.findtext("Teacher_Name"): x.findtext("Max_Gaps") for x in tl.findall("ConstraintTeacherMaxGapsPerDay")}
            self.assertEqual(ozel["AHMET"], "3")
            self.assertEqual(ozel["ZEKİ"], "2")
            self.assertFalse([x for x in tl.findall("ConstraintTeachersMaxGapsPerDay") if x.findtext("Active") == "true"])


def tam_dolu_sube(c: Calisma) -> Sube:
    """10/A: 19 × 2 saat (BURAK) + iki tekil (REHBER: Rehberlik ve HTDE) = 40 saat, haftası tam dolu."""
    s = Sube.objects.create(calisma=c, ad="10/A", duzey=10)
    t = CalismaOgretmen.objects.create(calisma=c, ad="BURAK", brans="Fizik")
    r = CalismaOgretmen.objects.create(calisma=c, ad="REHBER", brans="Coğrafya")
    blok = CalismaDers.objects.create(calisma=c, ad="BLOK DERS")
    reh = CalismaDers.objects.create(calisma=c, ad="REHBERLİK")
    htde = CalismaDers.objects.create(calisma=c, ad="HTDE")
    blok2 = CalismaDers.objects.create(calisma=c, ad="BLOK DERS 2")      # blok_yapisi en çok 30 karakter: 19 blok iki derse bölünür
    DersAtama.objects.create(calisma=c, ogretmen=t, ders=blok, sube=s, saat=20, blok_yapisi="+".join(["2"] * 10))
    DersAtama.objects.create(calisma=c, ogretmen=t, ders=blok2, sube=s, saat=18, blok_yapisi="+".join(["2"] * 9))
    DersAtama.objects.create(calisma=c, ogretmen=r, ders=reh, sube=s, saat=1, blok_yapisi="1")
    DersAtama.objects.create(calisma=c, ogretmen=r, ders=htde, sube=s, saat=1, blok_yapisi="1")
    return s


class TekilEslestirme(TestCase):
    def test_analiz_oneri_ve_fet(self):
        from timetableprogram.timetable.dogrulama import denetle
        from timetableprogram.timetable.veri import oku

        from .models import UretimCalistirmasi
        from .services import tekil as T
        c = ornek_calisma()
        tam_dolu_sube(c)
        UretimCalistirmasi.objects.create(calisma=c, no=1, durum="takildi", metrikler={"denemeler": {
            "p1": {"toplam": 50, "yerlesen": 49, "yerlesmeyen": ["#2 REHBER | REHBERLİK | 10/A | 1 saat"]},
            "p2": {"toplam": 50, "yerlesen": 50, "yerlesmeyen": []}}})
        a = {s.sube: s for s in T.analiz(c)}
        s = a["10/A"]
        self.assertTrue(s.riskli)
        self.assertFalse(a["9/A"].riskli)               # haftası dolu değil
        self.assertEqual(s.tekiller[0].takilma_metin if s.tekiller[0].ders == "REHBERLİK" else s.tekiller[1].takilma_metin, "1/2")
        self.assertEqual(len(s.oneriler), 1)
        o = s.oneriler[0]
        self.assertTrue(o.onerilir and o.ayni_ogretmen)
        # farklı öğretmenli çift, takılan ders içerse de önerilmez (yalnız isteğe bağlı)
        x = T.Tekil(ogretmenler=["A"], ders="D1", sube="10/A", sira=0, takilma=0.9)
        y = T.Tekil(ogretmenler=["B"], ders="D2", sube="10/A", sira=0, takilma=0.9)
        f = T._cift(x, y, {}, c.gunler, c.saat_nolari, True)
        self.assertFalse(f.onerilir)
        self.assertIn("farklı öğretmen", f.neden)
        self.assertEqual(T.ozet(list(a.values()))["bekleyen"], 1)
        # arayüzden uygula
        url = f"/{c.pk}/ozel/"
        sayfa = self.client.get(url).content.decode()
        self.assertIn('class="adimlar"', sayfa)
        self.assertIn(o.deger, sayfa)
        self.client.post(url, {"islem": "tekil_uygula", "cift": [o.deger]})
        k = c.kisitlar.get(tur=T.TUR)
        self.assertEqual({k.kapsam["a"]["ders"], k.kapsam["b"]["ders"]}, {"REHBERLİK", "HTDE"})
        self.assertIsNone(T.cift_ekle(c, o.a, o.b))     # aynı tekil ikinci kez bağlanmaz
        self.assertIn("art arda", kapsam_ozeti(k.tur, k.kapsam, c.gunler))
        with tempfile.TemporaryDirectory() as d:
            ex = disa_aktar(c, d, "t")
            g = ET.parse(ex.fet).getroot().find("Time_Constraints_List").findall("ConstraintTwoActivitiesGrouped")
            self.assertEqual(len(g), 1)
            ids = [int(g[0].findtext("First_Activity_Id")), int(g[0].findtext("Second_Activity_Id"))]
            self.assertEqual({ex.etkinlikler[i]["ders"] for i in ids}, {"REHBERLİK", "HTDE"})
            veri = oku(ex.fet)
            yer = {i: ("Pazartesi", "1. Ders", []) for i in ex.etkinlikler}
            yer[ids[0]], yer[ids[1]] = ("Salı", "1. Ders", []), ("Salı", "3. Ders", [])
            self.assertTrue(any("Art arda olmalı" in h for h in denetle(veri, yer).hatalar))
            yer[ids[1]] = ("Salı", "2. Ders", [])
            self.assertFalse(any("Art arda olmalı" in h for h in denetle(veri, yer).hatalar))
            # içe aktarma çifti geri okur
            c2 = Calisma.objects.create(ad="geri", egitim_yili="2026-2027")
            ice_aktar(c2, ex.fet)
            k2 = c2.kisitlar.get(tur=T.TUR)
            self.assertEqual({k2.kapsam["a"]["ders"], k2.kapsam["b"]["ders"]}, {"REHBERLİK", "HTDE"})
            self.assertEqual(T.ozet(T.analiz(c2))["kayitli"], 1)
        self.client.post(url, {"islem": "tekil_sil", "kisit": [k.pk]})
        self.assertFalse(c.kisitlar.filter(tur=T.TUR).exists())


class OgretmeneOzelNobetGunu(TestCase):
    def test_ekle_ve_yalniz_uymayani_tasi(self):
        c = ornek_calisma()       # AHMET Salı nöbetçisi (Bahçe)
        c.nobet_ayari.gunluk_nobetci = 0
        c.nobet_ayari.save()
        ahmet = c.ogretmenler.get(ad="AHMET")
        url = f"/{c.pk}/ozel/"
        self.client.post(url, {"islem": "nobet_gunu_ekle", "ogretmen": ahmet.pk, "gunler": ["Perşembe"], "tasi": "1"})
        c.nobet_ayari.refresh_from_db()
        self.assertEqual(c.nobet_ayari.yasak_gunler["AHMET"], ["Pazartesi", "Salı", "Çarşamba", "Cuma"])
        n = c.nobet_gorevleri.get(ogretmen=ahmet)
        self.assertEqual((n.gun, n.yer), ("Perşembe", "Bahçe"))
        sayfa = self.client.get(url).content.decode()
        satir = sayfa.split(f'name="ng_ogretmen" value="{ahmet.pk}"', 1)[0].rsplit("<tr>", 1)[1]
        self.assertIn(">özel<", satir)
        from .services.nobet import uymayanlari_tasi
        self.assertIn("değişiklik yapılmadı", uymayanlari_tasi(c)[0])


class OrtakDersPayi(TestCase):
    def test_fazlalik(self):
        from timetableprogram.timetable.nobet import ortak_fazlalik
        k = {frozenset({"A", "B", "C"}), frozenset({"A", "B"}), frozenset({"D", "E"})}
        self.assertEqual(ortak_fazlalik(k, {"A", "B", "C", "D", "E"}), 3)      # ABC (2) + DE (1) aynı anda
        self.assertEqual(ortak_fazlalik(k, {"A", "B", "X"}), 1)
        self.assertEqual(ortak_fazlalik(k, {"A", "D"}), 0)

    def test_ekibi_ayir(self):
        from .services.nobet import ortak_paylar, ortak_payi_azalt
        c = ornek_calisma()            # AYŞE + ZEKİ 9/A GSM'ye birlikte giriyor
        c.nobet_ayari.gunluk_nobetci = 0
        c.nobet_ayari.save()
        for ad in ("AYŞE", "ZEKİ"):
            NobetGorevi.objects.create(calisma=c, ogretmen=c.ogretmenler.get(ad=ad), gun="Pazartesi", yer=ad)
        self.assertEqual(ortak_paylar(c)["Pazartesi"], 1)
        rapor = ortak_payi_azalt(c)
        self.assertIn("Pazartesi 1→0", rapor[0])
        self.assertFalse(any(ortak_paylar(c).values()))
        gun = dict(c.nobet_gorevleri.values_list("ogretmen__ad", "gun"))
        self.assertNotEqual(gun["AYŞE"], gun["ZEKİ"])
        sayfa = self.client.get(f"/{c.pk}/ozel/").content.decode()
        self.assertIn('value="ortak_pay_azalt"', sayfa)


def _mini_fet(yol: Path, etkinlikler: list[tuple[int, str, str, int]], kisitlar: str = "") -> Path:
    """3 gün × 4 saat; etkinlikler: (id, öğretmen, şube, süre)."""
    gunler = ["Pazartesi", "Salı", "Çarşamba"]
    saatler = [f"{i}. Ders" for i in range(1, 5)]
    ogr = sorted({e[1] for e in etkinlikler})
    sube = sorted({e[2] for e in etkinlikler})
    x = ["<?xml version='1.0' encoding='UTF-8'?><fet version='7.0.8'><Institution_Name>t</Institution_Name>",
         f"<Days_List><Number_of_Days>{len(gunler)}</Number_of_Days>" + "".join(f"<Day><Name>{g}</Name></Day>" for g in gunler) + "</Days_List>",
         f"<Hours_List><Number_of_Hours>{len(saatler)}</Number_of_Hours>" + "".join(f"<Hour><Name>{h}</Name></Hour>" for h in saatler) + "</Hours_List>",
         "<Subjects_List><Subject><Name>D</Name></Subject></Subjects_List>",
         "<Teachers_List>" + "".join(f"<Teacher><Name>{t}</Name></Teacher>" for t in ogr) + "</Teachers_List>",
         "<Students_List>" + "".join(f"<Year><Name>{s}</Name><Number_of_Students>0</Number_of_Students></Year>" for s in sube) + "</Students_List>",
         "<Activities_List>" + "".join(
             f"<Activity><Teacher>{t}</Teacher><Subject>D</Subject><Students>{s}</Students><Duration>{d}</Duration>"
             f"<Total_Duration>{d}</Total_Duration><Id>{i}</Id><Activity_Group_Id>0</Activity_Group_Id><Active>true</Active>"
             "<Comments></Comments></Activity>" for i, t, s, d in etkinlikler) + "</Activities_List>",
         "<Time_Constraints_List><ConstraintBasicCompulsoryTime><Weight_Percentage>100</Weight_Percentage><Active>true</Active>"
         "</ConstraintBasicCompulsoryTime>" + kisitlar + "</Time_Constraints_List>",
         "<Space_Constraints_List></Space_Constraints_List></fet>"]
    yol.write_text("".join(x), encoding="utf-8")
    return yol


class AsamaliIyilestirme(TestCase):
    """Aşamalı iyileştirme: ölçütler, Kempe zinciri, tek saatlik günün giderilmesi, kuralların korunması."""

    def _kur(self, d, kisitlar=""):
        from timetableprogram.timetable.veri import oku
        # A şubesi tam dolu (12 saat): AHMET 4, BURCU 8 ders; B şubesi: AHMET 2 ders (Çarşamba 1 ve 3: arada pencere)
        et = [(i, "AHMET" if i <= 4 else "BURCU", "A", 1) for i in range(1, 13)] + [(13, "AHMET", "B", 1), (14, "AHMET", "B", 1)]
        veri = oku(_mini_fet(Path(d) / "m.fet", et, kisitlar))
        G, H = veri.gunler, veri.saatler
        # AHMET (A): Pazartesi 1-3, Salı 1 (tek saat); BURCU (A): Pazartesi 4, Salı 2-4, Çarşamba 1-4
        konum = {1: (G[0], 0), 2: (G[0], 1), 3: (G[0], 2), 4: (G[1], 0), 5: (G[0], 3), 6: (G[1], 1), 7: (G[1], 2),
                 8: (G[1], 3), 9: (G[2], 0), 10: (G[2], 1), 11: (G[2], 2), 12: (G[2], 3), 13: (G[2], 0), 14: (G[2], 2)}
        yer = {i: (g, H[h], []) for i, (g, h) in konum.items()}
        return veri, yer

    def test_olcutler_ve_nobet_gunu_hariç_denge(self):
        from timetableprogram.timetable.asamali import durum, olcutler
        from timetableprogram.timetable.nobet import NobetGorevi as NG
        with tempfile.TemporaryDirectory() as d:
            veri, yer = self._kur(d)
            o = olcutler(durum(veri, yer, ([], 3, 4, 0, {}), ogle_sonra=2), ayrinti=True)
            self.assertEqual(o["tek"], 2)                       # AHMET Salı, BURCU Pazartesi 1 saat
            self.assertEqual(o["pencere"], 1)                   # AHMET Çarşamba 2. saat
            self.assertEqual(o["ogle_once"], 1)                 # öğle 2. dersten sonra: 2. saat boş, önce ve sonra ders var
            self.assertEqual(o["denge"], 2 + 3)                 # AHMET 3,1,2 → 2; BURCU 1,3,4 → 3
            self.assertEqual(dict(o["ogretmen"]["tek"]), {"AHMET": 1, "BURCU": 1})
            # nöbet günü (Pazartesi) dengeye girmez
            n = durum(veri, yer, ([NG("Pazartesi", "AHMET", "Bahçe")], 3, 4, 0, {}), ogle_sonra=None)
            self.assertEqual(n.ogretmen_olcutleri("AHMET")["denge"], 1)   # Salı 1, Çarşamba 2
            self.assertIsNone(olcutler(n)["ogle_once"])

    def test_kempe_geri_alinir_ve_grup_zorunlu(self):
        import random

        from timetableprogram.timetable.asamali import durum
        k = ("<ConstraintTwoActivitiesGrouped><Weight_Percentage>100</Weight_Percentage><First_Activity_Id>13"
             "</First_Activity_Id><Second_Activity_Id>14</Second_Activity_Id><Active>true</Active></ConstraintTwoActivitiesGrouped>")
        with tempfile.TemporaryDirectory() as d:
            veri, yer = self._kur(d, k)
            s = durum(veri, yer, ([], 3, 4, 0, {}), None, seviye={"pencere": 1})
            self.assertGreaterEqual(s.toplam(), s.Z)            # 13 ve 14 art arda değil: zorunlu ihlal
            ilk = s.cikti()
            rnd = random.Random(3)
            for _ in range(300):
                kume = rnd.choice(s.kumeler)
                a, b = rnd.sample(kume, 2)
                if s.kempe(a, b) is not None:
                    s.geri_al_kempe()
            self.assertEqual(s.cikti(), ilk)
            # Kempe: AHMET'in A şubesi (Salı 1) ↔ BURCU Pazartesi 4 — zincir yalnız iki ders
            self.assertIsNotNone(s.kempe(4, 5))
            self.assertEqual(s.yer[4][:2], ["Pazartesi", 3])
            self.assertEqual(s.yer[5][:2], ["Salı", 0])

    def test_tek_saatlik_gun_giderilir_kurallar_korunur(self):
        from timetableprogram.timetable.asamali import asamali_iyilestir
        from timetableprogram.timetable.dogrulama import denetle
        with tempfile.TemporaryDirectory() as d:
            veri, yer = self._kur(d)
            s = asamali_iyilestir(veri, yer, ([], 3, 4, 0, {}), adim=20000, ogle_sonra=2)
            self.assertEqual(s.baslangic["tek"], 2)
            self.assertEqual(s.bitis["tek"], 0)
            self.assertEqual([a.kod for a in s.asamalar], ["tek", "denge", "ogle_once", "tavan", "pencere"])
            self.assertEqual(s.asamalar[0].durum, "iyilesti")
            # sonraki adımlar önceki ölçütü kötüleştirmez
            for a in s.asamalar:
                self.assertLessEqual(a.sonra["tek"], a.once["tek"])
            self.assertFalse(denetle(veri, s.yer).hatalar)
            # öğle arası yoksa öğle öncesi adımı atlanır
            s2 = asamali_iyilestir(veri, yer, ([], 3, 4, 0, {}), ["ogle_once", "tek"], adim=2000, ogle_sonra=None)
            self.assertEqual([(a.kod, a.durum) for a in s2.asamalar][0], ("tek", "iyilesti"))
            self.assertEqual(s2.asamalar[1].durum, "atlandi")


class CalismaAdTekilTest(TestCase):
    def test_ad_zorunlu_ve_tekil(self):
        veri = {"ad": "Aralık", "egitim_yili": "2026-2027", "donem": "1. Dönem", "kaynak": "bos"}
        self.client.post("/", {**veri, "ad": "  "})
        self.assertEqual(Calisma.objects.count(), 0)
        Calisma.objects.create(ad="Aralık", egitim_yili="2026-2027")
        self.client.post("/", {**veri, "ad": "aralık"})
        self.assertEqual(Calisma.objects.count(), 1)
        # Tekillik formda sağlanır; veritabanında kimlik birincil anahtardır (ad indeksli tekil değil).
        a = Calisma.objects.create(ad="Aralık", egitim_yili="x")
        self.assertNotEqual(a.pk, Calisma.objects.get(egitim_yili="2026-2027").pk)


class CalismaBilgiTest(TestCase):
    def test_ozet_sayilar(self):
        from .services.durum import calisma_bilgileri
        c = ornek_calisma()
        b = calisma_bilgileri([c])[c.pk]
        # 2 şube × (2+2+1) = 6 etkinlik + ortak ders 1 etkinlik; saat 10 + 2 (ortak bir kez)
        self.assertEqual((b["etkinlik"], b["saat"], b["ogretmen"], b["sube"], b["ders"]), (7, 12, 3, 2, 2))


class CalismaSayfalariTest(TestCase):
    def test_sekmeler(self):
        c = ornek_calisma()
        ana = self.client.get(f"/{c.pk}/").content.decode()
        self.assertIn("Ayarlar", ana)
        self.assertNotIn("Hazırlık adımları", ana)
        self.assertIn("Öğretmenler", ana)
        self.assertNotIn(">İyileştirmeler<", ana)
        for yol in ("uretim-iyilestirme/", "cozumler/"):
            self.assertEqual(self.client.get(f"/{c.pk}/{yol}").status_code, 200)
        self.assertIn("İyileştirmeler", self.client.get(f"/{c.pk}/uretim-iyilestirme/").content.decode())


class CokOgretmenliAtamaTest(TestCase):
    def test_tasi_ve_ortak(self):
        c = ornek_calisma()
        ahmet, ayse, zeki = (c.ogretmenler.get(ad=a) for a in ("AHMET", "AYŞE", "ZEKİ"))
        mat = c.dersler.get(ad="MATEMATİK")
        sa = c.subeler.get(ad="9/A")
        url = f"/{c.pk}/atama/ogretmen/"
        # başka öğretmendeki şube "tasi" olmadan eklenemez
        self.client.post(url, {"islem": "ekle", "ogretmen": ayse.pk, "ders": mat.pk, "sube": sa.pk})
        self.assertEqual(c.atamalar.get(ders=mat, sube=sa).ogretmen, ahmet)
        # "tasi" ile alınır; saat ve blok korunur
        self.client.post(url, {"islem": "ekle", "ogretmen": ayse.pk, "ders": mat.pk, "tasi": sa.pk})
        a = c.atamalar.get(ders=mat, sube=sa)
        self.assertEqual((a.ogretmen, a.saat, a.blok_yapisi), (ayse, 5, "2+2+1"))
        self.assertEqual(c.atamalar.filter(ders=mat, sube=sa).count(), 1)
        # sayfa: ortak derste birlikte okutan görünür, şube verisi üç durumlu
        sayfa = self.client.get(f"{url}?ogretmen={ayse.pk}").content.decode()
        self.assertIn("birlikte: ZEKİ", sayfa)
        self.assertIn('"durum": "baska"', sayfa)


class YasamDongusuTest(TestCase):
    """Çalışma: hazırlık → üretim → uygulama; yeni çalışma kopyadan ya da sıfırdan, veri bütünlüğüyle."""

    def _kopya(self, k):
        from .services.calisma_kopyala import BOLUMLER, kopyala
        y = Calisma.objects.create(ad="Kopya", egitim_yili="2026-2027")
        kopyala(k, y, {b for b, _ in BOLUMLER})
        return y

    def test_kopya_damgali_ve_ayri(self):
        from .models import UretimCalistirmasi
        from .services.calisma_kopyala import KOPYALANAN
        k = ornek_calisma()
        r = UretimCalistirmasi.objects.create(calisma=k, no=1, durum="bitti")
        y = self._kopya(k)
        self.assertEqual(y.kaynak_calisma, k)
        for model in (Sube, CalismaOgretmen, CalismaDers, DersAtama, Kisit):
            self.assertEqual(model.objects.filter(calisma=y).count(), model.objects.filter(calisma=k).count(), model)
        # kopya kaynağın satırlarını paylaşmaz: atamaların öğretmen/ders/şubesi yeni çalışmaya ait
        for a in DersAtama.objects.filter(calisma=y):
            self.assertEqual({a.ogretmen.calisma_id, a.ders.calisma_id, a.sube.calisma_id}, {y.pk})
        # üretim ve uygulama kopyalanmaz: yeni çalışma hazırlık aşamasında
        self.assertEqual((y.calistirmalar.count(), y.asama), (0, "hazirlik"))
        self.assertEqual(k.asama, "uretim")
        self.assertTrue(KOPYALANAN)
        self.assertEqual(r.calisma, k)

    def test_uygula_kilitle_geri_al(self):
        from unittest import mock
        from .models import UretimCalistirmasi
        from .services import uygulama as UG
        c = ornek_calisma()
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, durum="bitti", rol="asil")
        with self.assertRaises(UG.UygulamaHatasi):   # onaysız çözüm uygulanamaz
            UG.uygula(c, r)
        r.kabul_cozum = "cozum_x/timetables/p"
        r.save()
        with mock.patch("timetableprogram.timetable.sonuclar.cozum_getir", return_value=object()):
            u = UG.uygula(c, r)
        c.refresh_from_db()
        self.assertEqual((c.durum, c.asama, u.aktif), ("yayinda", "uygulandi", True))
        self.assertEqual(u.ozet["etkinlik"], 7)
        # kilit: yazma işlemleri engellenir, okuma serbest
        self.client.post(f"/{c.pk}/atama/ogretmen/", {"islem": "sil", "ogretmen": 1, "atama": 1})
        self.assertEqual(c.atamalar.count(), 4)
        self.assertEqual(self.client.get(f"/{c.pk}/atama/ogretmen/").status_code, 200)
        # aynı dönemde yenisi uygulanınca önceki pasife düşer
        y = self._kopya(c)
        y.ad = "Yeni"
        y.save()
        r2 = UretimCalistirmasi.objects.create(calisma=y, no=1, durum="bitti", rol="asil", kabul_cozum="cozum_y/timetables/p")
        with mock.patch("timetableprogram.timetable.sonuclar.cozum_getir", return_value=object()):
            UG.uygula(y, r2)
        c.refresh_from_db()
        self.assertFalse(c.uygulama.aktif)
        self.assertEqual(c.durum, "arsiv")
        # geri alınca düzenlenebilir
        UG.geri_al(y)
        y.refresh_from_db()
        self.assertEqual((y.durum, y.asama), ("taslak", "uretim"))


class AsilCatalTest(TestCase):
    """Çalışmada tek asıl üretim; çatal yalnız asıldan; yeni asıl eskisini arşive alır."""

    def _baslat(self, c, p=None, kaynak=None):
        from unittest import mock
        from .services import uretim as U
        with mock.patch.object(U, "calisan", return_value=None), mock.patch.object(U, "uyku_kilidi", return_value=["true"]), \
                mock.patch.object(U.subprocess, "Popen") as po, \
                mock.patch.object(U, "kok", return_value=Path(tempfile.mkdtemp())):
            po.return_value.pid = 1
            return U.baslat(c, p or {}, kaynak)

    def test_tek_asil_ve_catal(self):
        from django.db import IntegrityError
        c = ornek_calisma()
        a1 = self._baslat(c)
        self.assertEqual((a1.rol, c.asil_uretim), ("asil", a1))
        cat = self._baslat(c, kaynak=a1)
        self.assertEqual((cat.rol, cat.kaynak_calistirma), ("catal", a1))
        # çatal çatallanamaz
        with self.assertRaises(RuntimeError):
            self._baslat(c, kaynak=cat)
        # nöbet simülasyonu asıl/çatal sayılmaz
        sim = self._baslat(c, {"nobetsiz": True})
        self.assertEqual(sim.rol, "simulasyon")
        self.assertEqual(c.asil_uretim, a1)
        # asıl varken kaynaksız üretim sıfırdan aday (çatal) olur, asılı bozmaz
        aday = self._baslat(c)
        self.assertEqual((aday.rol, aday.kaynak_calistirma), ("catal", None))
        self.assertEqual(c.asil_uretim, a1)
        self.assertEqual(c.calistirmalar.filter(rol="asil").count(), 1)
        # veritabanı da ikinci asılı reddeder
        with self.assertRaises(IntegrityError), transaction.atomic():
            UretimCalistirmasi.objects.create(calisma=c, no=99, rol="asil")

    def test_catal_onayi_asil_yerine_gecer(self):
        from unittest import mock
        from .services import iyilestirme as I
        c = ornek_calisma()
        a = self._baslat(c)
        cat = self._baslat(c, kaynak=a)
        diger = self._baslat(c, kaynak=a)
        # onayla_ve_yayinla'nın rol değiştiren kısmını denetim/dosya işlerinden bağımsız sına
        with mock.patch.object(I, "yukle") as yk:
            yk.return_value.denetim.return_value.hatalar = []
            with mock.patch.object(I.uretim, "deneme_xml", return_value=None), self.assertRaises(RuntimeError):
                I.onayla_ve_yayinla(cat)
        cat.refresh_from_db()
        self.assertEqual(cat.rol, "catal")   # onay tamamlanmadıysa rol değişmez
        # doğrudan kural: onaylanan çatal asıl olur, eski asıl ve kardeş çatal arşive düşer
        with transaction.atomic():
            c.calistirmalar.filter(rol__in=("asil", "catal")).exclude(pk=cat.pk).update(rol="eski")
            cat.rol = "asil"; cat.save()
        self.assertEqual(sorted(c.calistirmalar.values_list("rol", flat=True)), ["asil", "eski", "eski"])
        self.assertEqual((a.pk != cat.pk, diger.pk != cat.pk), (True, True))


class AsilYapTest(AsilCatalTest):
    def test_catal_asil_yap(self):
        from .services import iyilestirme as I
        c = ornek_calisma()
        a = self._baslat(c)
        cat = self._baslat(c, kaynak=a)
        kardes = self._baslat(c, kaynak=a)
        with self.assertRaises(RuntimeError):          # içe alınmamış çatal geçemez
            I.asil_yap(cat)
        cat.secili_deneme = "p1"; cat.save()
        with self.assertRaises(RuntimeError):          # asıl çatal değildir
            I.asil_yap(a)
        eski = I.asil_yap(cat)
        self.assertEqual(eski, a)
        roller = {r.pk: r.rol for r in c.calistirmalar.all()}
        self.assertEqual((roller[cat.pk], roller[a.pk], roller[kardes.pk]), ("asil", "eski", "eski"))


class KilitsizKopyaTest(TestCase):
    def test_uretim_kilitleri_ayiklanir(self):
        from .services import uretim as U
        d = Path(tempfile.mkdtemp())
        fet = d / "a_hazir.fet"
        fet.write_text('<fet><Time_Constraints_List>'
                       '<ConstraintActivityPreferredStartingTime><Activity_Id>1</Activity_Id><Comments>timetablekopru: kilit</Comments></ConstraintActivityPreferredStartingTime>'
                       '<ConstraintActivityPreferredStartingTime><Activity_Id>2</Activity_Id><Comments>başka</Comments></ConstraintActivityPreferredStartingTime>'
                       '</Time_Constraints_List></fet>', encoding="utf-8")
        hedef = d / "kopya.fet"
        self.assertEqual(U.kilitsiz_kopya(fet, hedef), 1)
        self.assertEqual(hedef.read_text(encoding="utf-8").count("<Activity_Id>"), 1)
        self.assertEqual(fet.read_text(encoding="utf-8").count("<Activity_Id>"), 2)   # kaynak değişmez


class YedekTest(TestCase):
    def test_yedek_al_ve_yukle(self):
        from unittest import mock
        from .models import ProgramHucresi, UretimCalistirmasi
        from .services import uretim as U
        c = ornek_calisma()
        d = Path(tempfile.mkdtemp())
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, rol="asil", cikti_klasoru=str(d), secili_deneme="p1")
        self.assertIsNone(U.yedek_al(r, "x"))                       # değişiklik/kilit yok → yedek yok
        ProgramHucresi.objects.create(calistirma=r, etkinlik_id=1, gun="Salı", saat="3. Ders", degisti=True, kilitli=True)
        ad = U.yedek_al(r, "deneme")
        self.assertTrue(ad)
        self.assertEqual(U.yedekler(r)[0]["degisen"], 1)
        # geri yükleme: ham içe alma taklit edilir; yedekteki konum, değişti ve kilit işaretleri döner
        def sahte_ice_al(run, deneme, yedekle=True):
            run.hucreler.all().delete()
            ProgramHucresi.objects.create(calistirma=run, etkinlik_id=1, gun="Pazartesi", saat="1. Ders")
            return 1
        with mock.patch.object(U, "ice_al", side_effect=sahte_ice_al):
            U.yedekten_yukle(r, ad)
        h = r.hucreler.get(etkinlik_id=1)
        self.assertEqual((h.gun, h.saat, h.degisti, h.kilitli), ("Salı", "3. Ders", True, True))
        with self.assertRaises(RuntimeError):                       # listede olmayan ad (yol taşması) reddedilir
            U.yedekten_yukle(r, "../../etc/passwd")


class OdakLnsTest(TestCase):
    def test_alt_problem_bosluk_siniri_ve_odak_siniflari(self):
        import random
        from types import SimpleNamespace
        from timetableprogram.timetable.lns import _alt_problem_yaz, _sinif_sec_odak
        d = Path(tempfile.mkdtemp())
        fet = d / "a.fet"
        fet.write_text("<fet><Time_Constraints_List></Time_Constraints_List></fet>", encoding="utf-8")
        _alt_problem_yaz(fet, {7: ("Salı", "3. Ders", [])}, set(), d / "b.fet", {"AHMET": 2})
        b = (d / "b.fet").read_text(encoding="utf-8")
        self.assertIn("<ConstraintTeacherMaxGapsPerWeek>", b)
        self.assertIn("<Max_Gaps>2</Max_Gaps>", b)
        self.assertEqual(b.count("<ConstraintActivityPreferredStartingTime>"), 1)
        # odak öğretmenin sınıfları komşularıyla birlikte seçilir
        akt = {1: SimpleNamespace(ogretmenler=["A"], ogrenciler=["9/A"]), 2: SimpleNamespace(ogretmenler=["A", "B"], ogrenciler=["9/B"]),
               3: SimpleNamespace(ogretmenler=["B"], ogrenciler=["10/A"]), 4: SimpleNamespace(ogretmenler=["C"], ogrenciler=["11/A"])}
        sec = _sinif_sec_odak(SimpleNamespace(akt=akt), random.Random(1), 3, {"A"})
        self.assertEqual(len(sec), 3)
        self.assertTrue(sec & {"9/A", "9/B"})


class AsamaVarsayilanTest(TestCase):
    def test_varsayilan_yalniz_tavan_ve_pencere(self):
        from timetableprogram.timetable.asamali import SIRA, VARSAYILAN
        self.assertEqual(VARSAYILAN, ["tavan", "pencere"])
        self.assertTrue(set(VARSAYILAN) <= set(SIRA))
        self.assertEqual([m for m in SIRA if m in VARSAYILAN], VARSAYILAN)      # sıra SIRA ile uyumlu


class TavanSinirTest(TestCase):
    def test_tavan_siniri_sert(self):
        import random
        from types import SimpleNamespace
        from timetableprogram.timetable.lns import _tavan_siniri
        akt = {1: SimpleNamespace(ogretmenler=["A", "B"]), 2: SimpleNamespace(ogretmenler=["C"]),
               3: SimpleNamespace(ogretmenler=["D"])}
        bos = {"A": 4, "B": 1, "C": 2, "D": 9}
        d = SimpleNamespace(akt=akt, ogr=set(bos), timetable_bosluk=lambda t: bos[t])
        # odak yok: tavanı aşmayanlar tavana, aşanlar güncel boşluğa sabitlenir; D serbest değil
        self.assertEqual(_tavan_siniri(d, {1, 2}, 2, random.Random(1), 0.0), {"A": 4, "B": 2, "C": 2})
        # odak her zaman: tavanı aşan tek öğretmen (A) bir azaltılır
        self.assertEqual(_tavan_siniri(d, {1, 2}, 2, random.Random(1), 1.0), {"A": 3, "B": 2, "C": 2})
        # tavanı aşan yoksa odak sınırı konmaz
        self.assertEqual(_tavan_siniri(d, {2}, 2, random.Random(1), 1.0), {"C": 2})


class OdakLnsDongusuTest(TestCase):
    """LNS odak döngüsü (FET ve ölçüm taklit edilir): pencereyi net azaltan ve puanı kötüleştirmeyen sonuç otomatik
    kabul edilir; penceresi azalan öğretmen aramadan çıkar; hepsi bitince arama durur."""

    def test_kabul_ve_aramadan_cikma(self):
        from types import SimpleNamespace
        from unittest import mock
        from timetableprogram.timetable import lns as L

        class Sahte:
            def __init__(self, veri, yer, *a, **k):
                self.yer = yer
                self.ogr = {"A": 1, "B": 1}
                self.akt = {1: SimpleNamespace(ogretmenler=["A"], ogrenciler=["9/A"]),
                            3: SimpleNamespace(ogretmenler=["B"], ogrenciler=["9/B"])}

            def pencere_sayisi(self, t):
                return sum(1 for g, _, _ in self.yer.values() if g == f"{t}")

            timetable_bosluk = pencere_sayisi

            def toplam(self):
                return float(len(self.yer))

        d = Path(tempfile.mkdtemp())
        fet = d / "a.fet"
        fet.write_text("<fet><Time_Constraints_List></Time_Constraints_List></fet>", encoding="utf-8")
        (d / "out").mkdir()
        (d / "out" / "x_activities.xml").write_text("<a/>", encoding="utf-8")
        y0 = {1: ("A", "1", []), 2: ("A", "1", []), 3: ("B", "1", []), 4: ("B", "1", [])}   # A:2, B:2 pencere
        y1 = {1: ("A", "1", []), 3: ("B", "1", []), 4: ("B", "1", [])}                      # A:1 (azaldı), B:2
        y2 = {1: ("A", "1", []), 3: ("B", "1", [])}                                         # B:1 (azaldı)
        kotu = {1: ("A", "1", []), 3: ("B", "1", []), 4: ("B", "1", []), 5: ("B", "1", [])}  # A:1 ama B:3 (zarar)
        sirali = iter([kotu, y1, y2])
        mesajlar = []
        with mock.patch.object(L, "_Durum", Sahte), \
                mock.patch.object(L, "calistir", return_value=SimpleNamespace(durum="basarili", sonuc_dizini=str(d / "out"))), \
                mock.patch.object(L, "yerlesim_oku", side_effect=lambda _x: next(sirali)):
            r = L.lns(SimpleNamespace(), fet, y0, [], d / "calisma", tur=6, paralel=1, sure=1, ilerleme=mesajlar.append,
                      odak={"A", "B"})
        self.assertEqual(r.yer, y2)
        self.assertTrue(any("kabul edilmedi" in m and "en az zararlısı" in m for m in mesajlar))   # net kazancı olmayan sonuç reddedildi
        self.assertTrue(any("aramadan çıktı" in m for m in mesajlar))
        self.assertIn("Tüm odak öğretmenler", mesajlar[-1])                                # hepsi bitince durdu

    def test_net_kazanc_telafi_edilen_zarar_kabul_edilir(self):
        from types import SimpleNamespace
        from unittest import mock
        from timetableprogram.timetable import lns as L

        class Sahte:
            def __init__(self, veri, yer, *a, **k):
                self.yer = yer
                self.ogr = {"A": 1, "B": 1}
                self.akt = {1: SimpleNamespace(ogretmenler=["A"], ogrenciler=["9/A"]),
                            3: SimpleNamespace(ogretmenler=["B"], ogrenciler=["9/B"])}

            def pencere_sayisi(self, t):
                return sum(1 for g, _, _ in self.yer.values() if g == t)

            timetable_bosluk = pencere_sayisi

            def toplam(self):
                return float(len(self.yer))

        d = Path(tempfile.mkdtemp())
        fet = d / "a.fet"
        fet.write_text("<fet><Time_Constraints_List></Time_Constraints_List></fet>", encoding="utf-8")
        (d / "out").mkdir()
        (d / "out" / "x_activities.xml").write_text("<a/>", encoding="utf-8")
        y0 = {1: ("A", "1", []), 2: ("A", "1", []), 3: ("A", "1", []), 4: ("B", "1", []), 5: ("B", "1", [])}  # A:3, B:2
        net = {1: ("A", "1", []), 4: ("B", "1", []), 5: ("B", "1", []), 6: ("B", "1", [])}                   # A:1 (-2), B:3 (+1)
        mesajlar = []
        with mock.patch.object(L, "_Durum", Sahte), \
                mock.patch.object(L, "calistir", return_value=SimpleNamespace(durum="basarili", sonuc_dizini=str(d / "out"))), \
                mock.patch.object(L, "yerlesim_oku", return_value=net):
            r = L.lns(SimpleNamespace(), fet, y0, [], d / "calisma", tur=1, paralel=1, sure=1, ilerleme=mesajlar.append,
                      odak={"A", "B"})
        self.assertEqual(r.yer, net)                      # B arttı ama toplam odak penceresi 5 → 4: kabul
        self.assertTrue(any("net odak penceresi -1" in m for m in mesajlar))


class OnerilenAkisTest(TestCase):
    def test_onerilen_akis_gecerli_adimlar(self):
        from timetableprogram.timetable.asamali import ONERILEN, SIRA
        self.assertTrue(set(ONERILEN["asamalar"]) <= set(SIRA))
        self.assertTrue(set(ONERILEN["lns_adimlar"]) <= set(ONERILEN["asamalar"]))
        self.assertEqual(ONERILEN["yontem"], "lns")

    def test_komut_lns_adimlar_bagimsizdir(self):
        from django.core.management import load_command_class
        p = load_command_class("timetableprogram", "timetable_iyilestir").create_parser("manage.py", "x")
        o = p.parse_args(["d", "k.xml", "--amac", "asamali", "--yontem", "lns", "--lns-adimlar", "tavan"])
        self.assertEqual(o.lns_adimlar, "tavan")
        self.assertEqual(p.parse_args(["d", "k.xml"]).lns_adimlar, "")


class KuralDegisiklikIzlemeTest(TestCase):
    def test_kisit_kaydi_zaman_damgasini_gunceller_ve_isi_isaretler(self):
        import time
        from types import SimpleNamespace

        from timetablekopru.models import Kisit
        from timetablekopru.services.iyilestirme import _kural_degisti
        c = Calisma.objects.create(ad="kd", egitim_yili="x")
        self.assertIsNone(c.kural_degisiklik)
        r = SimpleNamespace(calisma=c)
        baslangic = {"baslangic_ts": time.time()}
        self.assertFalse(_kural_degisti(r, baslangic))          # henüz değişiklik yok
        time.sleep(0.05)
        Kisit.objects.create(calisma=c, kategori="ogretmen", tur="x", kapsam={})
        c.refresh_from_db()
        self.assertIsNotNone(c.kural_degisiklik)
        self.assertTrue(_kural_degisti(r, baslangic))           # iş başladıktan sonra değişti
        self.assertFalse(_kural_degisti(r, {"baslangic_ts": time.time() + 5}))   # iş sonradan başladı

    def test_kisit_silme_de_isaretler(self):
        from timetablekopru.models import Kisit
        c = Calisma.objects.create(ad="kd2", egitim_yili="x")
        k = Kisit.objects.create(calisma=c, kategori="ogretmen", tur="x", kapsam={})
        Calisma.objects.filter(pk=c.pk).update(kural_degisiklik=None)
        k.delete()
        c.refresh_from_db()
        self.assertIsNotNone(c.kural_degisiklik)

    def test_ayar_sayfasi_disinda_uyari_yok(self):
        from types import SimpleNamespace

        from timetablekopru.templatetags.timetablekopru_ek import iyilestirme_suren
        c = Calisma.objects.create(ad="kd3", egitim_yili="x")
        istek = SimpleNamespace(resolver_match=SimpleNamespace(url_name="iyilestirme"))
        self.assertEqual(iyilestirme_suren(c, istek), [])


class KabulAdiTest(TestCase):
    def test_ayni_ad_varsa_surum_eki_eklenir(self):
        from timetablekopru.services.iyilestirme import _kabul_adi
        self.assertEqual(_kabul_adi("cozum_x", lambda a: False), "cozum_x")
        self.assertEqual(_kabul_adi("cozum_x", lambda a: a == "cozum_x"), "cozum_x_v2")
        self.assertEqual(_kabul_adi("cozum_x", lambda a: a in ("cozum_x", "cozum_x_v2")), "cozum_x_v3")


class IyilestirmeSablonuTest(TestCase):
    def test_odak_paralel_alani_aşamalı_is_yokken_de_derlenir(self):
        """asama_ayar boş ({}) iken filtre argümanındaki eksik anahtar VariableDoesNotExist vermemeli."""
        from django.template import engines
        sablon = engines["django"].from_string("{% firstof odak_son.bilgi.paralel asama_ayar.paralel 8 %}")
        self.assertEqual(sablon.render({"odak_son": None, "asama_ayar": {}}), "8")
        self.assertEqual(sablon.render({"odak_son": None, "asama_ayar": {"paralel": 4}}), "4")
        self.assertEqual(sablon.render({"odak_son": {"bilgi": {"paralel": 12}}, "asama_ayar": {}}), "12")


class UygulamaKilidiTest(TestCase):
    def setUp(self):
        from timetablekopru.models import UygulananCalisma
        self.c = Calisma.objects.create(ad="kilit", egitim_yili="x")
        r = UretimCalistirmasi.objects.create(calisma=self.c, no=1, durum="bitti", rol="asil")
        UygulananCalisma.objects.create(calisma=self.c, calistirma=r, cozum_kimlik="x")
        self.r = r

    def test_oneri_yenileme_uygulanmis_calismada_engellenmez(self):
        from unittest import mock
        with mock.patch("timetablekopru.services.iyilestirme.oneriler_hesapla", return_value=3) as hesap:
            yanit = self.client.post(f"/{self.c.pk}/iyilestirme/{self.r.pk}/", {"islem": "oneriler"})
        hesap.assert_called_once()
        self.assertNotIn("/cozumler/", yanit.headers.get("Location", ""))

    def test_diger_islemler_uygulanmis_calismada_kilitli(self):
        yanit = self.client.post(f"/{self.c.pk}/iyilestirme/{self.r.pk}/", {"islem": "tumunu_kilitle"})
        self.assertEqual(yanit.status_code, 302)
        self.assertIn(f"/{self.c.kisa_ad}/cozumler/", yanit.headers["Location"])


class CozumuIyilestirmeyeAlTest(TestCase):
    def setUp(self):
        self.c = Calisma.objects.create(ad="iyi", egitim_yili="x")
        self.r = UretimCalistirmasi.objects.create(calisma=self.c, no=1, durum="bitti", rol="asil", kabul_cozum="cz/timetables/x")

    def test_cozum_yuklenir_ve_iyilestirme_sayfasina_gider(self):
        from unittest import mock
        with mock.patch("timetablekopru.services.iyilestirme.kabul_cozumden_yukle", return_value=("p1", 7)) as y:
            yanit = self.client.post(f"/{self.c.pk}/cozumler/iyilestir/", {"calistirma": self.r.pk})
        y.assert_called_once()
        self.assertEqual(yanit.headers["Location"], f"/{self.c.kisa_ad}/iyilestirme/{self.r.pk}/")

    def test_onaysiz_calistirma_404(self):
        r2 = UretimCalistirmasi.objects.create(calisma=self.c, no=2, durum="bitti", rol="catal")
        self.assertEqual(self.client.post(f"/{self.c.pk}/cozumler/iyilestir/", {"calistirma": r2.pk}).status_code, 404)

    def test_sayfada_dugme_var(self):
        from unittest import mock
        with mock.patch("timetableprogram.timetable.sonuclar.cozum_getir", return_value=mock.MagicMock(tarih=None, kimlik="k")):
            html = self.client.get(f"/{self.c.pk}/cozumler/").content.decode()
        self.assertIn("İyileştirmeye Al", html)


class KuralKaydiTest(TestCase):
    def setUp(self):
        from .models import NobetAyari
        self.c = Calisma.objects.create(ad="kk", egitim_yili="x")
        self.o = CalismaOgretmen.objects.create(calisma=self.c, ad="A B")
        Kisit.objects.create(calisma=self.c, kategori="ogretmen", tur="x", kapsam={"o": 1}, agirlik=100)
        NobetAyari.objects.update_or_create(calisma=self.c, defaults={"min_ders": 3})

    def test_ayni_kural_farksiz(self):
        from .services import kural_kaydi as KK
        self.assertEqual(KK.fark(self.c, KK.al(self.c)), [])

    def test_degisiklik_fark_olarak_gorunur(self):
        from .services import kural_kaydi as KK
        kayit = KK.al(self.c)
        self.c.kisitlar.all().delete()
        self.c.nobet_ayari.min_ders = 2
        self.c.nobet_ayari.save()
        f = KK.fark(self.c, kayit)
        self.assertEqual(len(f), 2)

    def test_geri_koy(self):
        from .services import kural_kaydi as KK
        kayit = KK.al(self.c)
        self.c.kisitlar.all().delete()
        self.c.nobet_ayari.min_ders = 2
        self.c.nobet_ayari.save()
        KK.geri_koy(self.c, kayit)
        self.assertEqual(KK.fark(self.c, kayit), [])


class CozumdenYeniCalismaTest(TestCase):
    def test_yeni_calisma_cozumun_kurallariyla_olusur(self):
        from .services import kural_kaydi as KK
        c = Calisma.objects.create(ad="kaynak", egitim_yili="2026")
        CalismaOgretmen.objects.create(calisma=c, ad="A B")
        Kisit.objects.create(calisma=c, kategori="ogretmen", tur="x", kapsam={"o": 1}, agirlik=100)
        kayit = KK.al(c)
        c.kisitlar.all().delete()                                  # üretimden sonra kullanıcı kuralı sildi
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, durum="bitti", rol="asil", kabul_cozum="k/t/x", kural_kaydi=kayit)
        yanit = self.client.post(f"/{c.pk}/cozumler/yeni-calisma/", {"calistirma": r.pk})
        self.assertEqual(yanit.status_code, 302)
        y = Calisma.objects.exclude(pk=c.pk).get()
        self.assertEqual(y.kaynak_calisma_id, c.pk)
        self.assertEqual(y.kisitlar.count(), 1)                    # çözümdeki kural geri geldi
        self.assertEqual(c.kisitlar.count(), 0)                    # kaynak değişmedi
        self.assertEqual(y.ogretmenler.count(), 1)
        self.client.post(f"/{c.pk}/cozumler/yeni-calisma/", {"calistirma": r.pk})
        self.assertEqual(Calisma.objects.count(), 3)               # ad çakışması numaralanır


class OnerilenDenemeTest(TestCase):
    def test_en_iyi_deneme_secilir_esitlikte_oneri_yok(self):
        from .services.uretim import onerilen_deneme
        def d(**k):
            return {"durum": "bitti", "yerlesen": 636, "toplam": 636, "zorunlu": 0, "nobet_gun": 5, "nobet_uygun": 5,
                    "yumusak": 5, "bosluk4": 25, "bosluk": 178, **k}
        self.assertEqual(onerilen_deneme({"p2": d(), "p4": d(bosluk4=20)}), "p4")
        self.assertEqual(onerilen_deneme({"p2": d(), "p4": d()}), "")                        # eşit: öneri yok
        self.assertEqual(onerilen_deneme({"p2": d(), "p3": {"durum": "takildi", "yerlesen": 632, "toplam": 636}}), "")  # tek aday
        self.assertEqual(onerilen_deneme({"p1": d(nobet_uygun=4), "p2": d(bosluk=300)}), "p2")  # nöbet boşluktan önce


class CozumDuzenleSilTest(TestCase):
    def setUp(self):
        self.c = Calisma.objects.create(ad="ds", egitim_yili="x")
        self.r = UretimCalistirmasi.objects.create(calisma=self.c, no=1, durum="bitti", rol="asil", kabul_cozum="kok_x/timetables/y")

    def test_not_kaydedilir(self):
        self.client.post(f"/{self.c.pk}/cozumler/duzenle/", {"calistirma": self.r.pk, "not_metni": " iyi çözüm "})
        self.r.refresh_from_db()
        self.assertEqual(self.r.kabul_notu, "iyi çözüm")

    def test_sil_klasoru_tasir_kaydi_kaldirir(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t, mock.patch("timetableprogram.timetable.sonuclar.cikti_koku", return_value=Path(t).resolve() / "k"), \
                mock.patch("timetableprogram.timetable.sonuclar.calisma_koku", return_value=Path(t).resolve() / "c"):
            (Path(t) / "k" / "kok_x").mkdir(parents=True)
            self.client.post(f"/{self.c.pk}/cozumler/sil/", {"calistirma": self.r.pk})
            self.assertFalse((Path(t) / "k" / "kok_x").exists())
            self.assertEqual(len(list((Path(t) / "c" / "_silinen").iterdir())), 1)
        self.r.refresh_from_db()
        self.assertEqual(self.r.kabul_cozum, "")

    def test_uygulanmis_cozum_silinmez(self):
        from .models import UygulananCalisma
        UygulananCalisma.objects.create(calisma=self.c, calistirma=self.r, cozum_kimlik="x")
        self.client.post(f"/{self.c.pk}/cozumler/sil/", {"calistirma": self.r.pk})
        self.r.refresh_from_db()
        self.assertNotEqual(self.r.kabul_cozum, "")


class NobetTakasSayfasiTest(TestCase):
    def test_sayfa_takas_onerisini_gosterir(self):
        from unittest import mock
        c = Calisma.objects.create(ad="nt", egitim_yili="x")
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, durum="bitti", rol="asil", secili_deneme="p1")
        sonuc = {"takaslar": [{"a": "A B", "b": "C D", "a_gun": "Salı", "b_gun": "Cuma", "kazanc": 3,
                               "a_once": 3, "a_sonra": 0, "b_once": 1, "b_sonra": 1}], "once": 170, "sonra": 167, "nobetci": 2}
        with mock.patch("timetablekopru.services.nobet_takas.hesapla", return_value=sonuc), \
                mock.patch("timetablekopru.views._nobet_baglami", return_value={}):
            html = self.client.get(f"/{c.pk}/iyilestirme/{r.pk}/nobet/").content.decode()
        self.assertIn("Nöbet Günü Takas Önerileri", html)
        self.assertIn("−3 pencere", html)
        self.assertIn("170 → 167", html)

    def test_sayfa_pencereyi_azaltmayan_alternatifi_gosterir(self):
        from unittest import mock
        c = Calisma.objects.create(ad="nt2", egitim_yili="x")
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, durum="bitti", rol="asil", secili_deneme="p1")
        sonuc = {"takaslar": [], "alternatifler": [{"a": "A B", "b": "C D", "a_gun": "Salı", "b_gun": "Cuma", "kazanc": 0,
                                                    "a_once": 2, "a_sonra": 2, "b_once": 1, "b_sonra": 1}],
                 "once": 10, "sonra": 10, "nobetci": 2}
        with mock.patch("timetablekopru.services.nobet_takas.hesapla", return_value=sonuc), \
                mock.patch("timetablekopru.views._nobet_baglami", return_value={}):
            html = self.client.get(f"/{c.pk}/iyilestirme/{r.pk}/nobet/").content.decode()
        self.assertIn("Pencereyi azaltmayan alternatif takaslar", html)
        self.assertIn("±0 pencere", html)

    def test_yayindaki_calismada_takas_onerisi_kapali(self):
        from unittest import mock

        from .models import UygulananCalisma
        c = Calisma.objects.create(ad="nt3", egitim_yili="x")
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, durum="bitti", rol="asil", secili_deneme="p1")
        UygulananCalisma.objects.create(calisma=c, calistirma=r, cozum_kimlik="k", aktif=True)
        with mock.patch("timetablekopru.services.nobet_takas.hesapla") as hesap, \
                mock.patch("timetablekopru.views._nobet_baglami", return_value={}):
            html = self.client.get(f"/{c.pk}/iyilestirme/{r.pk}/nobet/").content.decode()
        hesap.assert_not_called()
        self.assertNotIn("Nöbet Günü Takas Önerileri", html)
        self.assertIn("takas önerileri kapalıdır", html)

    def test_takasta_nobet_yeri_gunle_birlikte_degisir(self):
        from timetableprogram.timetable.nobet import NobetGorevi as NG
        from .services.nobet_takas import _degisen_liste
        liste = [NG("Salı", "A", "GİRİŞ KUZEY"), NG("Cuma", "B", "2.KAT KUZEY"), NG("Cuma", "C", "GİRİŞ KUZEY")]
        yeni = _degisen_liste(liste, [{"a": "A", "b": "B", "a_gun": "Salı", "b_gun": "Cuma"}])
        self.assertEqual([(n.gun, n.ogretmen, n.yer) for n in yeni],
                         [("Cuma", "A", "2.KAT KUZEY"), ("Salı", "B", "GİRİŞ KUZEY"), ("Cuma", "C", "GİRİŞ KUZEY")])
        self.assertEqual(len({(n.gun, n.yer) for n in yeni}), len(yeni))     # aynı gün aynı yere iki nöbetçi yok


class OgretmenProgramResmiTest(TestCase):
    def test_telefon_duzeltme_ve_wa_baglantisi(self):
        from .services.ogretmen_resim import telefon_duzelt, wa_baglantisi
        self.assertEqual(telefon_duzelt("0 532 123 45 67"), "905321234567")
        self.assertEqual(telefon_duzelt("532-123-45-67"), "905321234567")
        self.assertEqual(telefon_duzelt("+90 532 123 45 67"), "905321234567")
        self.assertEqual(telefon_duzelt("12345"), "")
        self.assertTrue(wa_baglantisi("0532 123 45 67", "Merhaba").startswith("https://wa.me/905321234567?text=Merhaba"))
        self.assertEqual(wa_baglantisi("yok"), "")

    def _program(self):
        from timetableprogram.timetable.nobet import NobetGorevi as NG
        from timetableprogram.timetable.sonuclar import Hucre, Program
        ders = Hucre(durum="ders", ders="MATEMATİK", siniflar=["9/A"], odalar=["D1"], nobet=False)
        ders2 = Hucre(durum="ders", ders="FİZİK", siniflar=["9/B"])
        nobet = Hucre(durum="bos", nobet=True)
        return Program(tur="ogretmen", ad="ALİ <VELİ>", gunler=["Pazartesi", "Salı"],
                       satirlar=[("1", [ders, nobet]), ("2", [ders2, Hucre()])], haftalik_saat=2,
                       gun_sayisi=1, bosluk=0, gunluk=[1, 0], slot_sayisi=4, nobet=[NG("Salı", "x", "GİRİŞ")],
                       dersler=[])

    def test_yayinda_olmayan_calismada_gonderim_yok_ve_telefon_kaydedilir(self):
        c = Calisma.objects.create(ad="op", egitim_yili="2026-2027")
        o = CalismaOgretmen.objects.create(calisma=c, ad="ALİ <VELİ>")
        url = f"/{c.pk}/cozumler/whatsapp/"
        self.assertIn("güncel yayında olan bir programı yok", self.client.get(url).content.decode())
        self.assertEqual(self.client.get(f"/{c.pk}/cozumler/whatsapp/{o.pk}.png").status_code, 404)
        self.client.post(url, {"islem": "telefon", f"tel_{o.pk}": "0532 123 45 67"})
        o.refresh_from_db()
        self.assertEqual(o.telefon, "905321234567")

    def test_yayindaki_cozumden_liste_ve_whatsapp_baglantisi(self):
        from unittest import mock
        c = Calisma.objects.create(ad="op2", egitim_yili="2026-2027")
        CalismaOgretmen.objects.create(calisma=c, ad="ALİ <VELİ>", telefon="905321234567")
        p = self._program()
        with mock.patch("timetablekopru.views._yayin_cozumu", return_value=(object(), "")), \
                mock.patch("timetableprogram.timetable.sonuclar.tum_ogretmenler", return_value=[p]), \
                mock.patch("timetableprogram.timetable.sonuclar.tum_programlar", return_value=[]):      # sınıf programları
            html = self.client.get(f"/{c.pk}/cozumler/whatsapp/").content.decode()
        self.assertIn("ALİ &lt;VELİ&gt;", html)
        self.assertIn("https://wa.me/905321234567", html)


class NobetKapsamaIstisnasiTest(TestCase):
    def _durum(self):
        class D:
            ns = 3
            esik = [4, 4, 2]
            esik_gs = {}
            gun_nobetci = {}
        return D

    def test_esigin_bir_alti_istisna_olur_fazlasi_reddedilir(self):
        from .services import nobet_takas as NT
        d = self._durum()
        d.gun_nobetci = {"Cuma": ["A"] * 3}
        d.ogr = {"A": {}}
        d.na = {"A": set()}
        once = {("Cuma", 0): 5, ("Cuma", 1): 5, ("Cuma", 2): 3}
        # sayım: A 3 kez listede, hepsi boş => 3 boş nöbetçi/saat
        ok, ist = NT._kapsama_istisnasi(d, once)
        self.assertTrue(ok)
        self.assertEqual(ist.get(("Cuma", 1)), 3)       # 4 → 3: eşiğin 1 altı
        self.assertNotIn(("Cuma", 3), ist)               # 3. saat: eşik 2, 3 boş: ihlal yok
        d.gun_nobetci = {"Cuma": ["A"] * 2}
        ok, _ = NT._kapsama_istisnasi(d, {("Cuma", 0): 5, ("Cuma", 1): 5, ("Cuma", 2): 3})
        self.assertFalse(ok)                             # 4 → 2: eşiğin 2 altı

    def test_olcut_gun_saat_istisnasini_okur(self):
        from timetableprogram.timetable.olcut import nobet_parametreleri
        nobet, mn, mx, en_az, esik = nobet_parametreleri(
            {"nobet": {"en_az_bos": 4, "en_az_bos_saat": {"7": 2}, "en_az_bos_gun_saat": {"Cuma": {"6": 3}}}})
        self.assertEqual(esik, {7: 2, ("Cuma", 6): 3})

    def test_kural_kaydi_eski_kayit_farksiz(self):
        from .services import kural_kaydi as KK
        c = Calisma.objects.create(ad="kk", egitim_yili="x")
        NobetAyari.objects.create(calisma=c)
        kayit = KK.al(c)
        kayit["nobet_ayari"].pop("en_az_bos_gun_saat")
        self.assertEqual(KK.fark(c, kayit), [])


class NobetTakasListeTest(TestCase):
    def test_degisen_liste_gunleri_ve_yerleri_birlikte_degistirir(self):
        from timetableprogram.timetable.nobet import NobetGorevi as NG
        from .services.nobet_takas import TakasHatasi, _degisen_liste
        nobet = [NG("Salı", "A", "Bahçe"), NG("Cuma", "B", "Kat 1"), NG("Pazartesi", "C", "Giriş")]
        t = [{"a": "A", "b": "B", "a_gun": "Salı", "b_gun": "Cuma"}]
        yeni = {n.ogretmen: (n.gun, n.yer) for n in _degisen_liste(nobet, t)}
        # nöbet yeri güne bağlıdır: günle birlikte yer de el değiştirir (aynı güne aynı yer iki kez düşmesin)
        self.assertEqual(yeni, {"A": ("Cuma", "Kat 1"), "B": ("Salı", "Bahçe"), "C": ("Pazartesi", "Giriş")})
        with self.assertRaises(TakasHatasi):                       # öneriden sonra nöbet günü değişmişse reddedilir
            _degisen_liste([NG("Perşembe", "A", ""), NG("Cuma", "B", "")], t)


class HedefOgretmenlerTest(TestCase):
    """asamali.hedef_ogretmenler / hedef_siniflar: ölçüt yalnız _Durum'dan (sahte _Durum ile)."""

    @staticmethod
    def _durum():
        from types import SimpleNamespace as N
        pencere = {"A": 5, "B": 3, "C": 1, "D": 0}
        akt = {1: N(ogretmenler=["A"], ogrenciler=["9/A"]), 2: N(ogretmenler=["A"], ogrenciler=["9/B"]),
               3: N(ogretmenler=["B"], ogrenciler=["9/B"]), 4: N(ogretmenler=["C"], ogrenciler=["9/C"])}
        return N(ogr={"A": {(0, 0): 1}, "B": {(0, 0): 3}, "C": {(0, 0): 4}, "D": {(0, 0): 4}, "E": {}},
                 pencere_sayisi=lambda t: pencere[t], akt=akt)

    def test_pencere_ve_tavan_olcutu(self):
        from timetableprogram.timetable.asamali import hedef_ogretmenler
        d = self._durum()
        self.assertEqual(hedef_ogretmenler(d), [("A", 5), ("B", 3), ("C", 1)])          # ögretmeni olmayan/0 pencereli yok
        self.assertEqual(hedef_ogretmenler(d, en_fazla=2), [("A", 5), ("B", 3)])
        self.assertEqual(hedef_ogretmenler(d, olcut="tavan", tavan=2), [("A", 3), ("B", 1)])
        with self.assertRaises(ValueError):
            hedef_ogretmenler(d, olcut="x")

    def test_sinif_agirliklari(self):
        from timetableprogram.timetable.asamali import hedef_ogretmenler, hedef_siniflar
        d = self._durum()
        w = hedef_siniflar(d, hedef_ogretmenler(d, olcut="tavan", tavan=2))   # A:3 (9/A,9/B yarım yarım), B:1 (9/B)
        self.assertEqual(w, {"9/A": 4.5, "9/B": 5.5})


class IsGunlukBicimTest(TestCase):
    def test_satir_turleri_ve_kacis(self):
        from .templatetags.timetablekopru_ek import is_gunluk
        h = str(is_gunluk(
            "[1/2] Öğretmen başına pencere tavanı — başlangıç 72\n"
            "    tur 1: 4/8 çözüldü, puan → 1 ihlal + 70.2 (10/B)\n"
            "    tur 2: 3/8 çözüldü, iyileşme yok (puan 47.3)\n"
            "  → Öğretmen başına pencere tavanı: 72 → 44 (iyilesti)\n"
            "Özet: x\nDurum: basarili  |  636/636\nCommandError: <b>kötü</b>"))
        for s in ("g-adim", "g-iyi", "g-yok", "g-sonuc-ok", "g-ozet", "g-hata", 'class="g-tur">tur 1', 'class="g-oran">4/8'):
            self.assertIn(s, h)
        self.assertNotIn("<b>", h)          # HTML kaçışlanır
        self.assertIn("&lt;b&gt;", h)


class YururlukTarihiTest(TestCase):
    """Yayındaki programın yürürlük tarihi (Tebliğ yazılarındaki uygulama tarihi) veritabanına yazılır."""

    def test_kayit_ve_gecersiz_tarih(self):
        from unittest import mock

        from .models import UygulananCalisma

        c = Calisma.objects.create(ad="y")
        u = UygulananCalisma.objects.create(calisma=c, cozum_kimlik="k/timetables/p", aktif=True)
        url = "/cozum/k/timetables/p/yururluk/"
        r = self.client.post(url, {"tarih": "2026-12-14"})
        self.assertEqual(r.status_code, 200)
        u.refresh_from_db()
        self.assertEqual(u.yururluk_tarihi.isoformat(), "2026-12-14")
        self.assertEqual(self.client.post(url, {"tarih": "14.12.2026"}).status_code, 400)
        self.assertEqual(self.client.post("/cozum/baska/yururluk/", {"tarih": "2026-12-14"}).status_code, 400)  # yayında değil
        from timetableprogram import views
        self.assertEqual(views._kayitli_tarih("k/timetables/p"), "14.12.2026")
        self.assertEqual(views._kayitli_tarih("baska"), "")


class OkulSecimiTest(_TestCase):
    def setUp(self):
        from .models import Okul
        self.a, self.b = Okul.objects.create(ad="A Lisesi"), Okul.objects.create(ad="B Lisesi")
        self.ca = Calisma.objects.create(ad="ca", egitim_yili="2026-2027", okul=self.a)
        self.cb = Calisma.objects.create(ad="cb", egitim_yili="2026-2027", okul=self.b)
        self.client.force_login(get_user_model().objects.create_user("u", password="x"))

    def test_okul_secilmeden_secim_sayfasina_gider(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/okul/"))

    def test_secim_listeyi_ve_calismayi_okula_baglar(self):
        self.client.post("/okul/", {"okul": self.a.pk, "next": "/"})
        sayfa = self.client.get("/").content.decode()
        self.assertIn("ca", sayfa)
        self.assertNotIn(">cb<", sayfa)
        self.assertEqual(self.client.get(f"/{self.ca.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/{self.cb.pk}/").status_code, 302)

    def test_tek_okul_otomatik_secilir(self):
        self.cb.delete()
        self.b.delete()
        self.assertEqual(self.client.get("/").status_code, 200)


class OkulOlusturmaDonemTest(_TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("u2", password="x"))

    def test_okul_yoksa_okul_yonetimden_otomatik_olusur(self):
        from unittest import mock
        from .models import Okul

        def aktar():
            Okul.objects.create(ad="Oto Lisesi", egitim_yili="2026-2027", donem="1. Dönem")
            return []
        with mock.patch("timetablekopru.services.okul_kaydi.okul_aktar", side_effect=aktar):
            self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.session["okul_id"], Okul.objects.get(ad="Oto Lisesi").pk)

    def test_okul_yonetim_yoksa_elle_olusturulur(self):
        from unittest import mock
        from .models import Okul
        from timetableprogram.okul_yonetim import AktarimHatasi
        with mock.patch("timetablekopru.services.okul_kaydi.okul_aktar", side_effect=AktarimHatasi("yok")):
            r = self.client.get("/")
            self.assertEqual(r.status_code, 302)
            self.assertIn("Okul Oluştur", self.client.get(r["Location"]).content.decode())
            self.client.post("/okul/", {"islem": "olustur", "ad": "Elle Lisesi", "egitim_yili": "2026-2027", "donem": "2. Dönem"})
            self.assertEqual(Okul.objects.get().donem, "2. Dönem")
            self.assertEqual(self.client.get("/").status_code, 200)

    def test_yeni_calisma_okulun_yil_ve_donemini_alir_aktif_one_gelir(self):
        from .models import Okul
        o = Okul.objects.create(ad="Dönem Lisesi", egitim_yili="2026-2027", donem="2. Dönem")
        eski = Calisma.objects.create(ad="eski", egitim_yili="2026-2027", donem="1. Dönem", okul=o)
        self.client.post("/okul/", {"okul": o.pk})
        self.client.post("/", {"ad": "yeni", "kaynak": "bos"})
        yeni = Calisma.objects.get(ad="yeni")
        self.assertEqual((yeni.okul, yeni.egitim_yili, yeni.donem), (o, "2026-2027", "2. Dönem"))
        self.assertTrue(o.aktif_donemde_mi(yeni))
        self.assertFalse(o.aktif_donemde_mi(eski))
        sayfa = self.client.get("/?hepsi=1").content.decode()
        self.assertLess(sayfa.index(">yeni<"), sayfa.index(">eski<"))


class CalismaHiyerarsisiTest(TestCase):
    def test_liste_kopya_ve_catallari_kaynagin_altinda_girintili_gosterir(self):
        from .models import Okul
        o = Okul.objects.create(ad="Hiyerarşi Lisesi")
        kok = Calisma.objects.create(ad="kok", egitim_yili="2026-2027", okul=o)
        cocuk = Calisma.objects.create(ad="cocuk", egitim_yili="2026-2027", okul=o, kaynak_calisma=kok)
        torun = Calisma.objects.create(ad="torun", egitim_yili="2026-2027", okul=o, kaynak_calisma=cocuk)
        diger = Calisma.objects.create(ad="diger", egitim_yili="2026-2027", okul=o)
        Calisma.objects.filter(pk=diger.pk).update(degisiklik=kok.degisiklik.replace(year=2030))   # en yeni: önce gelir
        self.client.post("/okul/", {"okul": o.pk})
        r = self.client.get("/?hepsi=1")
        self.assertEqual([(c.ad, c.derinlik) for c in r.context["calismalar"]],
                         [("diger", 0), ("kok", 0), ("cocuk", 1), ("torun", 2)])
        l = r.context["calismalar"]
        self.assertEqual((l[1].agac_boyut, l[0].agac_boyut), (3, 1))
        self.assertEqual([c.agac_son for c in l], [True, False, False, True])
        sayfa = r.content.decode()
        self.assertEqual(sayfa.count('class="agac'), 2)
        self.assertIn("Ağaç · 3 çalışma", sayfa)
        # aramada kaynağı elenen çalışma kök sayılır
        self.assertEqual([(c.ad, c.derinlik) for c in self.client.get("/?hepsi=1&q=cocuk").context["calismalar"]], [("cocuk", 0)])


class YalnizUygulananlarTest(TestCase):
    def test_varsayilan_yalniz_uygulananlar_ve_agacta_yalniz_guncel_yayin(self):
        from .models import Okul, UygulananCalisma
        o = Okul.objects.create(ad="Uygulama Lisesi")
        kok = Calisma.objects.create(ad="kok", egitim_yili="2026-2027", okul=o)
        ara = Calisma.objects.create(ad="ara", egitim_yili="2026-2027", okul=o, kaynak_calisma=kok)
        uc = Calisma.objects.create(ad="uc", egitim_yili="2026-2027", okul=o, kaynak_calisma=ara)
        Calisma.objects.create(ad="taslak", egitim_yili="2026-2027", okul=o)
        # ikinci ağaç: güncel (aktif) yayını yok; uygulananların hepsi hiyerarşiyle kalır
        b1 = Calisma.objects.create(ad="b1", egitim_yili="2026-2027", okul=o)
        b2 = Calisma.objects.create(ad="b2", egitim_yili="2026-2027", okul=o, kaynak_calisma=b1)
        UygulananCalisma.objects.create(calisma=kok, cozum_kimlik="x", aktif=False)
        UygulananCalisma.objects.create(calisma=uc, cozum_kimlik="y", aktif=True)
        UygulananCalisma.objects.create(calisma=b1, cozum_kimlik="z", aktif=False)
        UygulananCalisma.objects.create(calisma=b2, cozum_kimlik="w", aktif=False)
        self.client.post("/okul/", {"okul": o.pk})
        r = self.client.get("/")
        self.assertEqual(sorted((c.ad, c.derinlik) for c in r.context["calismalar"]), [("b1", 0), ("b2", 1)])
        self.assertEqual([(c.ad, c.onceki_surum) for c in r.context["yayindakiler"]], [("uc", 2)])   # güncel çatal ayrı listede
        sayfa = r.content.decode()
        self.assertIn("Yayındaki Program", sayfa)
        self.assertIn(f"/{uc.kisa_ad}/raporlar/", sayfa)
        self.assertIn("Önceki Sürümleri Göster (3)", sayfa)    # kok, ara, taslak gizli
        self.assertEqual(len(self.client.get("/?hepsi=1").context["calismalar"]), 6)

    def test_raporlar_sayfasi_uygulanmamis_ve_uygulanmis(self):
        from unittest import mock
        from .models import Okul, UygulananCalisma
        from timetableprogram.timetable.sonuclar import Cozum
        o = Okul.objects.create(ad="Rapor Lisesi")
        c = Calisma.objects.create(ad="rapor", egitim_yili="2026-2027", okul=o)
        self.client.post("/okul/", {"okul": o.pk})
        self.assertIn("henüz uygulanmadı", self.client.get(f"/{c.pk}/raporlar/").content.decode())
        UygulananCalisma.objects.create(calisma=c, cozum_kimlik="cozum_x/timetables/program_x")
        sahte = mock.Mock(kimlik="cozum_x/timetables/program_x")
        with mock.patch("timetableprogram.timetable.sonuclar.cozum_getir", return_value=sahte):
            sayfa = self.client.get(f"/{c.pk}/raporlar/").content.decode()
        self.assertNotIn("fk-yan", sayfa)                       # çalışma menüsü (Ayarlar, Üretim, Çözümler) yok
        self.assertNotIn("Üretim ve İyileştirme", sayfa)
        self.assertIn("← Ana Menü", sayfa)                      # yalnız ana menüye dönüş
        self.assertNotIn("Resmî belgeler", sayfa)               # kart kaldırıldı; yalnız denetim raporu kaldı
        self.assertNotIn("/tebligat/", sayfa)
        self.assertNotIn("/nobet-cizelgesi/", sayfa)
        self.assertNotIn("/excel/", sayfa)
        self.assertIn("/fet-ac/cozum_x/timetables/program_x/", sayfa)     # FET'te aç, FET Çözümleri sayfası yerine buradan                      # Excel yerine e-Okul'a Aktar sayfası
        for parca in ("/cozum/cozum_x/timetables/program_x/liste/ogretmen/", "/denetim/",
                      "/yayina-al/", f"/{c.kisa_ad}/cozumler/whatsapp/", "/eokul/cozum/cozum_x/timetables/program_x/"):
            self.assertIn(parca, sayfa)


class RaporGeriMenusuTest(TestCase):
    def test_rapor_parametresiyle_sol_menu_yalniz_geri(self):
        from timetableprogram.baglam import rapor_donusu
        from django.test import RequestFactory
        from .models import Okul
        c = Calisma.objects.create(ad="r", egitim_yili="2026-2027", okul=Okul.objects.create(ad="O"))
        rf = RequestFactory()
        self.assertEqual(rapor_donusu(rf.get("/x/"))  , {})
        self.assertEqual(rapor_donusu(rf.get("/x/?rapor=99999")), {})        # olmayan çalışma
        self.assertEqual(rapor_donusu(rf.get("/x/?rapor=abc")), {})
        b = rapor_donusu(rf.get(f"/x/?rapor={c.pk}"))
        self.assertEqual((b["rapor_donus"], b["rapor_ek"], b["rapor_ilk"]),
                         (f"/{c.kisa_ad}/raporlar/", f"&rapor={c.pk}", f"?rapor={c.pk}"))


class SunucuyaYayinlaSayfasiTest(TestCase):
    def test_sade_sayfa_geri_raporlara_doner_indir_yok(self):
        import datetime
        from unittest import mock
        from .models import Okul, UygulananCalisma
        o = Okul.objects.create(ad="Y")
        c = Calisma.objects.create(ad="yayin", egitim_yili="2026-2027", okul=o)
        UygulananCalisma.objects.create(calisma=c, cozum_kimlik="cozum_y/timetables/p")
        UygulananCalisma.objects.filter(calisma=c).update(ozet={"etkinlik": 636, "saat": 1160, "ogretmen": 59, "sube": 29, "atama": 487})
        from timetableprogram.models import Yayin
        Yayin.objects.create(cozum="cozum_y/timetables/p", uygulama_tarihi=datetime.date(2026, 12, 14), islem=Yayin.GONDERIM, basarili=True, sunucu_id=7)
        Yayin.objects.create(cozum="cozum_eski/timetables/q", uygulama_tarihi=datetime.date(2026, 11, 30), islem=Yayin.GONDERIM, basarili=True)
        sahte = mock.Mock(kabul_edildi=True, kimlik="cozum_y/timetables/p", calisma="yayin")
        self.client.post("/okul/", {"okul": o.pk})
        ozet = mock.Mock(yerlesen=630, toplam=636, siniflar=["9/A"] * 20, derslikler=["D1"] * 5)
        ozet.veri.ogretmenler = ["a"] * 51
        ozet.cozum.tarih = datetime.datetime(2026, 12, 13, 8, 7)
        sahte.nobet_dosyasi.return_value.name = "NobetciListesi.xlsx"
        with mock.patch("timetableprogram.views.yukle", return_value=ozet), \
                mock.patch("timetableprogram.views.cozum_getir", return_value=sahte), \
                mock.patch("timetableprogram.yayin.nobet_listesi", return_value=[1, 2]), \
                mock.patch("timetableprogram.yayin.sunucu_ayarli_mi", return_value=True), \
                mock.patch("timetableprogram.yayin.varsayilan_uygulama_tarihi", return_value=datetime.date(2026, 12, 14)):
            sayfa = self.client.get("/cozum/cozum_y/timetables/p/yayina-al/").content.decode()
        self.assertIn("← GERİ", sayfa)
        self.assertIn(f'href="/{c.kisa_ad}/raporlar/"', sayfa)           # GERİ raporlara döner
        self.assertIn("Sunucuya Yayınla", sayfa)
        self.assertNotIn("Paketi indir", sayfa)
        self.assertNotIn("fk-yan", sayfa)
        self.assertIn("2026-12-14", sayfa)
        self.assertIn("630 / 636", sayfa)                              # özet görünüm
        self.assertIn("yerleşmeyen etkinlik var", sayfa)
        self.assertIn("NobetciListesi.xlsx", sayfa)
        self.assertIn("13.12.2026 08:07", sayfa)
        self.assertIn("Yayın Geçmişi", sayfa)
        self.assertIn("636 <small>etkinlik</small>", sayfa)           # yayınlanan programın özeti
        self.assertNotIn("Bu program", sayfa)
        self.assertIn("sunucu kaydı #7", sayfa)                       # bu programın kaydı
        self.assertNotIn("30.11.2026", sayfa)                         # başka programın yayını listelenmez
        self.assertEqual(sayfa.count("<small>etkinlik</small>"), 1)   # özet bir kez


class WhatsappSayfasiTest(TestCase):
    def test_kok_sablon_yalniz_geri_menusu(self):
        from .models import Okul
        o = Okul.objects.create(ad="W")
        c = Calisma.objects.create(ad="wa", egitim_yili="2026-2027", okul=o)
        self.client.post("/okul/", {"okul": o.pk})
        sayfa = self.client.get(f"/{c.pk}/cozumler/whatsapp/").content.decode()       # uygulanmamış: açıklama gösterilir
        self.assertIn("← GERİ", sayfa)
        self.assertIn(f'href="/{c.kisa_ad}/raporlar/"', sayfa)
        self.assertNotIn("fk-yan", sayfa)
        self.assertNotIn("Üretim ve İyileştirme", sayfa)
        self.assertIn("güncel yayında olan bir programı yok", sayfa)


class YeniCalismaKarsilamaTest(TestCase):
    def _kur(self):
        from .models import Okul
        o = Okul.objects.create(ad="K")
        self.client.post("/okul/", {"okul": o.pk})
        return o

    def test_calisma_varsa_yeni_calisma_penceresi_kendiliginden_acilmaz(self):
        o = self._kur()
        Calisma.objects.create(ad="hazirlik", egitim_yili="2026-2027", okul=o)   # uygulanmamış: liste boş görünür
        sayfa = self.client.get("/").content.decode()
        self.assertNotIn("d.showModal();", sayfa.replace("d.showModal();});", ""))   # düğme dinleyicisi dışında açılış yok
        self.assertIn("Çalışmalar</h1>", sayfa)
        self.assertIn("soldaki menüyü kullanın", sayfa)
        self.assertIn('<option value="%d"' % Calisma.objects.get().pk, sayfa)       # kopya kaynağı: gizli çalışma da seçilebilir

    def test_hic_calisma_yoksa_pencere_acilir(self):
        self._kur()
        sayfa = self.client.get("/").content.decode()
        self.assertIn("Bir çalışma ile başlayın", sayfa)
        self.assertIn("d.showModal();", sayfa.replace("d.showModal();});", ""))

    def test_kopyala_baglantisi_pencereyi_acar(self):
        o = self._kur()
        c = Calisma.objects.create(ad="kaynak", egitim_yili="2026-2027", okul=o)
        self.assertIn("d.showModal();", self.client.get(f"/?kopya={c.pk}").content.decode().replace("d.showModal();});", ""))


class EokulAktarSablonuTest(TestCase):
    def test_sade_cati_menu_yok_geri_raporlara(self):
        from .models import Okul, UygulananCalisma
        from django.template.loader import render_to_string
        o = Okul.objects.create(ad="E")
        c = Calisma.objects.create(ad="ek", egitim_yili="2026-2027", okul=o)
        UygulananCalisma.objects.create(calisma=c, cozum_kimlik="cozum_e/timetables/p")
        yazi = render_to_string("timetableprogram/base_sade.html", {"y": None})
        self.assertNotIn("gm-menu", yazi)                          # sol menü yok
        self.assertIn("← GERİ", yazi)
        e = render_to_string("eokul/eokul_aktar.html", {"geri_url": f"/{c.pk}/raporlar/", "y": None, "ep": None})
        self.assertIn(f'href="/{c.pk}/raporlar/"', e)
        self.assertNotIn("gm-menu", e)


class CozumlerSayfasiKaldirildiTest(TestCase):
    def test_fet_cozumleri_sayfasi_ve_rotalari_yok(self):
        from .models import Okul
        o = Okul.objects.create(ad="C")
        self.client.post("/okul/", {"okul": o.pk})
        for yol in ("/cozumler/", "/kabul/x/", "/paket-uret/x/"):
            self.assertEqual(self.client.get(yol).status_code, 404, yol)
        self.assertNotIn("FET Çözümleri", self.client.get("/").content.decode())


class IyilestirmeIsleriKartiTest(TestCase):
    def _kur(self, t, isler):
        import json
        from pathlib import Path
        from .models import UretimCalistirmasi
        c = Calisma.objects.create(ad="iy", egitim_yili="2026-2027")
        r = UretimCalistirmasi.objects.create(calisma=c, no=1, rol="asil", durum="bitti", cikti_klasoru=t)
        for ad, alindi in isler:
            d = Path(t) / "otomatik" / ad
            (d / "cozum" / "timetables" / "x").mkdir(parents=True)
            (d / "cozum" / "timetables" / "x" / "x_activities.xml").write_text("<a/>")
            (d / "is.json").write_text(json.dumps({"alindi": alindi, "amac_ad": "Aşamalı", "yontem": "lns"}))
        return r

    def test_alinmis_isler_gecmis_bekleyen_aktif(self):
        import tempfile
        from .services import iyilestirme as I
        from .templatetags.timetablekopru_ek import aktif_say, gecmis_say
        with tempfile.TemporaryDirectory() as t:
            r = self._kur(t, [("iyi_a", True), ("iyi_b", True), ("iyi_c", False)])
            isler = I.otomatik_isler(r)
        self.assertEqual({i["ad"]: i["aktif"] for i in isler}, {"iyi_a": False, "iyi_b": False, "iyi_c": True})
        self.assertEqual((aktif_say(isler), gecmis_say(isler)), (1, 2))

    def test_kart_sablonu_gecmisi_katlar(self):
        from django.template import Context, Template
        isler = [{"ad": "a", "aktif": False}, {"ad": "b", "aktif": False}]
        yazi = Template("{% load timetablekopru_ek %}{{ o|aktif_say }}/{{ o|gecmis_say }}").render(Context({"o": isler}))
        self.assertEqual(yazi, "0/2")


class KisaAdresTest(TestCase):
    def test_kisa_ad_uretilir_ve_adres_iki_bicimde_calisir(self):
        from django.urls import reverse
        a = Calisma.objects.create(ad="Aralık 2026 · CP-SAT çatalı (run_2)", egitim_yili="2026-2027")
        b = Calisma.objects.create(ad="Aralık 2026 · CP-SAT çatalı (run_2)", egitim_yili="2026-2027")
        self.assertEqual(a.kisa_ad, "aralik-2026-cp-sat-catali-run-2")
        self.assertEqual(b.kisa_ad, "aralik-2026-cp-sat-catali-run-2-2")           # benzersiz
        self.assertEqual(reverse("timetablekopru:cozumler", args=[a.pk]), f"/{a.kisa_ad}/cozumler/")
        self.assertEqual(self.client.get(f"/{a.kisa_ad}/cozumler/").status_code, 200)
        self.assertEqual(self.client.get(f"/{a.pk}/cozumler/").status_code, 200)    # eski numaralı adres
        self.assertEqual(self.client.get("/yok-boyle-bir-calisma/cozumler/").status_code, 404)

    def test_rakamdan_ibaret_ya_da_ayrilmis_ad_degismez(self):
        self.assertEqual(Calisma.objects.create(ad="2026", egitim_yili="2026-2027").kisa_ad, "calisma-2026")
        self.assertEqual(Calisma.objects.create(ad="Giriş", egitim_yili="2026-2027").kisa_ad, "calisma-giris")


class GirisTest(_TestCase):
    def test_oturumsuz_ana_sayfa_girise_yonlenir(self):
        r = self.client.get("/")
        self.assertRedirects(r, "/giris/?next=/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/giris/").status_code, 200)

    def test_giris_sonrasi_ana_sayfa(self):
        from .models import Okul
        Okul.objects.create(ad="Tek Okul")
        get_user_model().objects.create_user("deneme", password="gizli-parola-1")
        r = self.client.post("/giris/", {"username": "deneme", "password": "gizli-parola-1", "next": "/"})
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.client.post("/cikis/")
        self.assertEqual(self.client.get("/").status_code, 302)

