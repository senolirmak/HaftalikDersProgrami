# timetablekopru — FET Haftalık Program 

Bir lisenin haftalık ders programı OkulYonetimSistemi (Django) içinden hazırlanır.
Veri Django'da tutulur, `.fet` dosyasına çevrilir, **fet-cl** ile üretilir, sonuç Django'ya geri alınır.

- Tasarım ve iş kuralları: `docs/tasarim/fet-arayuz.md` (bundan sonra **tasarım belgesi**); timetablekopru üzerinde çalışmadan önce oku. Kod ile belge çelişirse kodu esas al, farkı raporla.
- Dil: Python 3 / Django (`.venv`; sistemde `python` yok, `.venv/bin/python` kullan). Node/npm yok; arayüz Django şablonu + düz CSS/JS. Kod içi adlar Türkçe (`calisma`, `nobet`, `kisit`…); bu düzeni koru, İngilizce ad karıştırma.
- Sunucu: Debian 13, okul yerel ağı. MEB ağı SSL denetimi yapıyor ve dış servisleri engelliyor: dış API, CDN ya da yeni ağ bağımlılığı ekleme.

## Yapı
- `timetablekopru/`: web uygulaması (modeller, görünümler, şablonlar). `services/` iş mantığı: `timetable_disa`/`timetable_ice` (FET dışa/içe aktarma), `kisitlar`, `nobet`, `derslik`, `tekil`, `uretim`, `iyilestirme`, `calisma_kopyala`.
- `timetableprogram/`: Django'dan bağımsız çekirdek. `timetable/` altında FET veri okuma, `iyilestir.py` (`_Durum`, takas/Kempe), `asamali.py`, `lns.py`, `dogrulama.py`, `nobet*.py`, `calistirici.py` (fet-cl); komutlar `management/commands/`.
- `yedekle/`: veritabanı yedekleme app'i (`/yedekleme/`: veritabanı yedeği, tam yedek (DB + çözümler/kurallar/e-Okul kayıtları/`.env`), doğrula, indir, geri yükle, sil, saklama kuralı, USB/ssh dış kopya; `servis.py`, testleri kendi içinde). Gece 02:30 zamanlayıcısı `linux/yedek_zamanlayici_kur.sh` ile kurulur (`yedekle_calistir`). Ayarlar: `YEDEK_DIZINI`, `YEDEK_SAKLA`, `YEDEK_DOSYALARI`, `YEDEK_KOPYA_DIZINI`, `YEDEK_KOPYA_SSH`, `DB_KONTEYNER`.
- `eokul/`: e-Okul aktarımı (Playwright). `config/`: ayarlar (`FET_CL_YOLU`, `FET_CL_PODMAN`, `DB_MOTOR`, `TIMETABLEKOPRU_TTK_AKTIF`, `.env`). `container/`: fet-cl imajı ve PostgreSQL (podman). `linux/`: kurulum betikleri.
- `timetable_ciktilar/`: yalnız kabul edilen çözümler. Denemeler ve ara işler `~/tmp/timetable_calismalar` altında kalır.
- Testler `timetablekopru/tests.py` içindedir; `timetableprogram` ve `eokul` testi yok.

## Komutlar
```bash
.venv/bin/python manage.py test timetablekopru                      # testler
.venv/bin/python manage.py check && .venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py runserver                          # web arayüzü
.venv/bin/python manage.py timetable_iyilestir <is_dizini> <kaynak_activities.xml> --amac asamali [--yontem lns]
.venv/bin/python manage.py timetablekopru_kapali_onar <çalışma_no> --fet <çözüm.fet> --referans <kaynak.fet> [--uygula]
fet-cl --inputfile=<dosya>.fet --outputdir=<çıktı_dizini> --timelimitseconds=600 --htmllevel=0 --language=tr
```
`timetable_iyilestir` bir iş dizini ister: `*_hazir.fet`, `kurallar.json`, `NobetciListesi.xlsx` içermelidir. Üretim işini (`timetablekopru_uret`) arayüz başlatır, elle çalıştırma.

## Değişmez kurallar
1. **Öğretmen başına tek `ConstraintTeacherNotAvailableTimes`.** Sabit boş gün, Cuma namazı ve diğer kapalı saatler dışa aktarmada birleştirilir.
2. **Etkinlik `Comments` alanı boş yazılır**; `okul-kopru:` yorumu kullanılmaz. Okul Yönetim satırları Teacher × Students × Subject'ten kurulur.
3. **İdareci istisnası:** tek kaynak `CalismaOgretmen.IDARECI_GOREVLER` (şu an müdür + müdür yardımcısı). Bu kümedekiler "günlük en az 3 ders" kuralından ve "gün birleştir" önerisinden her zaman hariçtir; kümeyi koda yazma, sabitten oku.
4. **İki ayrı sayım:**
   - FET'in zorunlu boşluk sınırları nöbet günü açılan saatleri boşluk sayar (`musait_olmayanlar`, açılmış hâl).
   - Pencere ölçütü bu saatleri saymaz (`nobet_dagitim.pencere_kapalilari`). İkisini karıştırma.
5. **Nöbet günü açılan kapalı saatlerin izi** "nöbet günü en az" kısıtının açıklamasında tutulur. Hazırlama ve içe aktarma bu izi okuyup saatleri geri koyar. Bu izi silen ya da biçimini değiştiren kod yazma.
6. **İyileştirme zorunlu kural ihlali artıramaz.** `iyilestir._Durum` ve `dogrulama.denetle` aynı kural kümesini bilmeli. Yeni bir zorunlu kural eklendiğinde ikisine birden eklenir.
7. **TTK süzgeci şu an pasif** (`settings.TIMETABLEKOPRU_TTK_AKTIF = False`). TTK verisini silme, kodu `True` ile geri açılabilir tut.
8. **Uzun fet-cl üretimi (> 2 dk) ya da üretim veritabanına yazma işlemi kullanıcı onayı olmadan başlatılmaz.** Deneme için kısa süre ve test verisi kullan.
9. Geçici betikler ve ara çıktılar scratchpad'e yazılır, depoya değil.
10. **Algoritma değişikliği (iyileştirme/LNS) gerçek veriyle denenir.** Testler FET'i taklit eder; yeni ölçüt ya da hamle için önce kopya iş dizininde (çalışan işin dizinine dokunma) sonucu ölç, sonra kabul et.

## Ajanlar ve iş bölümü
Bir iş aşağıdaki alanlardan birine giriyorsa ilgili alt ajana devret. Birden çok alana giriyorsa önce **Plan** ajanıyla planla, sonra sırayla devret.

| Ajan | Ne zaman |
|---|---|
| `fet-eslemeci` | `.fet` dışa/içe aktarma, FET kısıt eşlemesi, sanal derslik, blok/etkinlik grubu, tekil çift (`ConstraintTwoActivitiesGrouped`) |
| `nobet-uzmani` | Nöbet dağıtımı, ortak ders payı, Cuma namazı–nöbet etkileşimi, akış sihirbazı adımları |
| `iyilestirme-uzmani` | Aşamalı iyileştirme, takas/Kempe/LNS, `dogrulama.denetle`, kilitle-yeniden üret, öğretmen serbest bırakma |
| `run-analisti` | fet-cl çıktı klasörü ve log analizi, takılan etkinlikler, run'lar arası metrik karşılaştırma (yalnız okur) |
| `django-gelistirici` | Model, migration, view, form, şablon, arayüz stili, çalışma kopyalama servisi |
| `test-denetci` | Her kod değişikliğinden sonra: testleri ve denetimleri çalıştırır, hatayı yalıtır |
| `belge-bekcisi` | Bir özellik bittiğinde: tasarım belgesini kodla eşitler |

**Standart akış:** uzman ajan değişikliği yapar → `test-denetci` doğrular → `belge-bekcisi` tasarım belgesini günceller.

## İş akışı
- Her iş bitince yerel `main` dalına commit at; **push yok**. Commit iletisi Türkçe ve değişikliğin amacını söyler.
- Çalışan bir iyileştirme/üretim süreci Python kodunu başlangıçta yükler; kod değişince eski süreç eski davranışı sürdürür. Sonucu yorumlarken hangi sürümle çalıştığına bak.
- Çalışma verisi (2026-12-13'ten beri) podman'daki PostgreSQL'dedir (`.env`: `DB_MOTOR=postgres`, kapsayıcı `fetokul-db`, 127.0.0.1:5433); `.env`'de `DB_MOTOR` yoksa `db.sqlite3` kullanılır (eski dosya `~/tmp/canli_gecis_oncesi_20261213/`). fet-cl de podman imajında çalışır (`FET_CL_PODMAN`). Migration ya da toplu yazma öncesi yedek al (PostgreSQL için `container/yedekle.sh`).
