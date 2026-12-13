# Kapsayıcılar: fet-cl ve PostgreSQL (podman)

İkisi de isteğe bağlıdır; `.env` boşken proje eskisi gibi çalışır (PATH'teki `fet-cl`, SQLite).

## fet-cl
```bash
podman build -t localhost/fetokul-fetcl:7.0.8 -f container/Containerfile.fetcl container/   # internet gerekir
```
`.env`: `FET_CL_PODMAN=localhost/fetokul-fetcl:7.0.8`. fet-cl ağsız (`--network=none`) çalışır; girdi dizini salt okunur,
çıktı dizini yazılır, kullanıcı kimliği korunur (`--userns=keep-id`). Durdurma: süreç grubuna giden SIGTERM podman'dan
kapsayıcıya iletilir; zaman aşımında fet-cl kendi `--timelimitseconds` sınırıyla da biter.

## PostgreSQL
Parola dosyası (repo dışında): `~/.config/fetokul/db.env` (`POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD`).
```bash
cp container/fetokul-db.container ~/.config/containers/systemd/
systemctl --user daemon-reload && systemctl --user start fetokul-db      # 127.0.0.1:5433, veri: podman volume fetokul-db-veri
```
`.env`: `DB_MOTOR=postgres`, `DB_PAROLA=<db.env'deki parola>` (isteğe bağlı: `DB_AD`, `DB_KULLANICI`, `DB_SUNUCU`, `DB_PORT`).
Boş kurulum: `manage.py migrate`. SQLite'tan taşıma: `dumpdata --natural-foreign --natural-primary -e contenttypes -e auth.permission -e sessions -e admin.logentry`
sonra PostgreSQL ortamında `migrate` + `loaddata`. Yedek: `container/yedekle.sh` (pg_dump → `~/tmp/db_yedek/`).

## USB ile taşıma (internetsiz sunucu)
Podman sunucuya bir kez kurulur (`apt`; internet yoksa .deb paketleri USB'den). İmajlar ve yedek USB'den taşınır:
```bash
podman save -o fetcl.tar localhost/fetokul-fetcl:7.0.8 ; podman save -o postgres.tar docker.io/library/postgres:18-alpine
podman load -i fetcl.tar ; podman load -i postgres.tar
```
PostgreSQL veri dizinini USB'de çalıştırmayın (dosya sistemi izinleri/hız); yedek (`pg_dump`) USB'ye alınır, `pg_restore`/`psql` ile geri yüklenir.

## Zamanlanmış yedek ve dış kopya

- Her gece 02:30'da `manage.py yedekle_calistir --tam --kopyala` çalışır (systemd kullanıcı zamanlayıcısı `fetokul-yedek.timer`; kapalıyken kaçan çalışma açılışta yapılır).
  Kurulum/kaldırma/durum: `linux/yedek_zamanlayici_kur.sh [kur|kaldir|durum]`. Günlük: `journalctl --user -u fetokul-yedek.service`.
- Saklama: her türden (veritabanı / tam) son `YEDEK_SAKLA` (varsayılan 10) yedek; kopya hedefinde de aynı kural.
- Dış kopya `.env` ile ayarlanır (ikisi de isteğe bağlı):
  - `YEDEK_KOPYA_DIZINI=/media/<kullanıcı>/<USB>/fetokul_yedek` — USB'de önceden oluşturulmuş dizin. USB takılı değilse dizin oluşturulmaz, hata günlüğe ve Yedekleme sayfasına yazılır.
  - `YEDEK_KOPYA_SSH=kullanici@bilgisayar:/yedek/fetokul` — rsync + ssh; parolasız ssh anahtarı gerekir (`ssh-copy-id kullanici@bilgisayar`); hedefte silme yapılmaz.
- Yedek parola içerir (`.env`); USB ve uzak bilgisayar güvenli yerde olmalı.
