# Haftalık Ders Programı (HaftalikDersProgrami)

Bir lisenin haftalık ders programını hazırlayan Django uygulaması. Veri Django'da tutulur, [FET](https://lalescu.ro/liviu/fet/)
dosyasına (`.fet`) çevrilir, **fet-cl** ile program üretilir, sonuç Django'ya geri alınır; ardından iyileştirme (aşamalı/LNS/CP-SAT),
nöbet dağıtımı, raporlar (öğretmen/sınıf programı resimleri, nöbet çizelgesi, tebliğ yazıları) ve Okul Yönetim sunucusuna yayın yapılır.

## Özellikler
- Çalışma (taslak) ağacı: çatallama, kısıtlar, ders ataması, derslikler, sanal atölyeler, tekil/blok dersler
- FET dışa/içe aktarma, podman içinde fet-cl ile üretim
- Aşamalı iyileştirme (takas, Kempe zinciri, LNS, CP-SAT) ve doğrulama
- Nöbet dağıtımı ve nöbet günü takası
- Raporlar, WhatsApp gönderim listesi, Okul Yönetim sunucusuna yayın, e-Okul aktarımı (Playwright)
- Veritabanı yedekleme: tam yedek, doğrulama, geri yükleme, gece zamanlayıcısı, USB/ssh dış kopya

## Gereksinimler
Debian 13 (Linux), Python 3.12+, podman (PostgreSQL ve fet-cl kapsayıcıları). Dış servis/CDN bağımlılığı yoktur; kurulum internetsiz de yapılabilir.

## Kurulum
Ayrıntılı yönerge: [linux/KURULUM.md](linux/KURULUM.md). Kısaca:
```bash
git clone <depo-adresi> HaftalikDersProgrami && cd HaftalikDersProgrami
bash linux/KURULUM.sh        # paketler, venv, podman imajları, PostgreSQL, .env, yönetici kullanıcı, servisler
```
Ayarlar `.env` dosyasındadır (`.env.example` örnektir; `.env` depoya girmez). Okula özgü kurallar `kurallar/kurallar.json`
dosyasındadır (`kurallar/kurallar.ornek.json` örnektir; gerçek kurallar depoya girmez).

## Geliştirme
```bash
.venv/bin/python manage.py test timetablekopru yedekle     # testler
.venv/bin/python manage.py check
.venv/bin/python manage.py runserver
```
Tasarım ve iş kuralları: [docs/tasarim/fet-arayuz.md](docs/tasarim/fet-arayuz.md). Kod içi adlar Türkçedir.

## Dizinler
- `timetablekopru/` web uygulaması (modeller, görünümler, şablonlar, servisler) · `timetableprogram/` Django'dan bağımsız çekirdek
  (FET okuma, iyileştirme, nöbet, doğrulama) · `yedekle/` yedekleme · `eokul/` e-Okul aktarımı
- `config/` ayarlar · `container/` podman imajı ve PostgreSQL birimi · `linux/` kurulum ve zamanlayıcı betikleri · `docs/` belgeler

## Lisans
Bu proje **GNU General Public License v3.0** (GPL-3.0) kapsamında lisanslanmıştır; tam metin [LICENSE](LICENSE) dosyasındadır.
Bu yazılımı GPL-3.0 koşullarıyla kullanabilir, değiştirebilir ve dağıtabilirsiniz; hiçbir garanti verilmez.

### FET ve fet-cl
Program üretimi **[FET](https://lalescu.ro/liviu/fet/)** (Liviu Lalescu, Volker Dirr) ile yapılır. FET, **GNU Affero General Public License v3 veya
sonrası (AGPL-3+)** ile lisanslanmış ayrı bir programdır; bu depo FET kodu içermez ve onunla bağlanmaz (link edilmez). Uygulama
`fet-cl`'yi ayrı bir süreç olarak, `.fet` dosyası verip çıktı dizinini okuyarak çalıştırır; `container/Containerfile.fetcl` imajı Debian'ın `fet`
paketinden kurar. FET'in kaynak kodu ve lisansı: <https://lalescu.ro/liviu/fet/>. FET'i içeren podman imajını (`fetcl.tar`) başkalarına
dağıtırsanız AGPL-3+ koşullarına (kaynak koda erişim, lisans metni) uymanız gerekir; Debian paketinin kaynağı `apt source fet` ile alınabilir.

### Diğer bileşenler
Django (BSD-3), OR-Tools (Apache-2.0), Playwright (Apache-2.0), openpyxl (MIT), psycopg (LGPL-3.0), PostgreSQL (PostgreSQL Lisansı) —
hepsi GPL-3.0 ile uyumludur. Bunlar depoya dahil değildir, kurulumda `requirements.txt` ve podman imajlarıyla gelir.

## Gizlilik
Bu depoda öğretmen, öğrenci, okul adı, nöbet listesi, parola veya anahtar bulunmaz. Okula özgü veri veritabanında ve yerel
dosyalardadır (`.gitignore` ile dışarıda tutulur).
