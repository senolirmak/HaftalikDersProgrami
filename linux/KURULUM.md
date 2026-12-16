# fetokul — Okul Bilgisayarına Kurulum (Debian 13)

Hedef: okuldaki Debian 13 (trixie) bilgisayarda web arayüzü (`http://127.0.0.1:8000/`), PostgreSQL ve fet-cl (podman içinde),
gece yedeği. Okul ağı SSL denetimi yaptığı ve dış servisleri engellediği için **tüm bileşenler USB paketinden de kurulabilir**.

## A. Kaynak bilgisayarda: paketi hazırla (internet var)

```bash
cd ~/Projeler/fetokul
git status                      # işlenmemiş değişiklik olmasın (pakete yalnız commit'li kod girer)
bash linux/paket_hazirla.sh     # → ~/tmp/kurulum_paketi/
```
Çıkan klasör: `fetokul-proje.tar.gz`, `wheels/` (Python paketleri), `imajlar/` (fet-cl ve PostgreSQL imajları),
`yedek/` (güncel **tam yedek**), `KURULUM.md`, `SHA256SUMS`. Klasörü USB'ye kopyalayın.
> Tam yedek `.env`'i (parolalar, yayın anahtarı) içerir. USB'yi güvenli saklayın.

## B. Okul bilgisayarında: kur

1. Debian 13'ü kurun; kendi kullanıcınızla girin (root değil), kullanıcının `sudo` yetkisi olsun.
   Bilgisayarın bir kez internete erişmesi gerekir **yalnız** `apt` paketleri için (`podman`, `python3-venv` …).
   İnternet hiç yoksa bu paketleri başka makinede `apt-get download` ile alıp `sudo dpkg -i` ile kurun.
2. USB'yi takın, kodu açın ve kurun:
   ```bash
   mkdir -p ~/Projeler && tar -C ~/Projeler -xzf /media/$USER/<USB>/fetokul-proje.tar.gz      # → ~/Projeler/fetokul
   cd ~/Projeler/fetokul
   sha256sum -c /media/$USER/<USB>/SHA256SUMS --ignore-missing   # isteğe bağlı sağlama
   bash linux/KURULUM.sh --yedek /media/$USER/<USB>/yedek/fetokul_tam_*.tar.gz \
                         --imajlar /media/$USER/<USB>/imajlar --wheels /media/$USER/<USB>/wheels
   ```
   `--yedek` verilmezse boş veritabanı kurulur ve bir **yönetici kullanıcı** oluşturmanız istenir.
3. Betik sırayla: sistem paketleri → Python ortamı → podman imajları → PostgreSQL (127.0.0.1:5433, parola otomatik üretilir,
   `~/.config/fetokul/db.env`) → `.env` → veri (yedekten ya da boş) → gece yedeği → web servisi → kısayol.
   Kullanıcı adı kaynak makineden farklıysa yedekteki mutlak yollar (`/home/<eski>/…`) otomatik uyarlanır.
4. Bitince tarayıcıda `http://127.0.0.1:8000/` açılır (uygulama menüsünde "fetokul" kısayolu da var). Yedekten kurulduysa
   kaynak makinedeki kullanıcı adı/parolanızla girilir.

> **Kapsam:** tam yedek veritabanını, kabul edilen çözümleri (`timetable_ciktilar/`), kuralları, e-Okul kayıtlarını ve `.env`'i taşır.
> `~/tmp/timetable_calismalar/` (üretim/iyileştirme ara çıktıları, yüzlerce MB) paketlenmez; yeni makinede yeniden üretilir.
> Yedekteki `.env` otomatik yüklenmez: kurulum betiği bu makineye göre yeni `.env` yazar, Okul Yönetim ayarlarını sorar.

## C. Kurulumdan sonra ayarlar (`~/Projeler/fetokul/.env`)

| Anahtar | Anlamı |
|---|---|
| `OKUL_YONETIM_URL`, `FET_YAYIN_ANAHTARI` | Okul Yönetim sunucusuna yayın (kabul edilen program + nöbet). Okul sunucusunun adresini ve anahtarını yazın. |
| `OKUL_YONETIM_CA` | Sunucu kendi CA'sıyla HTTPS veriyorsa CA sertifikasının yolu (`https://<sunucu>/yerel-ca-sertifikasi/`). |
| `YEDEK_KOPYA_DIZINI` | Gece yedeğinin kopyalanacağı USB dizini (önceden oluşturulmuş): `/media/<kullanıcı>/<USB>/fetokul_yedek`. |
| `YEDEK_KOPYA_SSH` | Başka bilgisayara kopya: `kullanici@bilgisayar:/yedek/fetokul` (parolasız ssh: `ssh-keygen`, `ssh-copy-id`). |
| `YEDEK_SAKLA` | Her türden tutulacak yedek sayısı (varsayılan 10). |

`.env` değişince web servisini yeniden başlatın: `systemctl --user restart fetokul-web`.

## D. Günlük kullanım ve bakım

| İş | Komut / adres |
|---|---|
| Web arayüzü | `http://127.0.0.1:8000/` |
| Yedek al / indir / geri yükle | `http://127.0.0.1:8000/yedekleme/` |
| Servis durumları | `systemctl --user status fetokul-web fetokul-db` ; `systemctl --user list-timers fetokul-yedek.timer` |
| Günlükler | `journalctl --user -u fetokul-web` ; `journalctl --user -u fetokul-yedek.service` |
| Elle başlatma | `bash linux/BASLAT.sh` |
| Kodu güncelleme | yeni `fetokul-proje.tar.gz`'i aynı yere açın (`.env`, `.venv` korunur), sonra `.venv/bin/python manage.py migrate` ve `systemctl --user restart fetokul-web` |
| Felaketten dönüş | boş Debian'a A–B adımları; `--yedek` olarak son tam yedeği verin |

Gece 02:30'daki yedek `~/tmp/db_yedek/` altına yazılır ve ayarlıysa USB/ssh hedefine kopyalanır. Bilgisayar o saatte kapalıysa
açılışta yapılır. Yedek hedefini ayarlamadıysanız yedekler yalnız bu diskte kalır: **disk bozulursa kaybolur**.

## E. Sorun giderme

- **`podman` imaj indiremiyor / SSL hatası:** `--imajlar` ile USB'deki `fetcl.tar` ve `postgres.tar` yüklenir; internet gerekmez.
- **`pip` paket indiremiyor:** `--wheels` ile USB'deki paketler kullanılır.
- **PostgreSQL açılmıyor:** `journalctl --user -u fetokul-db`; port 5433 doluysa `container/fetokul-db.container` ve `.env` `DB_PORT` birlikte değiştirilir.
- **Oturum kapanınca servisler duruyor:** `loginctl enable-linger $USER` (betik zaten yapar).
- **Üretim (fet-cl) başlamıyor:** `podman image exists localhost/fetokul-fetcl:7.0.8`; sürüm: `podman run --rm --network=none localhost/fetokul-fetcl:7.0.8 --version`.
- **E-Okul aktarımı:** Playwright'ın Chromium'u internetten iner (okul ağı engelleyebilir). İndirilemezse yalnız E-Okul aktarımı çalışmaz.
- **Giriş yapılamıyor (boş kurulum):** `.venv/bin/python manage.py createsuperuser`.
- **apt / pip "certificate verify failed" (MEB ağı):** SSL denetim sertifikasını ekleyin: `sudo cp meb-ssl-denetim.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`.
- **ssh oturumunda podman "cgroup.procs: Permission denied":** kullanıcı D-Bus oturumu yok (`$XDG_RUNTIME_DIR/bus` eksik). Bilgisayarı yeniden başlatıp betiği tekrar çalıştırın.

## F. Sunucu kipi: okul ağında yayın (nginx + gunicorn)

`KURULUM.sh` bittikten sonra, arayüzü ağdaki diğer bilgisayarlara açmak için:
```bash
bash linux/SUNUCU_KUR.sh --wheels /media/$USER/<USB>/wheels            # adresler: makinenin IP'leri ve adı
bash linux/SUNUCU_KUR.sh --adres "192.168.1.50 fetokul.okul.local"     # adresleri elle vermek için
```
Betik: nginx kurar (80. kapı, `/static/` dosyalarını `/srv/fetokul/static`'ten kendisi verir, 5 GiB yükleme sınırı) → `fetokul-web`
servisini gunicorn'a çevirir (127.0.0.1:8000, 1 işçi × 8 iş parçacığı, 2000 sn zaman aşımı) → `.env`'e `DEBUG=0`, `ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `STATIC_ROOT` yazar → `collectstatic` → her adresi dener.

| İş | Komut |
|---|---|
| Kod güncellendi | Geliştirme bilgisayarından: `bash linux/GUNCELLE.sh kullanici@sunucu` (yedek, kod, migrate, collectstatic, yeniden başlatma; `--kuru` ile önce ne değişeceğini gör) |
| Kod güncellendi (sunucu GitHub'a erişiyorsa) | Sunucuda: `bash ~/Projeler/fetokul/linux/SUNUCU_GUNCELLE.sh` (`--kuru` önce bakar). İlk çalıştırma dizini git deposuna çevirir; GitHub'daki sürüm sunucudakinden eskiyse durur. Depo: `.env` `GUNCELLEME_DEPO` |
| Yeni adres eklendi | `bash linux/SUNUCU_KUR.sh --adres "..."` (ya da `.env` `ALLOWED_HOSTS` + `CSRF_TRUSTED_ORIGINS`, sonra yeniden başlat) |
| Günlükler | `journalctl --user -u fetokul-web` ; `/var/log/nginx/fetokul_erisim.log`, `fetokul_hata.log` |
| Geliştirme kipine dön | `bash linux/SUNUCU_KUR.sh --geri-al` |

> Bağlantı düz HTTP'dir: yalnız okulun iç ağında kullanın. Servis yeniden başlatılınca arayüzden başlatılmış üretim/iyileştirme
> süreçleri ölmez (`KillMode=process`). Sanal makinede (virt-manager, NAT ağı) yalnız ana bilgisayar erişir; ağdaki diğer
> bilgisayarlar için sanal makinenin ağ kartını köprü (bridge) yapın.
