"""
Kabul edilmiş çözümü Okul Yönetim sunucusuna yayınlama.

FET sunucuda çalışmaz; program bu PC'de üretilir. Kabul edilen çözüm, nöbet listesiyle birlikte
bir paket hâlinde sunucuya GÖNDERİLİR (PC'nin sabit IP'si olmadığı için bağlantıyı PC başlatır).
Sunucuda paket "Gelen FET programları"nda bekler; ders programına ve nöbet listesine ancak orada
bir üst yönetici "İçeri al" dediğinde yazılır (bkz. nobet_proje/dersprogrami/services/fet_yayin.py).

Paket (zip): manifest.json, program.fet (<ad>_data_and_timetable.fet; okul-kopru yorumu varsa olduğu gibi kalır, yoksa
Okul Yönetim satırları Teacher × Students × Subject'ten kurar),
nobet.json ([{"gun", "ogretmen", "yer"}]).
"""

from __future__ import annotations

import datetime
import io
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
import uuid
import zipfile

from django.conf import settings

from .models import OkulVeriAktarimi
from .timetable.nobet import nobet_oku
from .timetable.sonuclar import Cozum

PAKET_SURUMU = 1
YAYIN_YOLU = "/dersprogrami/fet/yayin/gelen/"
GUNLER = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma")


class YayinHatasi(Exception):
    pass


def varsayilan_uygulama_tarihi(c: Cozum) -> datetime.date:
    """Programın dosya adındaki YYYYAAGG (ör. ders_programi_20261123_cozum) varsa o, yoksa gelecek pazartesi.

    Önce çözümün kendi adına, sonra yolun iç kısımlarından dışa doğru bakılır (çalışma adındaki tarih
    — ör. cozum_20261121_v2 — üretim tarihidir, uygulama tarihi değil)."""
    for parca in re.findall(r"(20\d{6})", c.ad) + re.findall(r"(20\d{6})", "/".join(reversed(c.kimlik.split("/")))):
        try:
            return datetime.datetime.strptime(parca, "%Y%m%d").date()
        except ValueError:
            continue
    bugun = datetime.date.today()
    return bugun + datetime.timedelta(days=(7 - bugun.weekday()) % 7 or 7)


def nobet_listesi(c: Cozum) -> list[dict]:
    dosya = c.nobet_dosyasi()
    if dosya is None:
        raise YayinHatasi("Çözümün yanında nöbet listesi (NobetciListesi*.xlsx) bulunamadı; "
                          "nöbetsiz paket gönderilmez.")
    sonuc = []
    for n in nobet_oku(dosya):
        if n.gun not in GUNLER:
            raise YayinHatasi(f"Nöbet listesinde tanınmayan gün: {n.gun!r} ({n.ogretmen})")
        sonuc.append({"gun": n.gun, "ogretmen": " ".join(n.ogretmen.split()), "yer": n.yer})
    if not sonuc:
        raise YayinHatasi(f"{dosya.name} boş.")
    return sonuc


def paket_olustur(c: Cozum, uygulama_tarihi: datetime.date) -> bytes:
    if not c.kabul_edildi:
        raise YayinHatasi("Yalnızca kabul edilmiş çözüm yayınlanabilir.")
    a = OkulVeriAktarimi.son()
    manifest = {
        "surum": PAKET_SURUMU,
        "cozum": c.kimlik,
        "uygulama_tarihi": uygulama_tarihi.isoformat(),
        "okul_adi": a.okul_adi if a else "",
        "egitim_yili": a.egitim_yili if a else "",
        "donem": a.donem if a else "",
        "kaynak": socket.gethostname()[:100],
        "olusturma": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("program.fet", c.fet.read_bytes())
        zf.writestr("nobet.json", json.dumps(nobet_listesi(c), ensure_ascii=False, indent=2))
    return tampon.getvalue()


def paket_adi(c: Cozum, uygulama_tarihi: datetime.date) -> str:
    return f"fet_yayini_{c.calisma}_{uygulama_tarihi:%Y%m%d}.zip"


def sunucu_ayarli_mi() -> bool:
    return bool(settings.OKUL_YONETIM_URL and settings.FET_YAYIN_ANAHTARI)


def gonder(paket: bytes, dosya_adi: str = "paket.zip", zaman_asimi: int = 60) -> dict:
    """Paketi sunucuya multipart POST ile gönderir; sunucunun JSON yanıtını döndürür."""
    if not sunucu_ayarli_mi():
        raise YayinHatasi("Sunucu adresi ya da anahtar tanımlı değil (.env: OKUL_YONETIM_URL, FET_YAYIN_ANAHTARI).")
    sinir = uuid.uuid4().hex
    govde = b"".join([
        f"--{sinir}\r\n".encode(),
        f'Content-Disposition: form-data; name="paket"; filename="{dosya_adi}"\r\n'.encode(),
        b"Content-Type: application/zip\r\n\r\n", paket, b"\r\n",
        f"--{sinir}--\r\n".encode(),
    ])
    istek = urllib.request.Request(
        settings.OKUL_YONETIM_URL + YAYIN_YOLU, data=govde, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={sinir}",
                 "Authorization": f"Bearer {settings.FET_YAYIN_ANAHTARI}",
                 "User-Agent": "timetableokul-yayin/1"},
    )
    baglam = None
    if settings.OKUL_YONETIM_URL.startswith("https://"):
        ca = getattr(settings, "OKUL_YONETIM_CA", "")
        try:   # sunucunun kendi yerel CA'sı varsa onunla doğrula; doğrulama asla kapatılmaz
            baglam = ssl.create_default_context(cafile=ca) if ca else ssl.create_default_context()
        except OSError as e:
            raise YayinHatasi(f"OKUL_YONETIM_CA okunamadı ({ca}): {e}") from None
        if ca:
            # Okul Yönetim kurulumcusunun yerel CA'sında "key usage" eklentisi yok; Python 3.13'ün varsayılan
            # VERIFY_X509_STRICT kipi bu yüzden reddeder (tarayıcılar/curl kabul eder). Yalnızca bu ek katılık
            # gevşetilir — zincir ve ad/IP doğrulaması aynen sürer.
            baglam.verify_flags &= ~ssl.VERIFY_X509_STRICT
    try:
        with urllib.request.urlopen(istek, timeout=zaman_asimi, context=baglam) as yanit:
            return json.loads(yanit.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            hata = json.loads(e.read().decode("utf-8")).get("hata", "")
        except ValueError:
            hata = ""
        raise YayinHatasi(f"Sunucu reddetti (HTTP {e.code}){': ' + hata if hata else ''}") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            raise YayinHatasi("Sunucunun HTTPS sertifikası doğrulanamadı. Sunucunun yerel CA sertifikasını "
                              "(https://<sunucu>/yerel-ca-sertifikasi/) indirip .env'de OKUL_YONETIM_CA ile gösterin."
                              ) from None
        raise YayinHatasi(f"Sunucuya ulaşılamadı ({settings.OKUL_YONETIM_URL}): {e.reason}") from None
    except (TimeoutError, OSError) as e:
        raise YayinHatasi(f"Sunucuya ulaşılamadı ({settings.OKUL_YONETIM_URL}): {getattr(e, 'reason', e)}") from None
    except ValueError:
        raise YayinHatasi("Sunucudan beklenmeyen yanıt (JSON değil). Adres doğru mu?") from None
