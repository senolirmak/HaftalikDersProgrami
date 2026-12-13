"""Yedekleme: PostgreSQL için kapsayıcı içinden `pg_dump` (gzip'li SQL), SQLite için tutarlı kopya (gzip'li).

İki tür yedek, `settings.YEDEK_DIZINI` altında:
- veritabanı: `fetokul_<tarih>_<saat>.sql.gz` / `.sqlite3.gz`
- tam: `fetokul_tam_<tarih>_<saat>.tar.gz` — veritabanı dökümü + `settings.YEDEK_DOSYALARI` (kabul edilen çözümler, kurallar,
  e-Okul kayıtları, `.env`) + `bilgi.json`.
Her türden son `settings.YEDEK_SAKLA` yedek tutulur; eskileri her yedekten sonra silinir (otomatik zamanlama yok)."""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import tarfile
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection

AD_KALIBI = re.compile(r"^fetokul_(tam_)?\d{8}_\d{6}\.(sql\.gz|sqlite3\.gz|tar\.gz)$")


class YedekHatasi(Exception):
    pass


def motor() -> str:
    return "postgresql" if connection.vendor == "postgresql" else "sqlite"


def dizin() -> Path:
    d = Path(settings.YEDEK_DIZINI)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _dump_postgres() -> bytes:
    db = settings.DATABASES["default"]
    komut = ["podman", "exec", settings.DB_KONTEYNER, "pg_dump", "-U", db["USER"], "-d", db["NAME"], "--no-owner"]
    try:
        p = subprocess.run(komut, capture_output=True, timeout=300)
    except FileNotFoundError:
        raise YedekHatasi("podman bulunamadı; PostgreSQL kapsayıcısından yedek alınamadı.") from None
    except subprocess.TimeoutExpired:
        raise YedekHatasi("pg_dump 300 sn içinde bitmedi.") from None
    if p.returncode != 0:
        raise YedekHatasi("pg_dump başarısız: " + p.stderr.decode("utf-8", "replace").strip()[-300:])
    return p.stdout


def _dump_sqlite() -> bytes:
    kaynak = Path(settings.DATABASES["default"]["NAME"])
    with tempfile.TemporaryDirectory() as t:
        gecici = Path(t) / "yedek.sqlite3"
        src, dst = sqlite3.connect(kaynak), sqlite3.connect(gecici)
        try:
            src.backup(dst)                      # çalışırken de tutarlı kopya
        finally:
            dst.close()
            src.close()
        return gecici.read_bytes()


def _db_verisi() -> tuple[bytes, str]:
    """Çalışan veritabanının dökümü ve uzantısı ('sql' | 'sqlite3')."""
    pg = motor() == "postgresql"
    veri = _dump_postgres() if pg else _dump_sqlite()
    if not veri:
        raise YedekHatasi("Yedek boş çıktı.")
    return veri, "sql" if pg else "sqlite3"


def _zaman() -> str:
    return f"{datetime.now():%Y%m%d_%H%M%S}"


def al() -> Path:
    """Yeni veritabanı yedeği alır; dosya yolunu döndürür."""
    veri, uzanti = _db_verisi()
    yol = dizin() / f"fetokul_{_zaman()}.{uzanti}.gz"
    with gzip.open(yol, "wb") as f:
        f.write(veri)
    temizle()
    return yol


def _dosya_listesi() -> list[tuple[str, Path]]:
    """Tam yedeğe giren, var olan dosya/dizinler: (arşivdeki ad, yol)."""
    return [(ad, Path(y)) for ad, y in settings.YEDEK_DOSYALARI if Path(y).exists()]


def tam_al() -> Path:
    """Tam yedek: veritabanı dökümü + dosyalar (çözümler, kurallar, e-Okul kayıtları, .env) tek tar.gz içinde."""
    veri, uzanti = _db_verisi()
    yol = dizin() / f"fetokul_tam_{_zaman()}.tar.gz"
    gecici = yol.with_suffix(".yazilir")
    sayac: dict[str, int] = {}
    try:
        with tarfile.open(gecici, "w:gz") as t:
            def ekle(ad: str, b: bytes):
                ti = tarfile.TarInfo(ad)
                ti.size, ti.mtime = len(b), datetime.now().timestamp()
                t.addfile(ti, io.BytesIO(b))
            ekle(f"veritabani.{uzanti}", veri)
            for ad, y in _dosya_listesi():
                t.add(y, arcname=f"dosyalar/{ad}")
                sayac[ad] = sum(1 for _ in y.rglob("*") if _.is_file()) if y.is_dir() else 1
            bilgi = {"tarih": datetime.now().isoformat(timespec="seconds"), "motor": motor(), "veritabani": f"veritabani.{uzanti}",
                     "ev": Path.home().as_posix().rstrip("/") + "/", "dosyalar": sayac}
            ekle("bilgi.json", json.dumps(bilgi, ensure_ascii=False, indent=1).encode("utf-8"))
        gecici.replace(yol)
    finally:
        gecici.unlink(missing_ok=True)
    temizle()
    return yol


def _tur(ad: str) -> str:
    return "tam" if ad.startswith("fetokul_tam_") else "db"


def temizle(sakla: int | None = None) -> list[str]:
    """Her türden (veritabanı / tam) en yeni `sakla` yedeği bırakır, eskileri siler; silinenlerin adlarını döndürür."""
    sakla = settings.YEDEK_SAKLA if sakla is None else sakla
    if sakla < 1:
        raise YedekHatasi("Saklanacak yedek sayısı en az 1 olmalı.")
    silinen = []
    for tur in ("db", "tam"):
        grup = [y["ad"] for y in listele() if _tur(y["ad"]) == tur]      # yeniden eskiye
        for ad in grup[sakla:]:
            if sil(ad):
                silinen.append(ad)
    return silinen


def _tar_oku(yol_: Path) -> tuple[dict, dict]:
    """Tam yedeğin bilgi.json'u ve üyeleri {ad: boyut}; eksik/bozuksa YedekHatasi."""
    try:
        with tarfile.open(yol_, "r:gz") as t:
            uyeler = {m.name: m.size for m in t.getmembers() if m.isfile()}
            if "bilgi.json" not in uyeler:
                raise YedekHatasi("Tam yedekte bilgi.json yok.")
            bilgi = json.loads(t.extractfile("bilgi.json").read().decode("utf-8"))
    except (tarfile.TarError, EOFError, OSError) as e:
        raise YedekHatasi(f"Arşiv okunamadı: {e}") from None
    if bilgi.get("veritabani") not in uyeler:
        raise YedekHatasi("Tam yedekte veritabanı dökümü yok.")
    return bilgi, uyeler


def dogrula(ad: str) -> dict:
    """Yedeği geri yüklemeden sınar: arşiv/gzip bütünlüğü, veritabanı dökümünün başlığı, dosya sayıları.
    Döndürür: {tur, db_boyut, dosyalar: {ad: sayı}}."""
    p = yol(ad)
    if not p:
        raise YedekHatasi("Yedek bulunamadı.")
    return _dogrula_yol(p)


def _sql_guvenli(veri: bytes) -> None:
    """PostgreSQL dökümünde COPY veri bloklarının dışında psql meta-komutu (örn. `\\!` kabuk komutu) olmamalı:
    dışarıdan gelen yedek geri yüklenirken psql'e verilir."""
    kopya = False
    for satir in veri.split(b"\n"):
        if kopya:
            kopya = satir.rstrip(b"\r") != b"\\."
        elif satir.startswith(b"COPY ") and satir.rstrip().endswith(b"FROM stdin;"):
            kopya = True
        elif satir.startswith(b"\\") and not satir.startswith((b"\\restrict ", b"\\unrestrict ")):
            raise YedekHatasi("SQL dökümünde psql meta-komutu var (güvenlik nedeniyle reddedildi): " + satir[:40].decode("utf-8", "replace"))


def _sqlite_sagliklimi(veri: bytes) -> None:
    """SQLite yedeği gerçekten açılabilen, bütünlüğü sağlam ve tablo içeren bir veritabanı olmalı (yalnız başlık yetmez)."""
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "d.sqlite3"
        f.write_bytes(veri)
        try:
            con = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
            try:
                if con.execute("pragma integrity_check").fetchone()[0] != "ok":
                    raise YedekHatasi("SQLite yedeğinin bütünlük denetimi başarısız.")
                if con.execute("select count(*) from sqlite_master where type='table'").fetchone()[0] == 0:
                    raise YedekHatasi("SQLite yedeğinde tablo yok.")
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise YedekHatasi(f"SQLite yedeği açılamadı: {e}") from None


def _dogrula_yol(p: Path) -> dict:
    if _tur(p.name) == "tam":
        bilgi, uyeler = _tar_oku(p)
        with tarfile.open(p, "r:gz") as t:
            veri = t.extractfile(bilgi["veritabani"]).read()
        sayilar = {}
        for k in uyeler:
            if k.startswith("dosyalar/"):
                ilk = k.split("/")[1]
                sayilar[ilk] = sayilar.get(ilk, 0) + 1
        tur = "tam"
    else:
        try:
            with gzip.open(p, "rb") as f:
                veri = f.read()
        except (OSError, EOFError) as e:
            raise YedekHatasi(f"Yedek okunamadı: {e}") from None
        sayilar, tur = {}, "db"
        bilgi = {"veritabani": "veritabani.sql" if ".sql." in p.name else "veritabani.sqlite3"}
    if bilgi["veritabani"].endswith(".sql"):
        if b"PostgreSQL database dump" not in veri[:400] or b"PostgreSQL database dump complete" not in veri[-400:]:
            raise YedekHatasi("SQL dökümü eksik görünüyor (başlık ya da bitiş satırı yok).")
        _sql_guvenli(veri)
    elif not veri.startswith(b"SQLite format 3"):
        raise YedekHatasi("SQLite dosyası geçersiz.")
    else:
        _sqlite_sagliklimi(veri)
    return {"tur": tur, "db_boyut": len(veri), "dosyalar": sayilar}


def _tur_tani(p: Path) -> tuple[str, str]:
    """Yüklenen dosyanın türü: ('tam', 'tar.gz') | ('db', 'sql.gz') | ('db', 'sqlite3.gz'); tanınmazsa YedekHatasi."""
    with open(p, "rb") as f:
        if f.read(2) != b"\x1f\x8b":
            raise YedekHatasi("Dosya gzip değil (.sql.gz, .sqlite3.gz ya da tam yedek .tar.gz olmalı).")
    try:
        with tarfile.open(p, "r:gz") as t:
            if "bilgi.json" in t.getnames():
                return "tam", "tar.gz"
            raise YedekHatasi("Arşivde bilgi.json yok: bu bir fetokul tam yedeği değil.")
    except tarfile.ReadError:
        pass                                                  # tar değil: düz gzip'li döküm
    except (OSError, EOFError) as e:
        raise YedekHatasi(f"Arşiv okunamadı: {e}") from None
    try:
        with gzip.open(p, "rb") as f:
            bas = f.read(400)
    except (OSError, EOFError) as e:
        raise YedekHatasi(f"Dosya okunamadı: {e}") from None
    if b"PostgreSQL database dump" in bas:
        return "db", "sql.gz"
    if bas.startswith(b"SQLite format 3"):
        return "db", "sqlite3.gz"
    raise YedekHatasi("Dosya tanınmadı: PostgreSQL dökümü, SQLite dosyası ya da fetokul tam yedeği değil.")


def yukle_dosya(parcalar, sinir: int | None = None) -> tuple[Path, dict]:
    """Dışarıdan gelen yedeği (parça parça) yedek dizinine kaydeder: türü içerikten tanınır, ad kalıba uydurulur,
    bütünlüğü ve güvenliği doğrulanır; geçersizse hiçbir şey bırakılmaz. Döndürür: (yol, doğrulama sonucu).
    Geri yükleme YAPILMAZ; listeden ayrıca onaylanır."""
    sinir = settings.YEDEK_YUKLEME_SINIRI if sinir is None else sinir
    gecici = dizin() / f".yukleniyor_{os.getpid()}_{datetime.now():%H%M%S%f}"
    boyut = 0
    try:
        with open(gecici, "wb") as f:
            for parca in parcalar:
                boyut += len(parca)
                if boyut > sinir:
                    raise YedekHatasi(f"Dosya sınırdan büyük ({sinir // 2**20} MB).")
                f.write(parca)
        if boyut == 0:
            raise YedekHatasi("Dosya boş.")
        tur, uzanti = _tur_tani(gecici)
        t = datetime.now()
        while True:
            hedef = dizin() / f"fetokul_{'tam_' if tur == 'tam' else ''}{t:%Y%m%d_%H%M%S}.{uzanti}"
            if not hedef.exists():
                break
            t = t.replace(microsecond=0) + timedelta(seconds=1)
        gecici.replace(hedef)
    finally:
        gecici.unlink(missing_ok=True)
    try:
        sonuc = _dogrula_yol(hedef)
    except YedekHatasi:
        hedef.unlink(missing_ok=True)
        raise
    return hedef, sonuc


def listele() -> list[dict]:
    """Yedekler, yeniden eskiye."""
    out = []
    for f in dizin().iterdir():
        if f.is_file() and AD_KALIBI.match(f.name):
            st = f.stat()
            out.append({"ad": f.name, "boyut": st.st_size, "zaman": datetime.fromtimestamp(st.st_mtime),
                        "tur": "Tam" if _tur(f.name) == "tam" else ("PostgreSQL" if ".sql." in f.name else "SQLite")})
    return sorted(out, key=lambda x: x["ad"], reverse=True)


def yol(ad: str) -> Path | None:
    """Yalnız beklenen ada uyan ve var olan yedek dosyası (yol gezintisine karşı)."""
    if not AD_KALIBI.match(ad or ""):
        return None
    p = dizin() / ad
    return p if p.is_file() else None


def sil(ad: str) -> bool:
    p = yol(ad)
    if not p:
        return False
    p.unlink()
    return True


def _psql(sql: bytes, *, tek_islem: bool = True) -> None:
    db = settings.DATABASES["default"]
    komut = ["podman", "exec", "-i", settings.DB_KONTEYNER, "psql", "-U", db["USER"], "-d", db["NAME"],
             "-v", "ON_ERROR_STOP=1", "-q", "-o", "/dev/null"]
    if tek_islem:
        komut.append("--single-transaction")
    try:
        p = subprocess.run(komut, input=sql, capture_output=True, timeout=600)
    except FileNotFoundError:
        raise YedekHatasi("podman bulunamadı.") from None
    except subprocess.TimeoutExpired:
        raise YedekHatasi("Geri yükleme 600 sn içinde bitmedi.") from None
    if p.returncode != 0:
        raise YedekHatasi("psql başarısız: " + p.stderr.decode("utf-8", "replace").strip()[-300:])


def _veri_ve_dosyalar(kaynak: Path) -> tuple[bytes, str, Path | None]:
    """Yedekten veritabanı dökümü ('sql'|'sqlite3') ve (tam yedekse) arşiv yolu."""
    if _tur(kaynak.name) == "tam":
        bilgi, _ = _tar_oku(kaynak)
        with tarfile.open(kaynak, "r:gz") as t:
            return t.extractfile(bilgi["veritabani"]).read(), bilgi["veritabani"].rsplit(".", 1)[1], kaynak
    with gzip.open(kaynak, "rb") as f:
        return f.read(), "sql" if ".sql." in kaynak.name else "sqlite3", None


def _yol_donustur(veri: bytes, donusum: tuple[str, str] | None) -> bytes:
    return veri.replace(donusum[0].encode(), donusum[1].encode()) if donusum and donusum[0] != donusum[1] else veri


def arsiv_evi(ad: str) -> str:
    """Tam yedeğin alındığı makinenin ev dizini öneki ('/home/kullanici/'); eski yedeklerde ya da DB yedeğinde ''."""
    p = yol(ad)
    if not p or _tur(p.name) != "tam":
        return ""
    return _tar_oku(p)[0].get("ev", "")


def _dosyalari_koy(arsiv: Path, donusum: tuple[str, str] | None = None) -> int:
    """Tam yedekteki dosyaları yerine koyar; VAR OLAN dosyaların üzerine yazmaz, `.env`'e dokunmaz. Konan dosya sayısı döner."""
    hedefler = {ad: Path(y) for ad, y in settings.YEDEK_DOSYALARI}
    konan = 0
    with tarfile.open(arsiv, "r:gz") as t:
        for m in t.getmembers():
            if not m.isfile() or not m.name.startswith("dosyalar/"):
                continue
            parcalar = m.name.split("/")[1:]
            if ".." in parcalar or not parcalar or parcalar[0] == ".env" or parcalar[0] not in hedefler:
                continue
            kok = hedefler[parcalar[0]]
            hedef = kok if len(parcalar) == 1 else kok.joinpath(*parcalar[1:])
            if hedef.exists():
                continue
            hedef.parent.mkdir(parents=True, exist_ok=True)
            veri = t.extractfile(m).read()
            if hedef.suffix == ".json":                       # json içindeki mutlak yollar da yeni ev dizinine uyarlanır
                veri = _yol_donustur(veri, donusum)
            hedef.write_bytes(veri)
            konan += 1
    return konan


def geri_yukle(ad: str, yol_donusumu: tuple[str, str] | None = None) -> Path:
    """Seçilen yedeği yükler; mevcut veriyi DEĞİŞTİRİR. Önce otomatik bir 'öncesi' veritabanı yedeği alınır (listede görünür).
    Tam yedekte eksik dosyalar da yerine konur (var olanların üzerine yazılmaz; `.env` elle alınır).
    `yol_donusumu=(eski, yeni)`: başka bir kullanıcıdan/makineden alınan yedekte mutlak yolların (ev dizini) uyarlanması.
    Yedeğin veritabanı türü çalışan motora uymalıdır. Döndürdüğü: geri yüklemeden önce alınan yedeğin yolu."""
    kaynak = yol(ad)
    if not kaynak:
        raise YedekHatasi("Yedek bulunamadı.")
    pg = motor() == "postgresql"
    dogrula(ad)                                      # bozuk yedek mevcut veriye dokunmadan reddedilir
    veri, uzanti, arsiv = _veri_ve_dosyalar(kaynak)
    if (uzanti == "sql") != pg:
        raise YedekHatasi("Yedeğin türü çalışan veritabanı motoruyla uyuşmuyor.")
    veri = _yol_donustur(veri, yol_donusumu)
    oncesi = al()                                   # geri dönüş güvencesi
    connection.close()
    if pg:
        _psql(b"DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        try:
            _psql(veri)
        except YedekHatasi as e:
            _psql(b"DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            with gzip.open(oncesi, "rb") as f:
                _psql(f.read())
            raise YedekHatasi(f"{e} — önceki veri geri konuldu ({oncesi.name}).") from None
    else:
        hedef = Path(settings.DATABASES["default"]["NAME"])
        gecici = hedef.with_suffix(".yukleme")
        gecici.write_bytes(veri)
        gecici.replace(hedef)
    if arsiv:
        _dosyalari_koy(arsiv, yol_donusumu)
    return oncesi


# --- Yedeğin makine dışına kopyalanması (USB/bağlı disk veya ağdaki başka bir bilgisayar) ---

def kopya_hedefleri() -> list[tuple[str, str]]:
    """Ayarlı kopya hedefleri: [('dizin', yol), ('ssh', 'kullanici@sunucu:/yol')]."""
    h = []
    if settings.YEDEK_KOPYA_DIZINI:
        h.append(("dizin", str(settings.YEDEK_KOPYA_DIZINI)))
    if settings.YEDEK_KOPYA_SSH:
        h.append(("ssh", settings.YEDEK_KOPYA_SSH))
    return h


def _kopya_dizin(hedef: str) -> int:
    """Bağlı dizine (USB vb.) eksik yedekleri kopyalar; yedeklerdeki saklama kuralını orada da uygular. Kopyalanan sayısı döner.
    Dizin YOKSA oluşturulmaz: USB takılı değilken bağlama noktasının altına yanlışlıkla yazılmasın."""
    d = Path(hedef)
    if not d.is_dir():
        raise YedekHatasi(f"{hedef} bulunamadı (USB takılı ve bağlı mı?).")
    n = 0
    for y in listele():
        h = d / y["ad"]
        if h.exists() and h.stat().st_size == y["boyut"]:
            continue
        gecici = d / (y["ad"] + ".yaziliyor")
        try:
            shutil.copyfile(dizin() / y["ad"], gecici)
            gecici.replace(h)
        except OSError as e:
            gecici.unlink(missing_ok=True)
            raise YedekHatasi(f"{hedef} içine yazılamadı: {e}") from None
        n += 1
    # hedefte de her türden en yeni `YEDEK_SAKLA` kalsın (yalnız yedek adına uyan dosyalar)
    for tur in ("db", "tam"):
        adlar = sorted((f.name for f in d.iterdir() if f.is_file() and AD_KALIBI.match(f.name) and _tur(f.name) == tur), reverse=True)
        for ad in adlar[settings.YEDEK_SAKLA:]:
            (d / ad).unlink(missing_ok=True)
    return n


def _kopya_ssh(hedef: str) -> int:
    """rsync ile (ssh anahtarlı, parolasız) başka bilgisayara kopyalar; var olan dosyaların üzerine yazmaz. Hedefte silme yapılmaz."""
    komut = ["rsync", "-a", "--ignore-existing", "--itemize-changes", "--include", "fetokul_*.gz", "--include", "fetokul_*.tar.gz",
             "--exclude", "*", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=15", f"{dizin()}/", hedef.rstrip("/") + "/"]
    try:
        p = subprocess.run(komut, capture_output=True, timeout=1800)
    except FileNotFoundError:
        raise YedekHatasi("rsync bulunamadı.") from None
    except subprocess.TimeoutExpired:
        raise YedekHatasi("rsync 30 dk içinde bitmedi.") from None
    if p.returncode != 0:
        raise YedekHatasi(f"rsync başarısız ({hedef}): " + p.stderr.decode("utf-8", "replace").strip()[-300:])
    return sum(1 for satir in p.stdout.decode("utf-8", "replace").splitlines() if satir.startswith(">f"))


def kopyala() -> list[dict]:
    """Tüm kopya hedeflerine eksik yedekleri kopyalar. Her hedef için {hedef, tur, kopyalanan, hata}; sonuç durum dosyasına yazılır."""
    sonuc = []
    for tur, hedef in kopya_hedefleri():
        try:
            n = _kopya_dizin(hedef) if tur == "dizin" else _kopya_ssh(hedef)
            sonuc.append({"hedef": hedef, "tur": tur, "kopyalanan": n, "hata": ""})
        except YedekHatasi as e:
            sonuc.append({"hedef": hedef, "tur": tur, "kopyalanan": 0, "hata": str(e)})
    durum_yaz("kopya", sonuc)
    return sonuc


# --- Son çalışma durumu (sayfada gösterilir) ---

def _durum_yolu() -> Path:
    return dizin() / ".durum.json"


def durum_oku() -> dict:
    try:
        return json.loads(_durum_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def durum_yaz(anahtar: str, deger) -> None:
    d = durum_oku()
    d[anahtar] = {"zaman": datetime.now().isoformat(timespec="seconds"), "sonuc": deger}
    _durum_yolu().write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def zamanlayici_durumu() -> dict:
    """systemd kullanıcı zamanlayıcısının durumu: {kurulu, etkin, sonraki}."""
    def sistemctl(*a):
        try:
            return subprocess.run(["systemctl", "--user", *a], capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    etkin = sistemctl("is-active", "fetokul-yedek.timer")
    sonraki = ""
    if etkin == "active":
        for satir in sistemctl("show", "fetokul-yedek.timer", "-p", "NextElapseUSecRealtime").splitlines():
            if "=" in satir:
                sonraki = satir.split("=", 1)[1]
    return {"etkin": etkin == "active", "sonraki": sonraki}
