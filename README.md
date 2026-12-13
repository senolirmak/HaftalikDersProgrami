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

## Gizlilik
Bu depoda öğretmen, öğrenci, okul adı, nöbet listesi, parola veya anahtar bulunmaz. Okula özgü veri veritabanında ve yerel
dosyalardadır (`.gitignore` ile dışarıda tutulur).
