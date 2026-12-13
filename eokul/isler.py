"""
Web'den başlatılan E-Okul giriş işleri.

Her iş `eokul_gir ... --is-dizini <dizin>` komutunu ayrı bir süreçte çalıştırır (Chromium bu
bilgisayarda görünür açılır). Terminaldeki "Enter'a basın" adımları dosyalarla yürür:
    <dizin>/is.json      başlatma bilgisi (çözüm, şubeler, pid, zaman)
    <dizin>/cikti.log    komutun tüm çıktısı
    <dizin>/bekle.txt    iş kullanıcı onayı bekliyorsa gösterilecek mesaj
    <dizin>/devam        web'deki "Devam" düğmesi oluşturur; komut görünce siler
    <dizin>/sonuc.json   iş bitince: {"kod": 0|1, "sonuclar": [[şube, durum, süre], ...], "mesaj": ...}
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.conf import settings

_SURECLER: dict[str, subprocess.Popen] = {}   # bu sunucu sürecinin başlattıkları (zombi kalmasın diye)


def isler_koku() -> Path:
    kok = Path(getattr(settings, "EOKUL_KAYIT_DIZINI", settings.BASE_DIR / "eokul_kayitlar")) / "isler"
    kok.mkdir(parents=True, exist_ok=True)
    return kok


# --------------------------------------------------------------------------- komut tarafı

class WebOnayi:
    """eokul_gir içinde input() yerine kullanılır: mesajı yazar, web'den 'devam' gelene dek bekler."""

    def __init__(self, dizin: Path):
        self.dizin = Path(dizin)
        # Beklerken Playwright olaylarını işletecek işlev (giris.calistir atar). Olmazsa sekme
        # listesi/adresleri eskir ve E-Okul uyarı pencereleri bekleme bitene dek kabul edilmez.
        self.pompa = lambda: time.sleep(0.5)

    def __call__(self, mesaj: str):
        mesaj = (mesaj.replace("Enter'a basın", "Devam'a basın")
                 .replace("kapatmak için Enter", "tarayıcıyı kapatmak için Devam'a basın"))
        devam = self.dizin / "devam"
        devam.unlink(missing_ok=True)
        (self.dizin / "bekle.txt").write_text(mesaj, encoding="utf-8")
        print(f"[ONAY BEKLENİYOR] {mesaj}", flush=True)
        try:
            while not devam.exists():
                self.pompa()
            print(f"[{datetime.now():%H:%M:%S}] Onay alındı (Devam), sürüyor...", flush=True)
        finally:
            (self.dizin / "bekle.txt").unlink(missing_ok=True)
            devam.unlink(missing_ok=True)


def sonuc_yaz(dizin: Path, kod: int, sonuclar=None, mesaj: str = ""):
    (Path(dizin) / "sonuc.json").write_text(
        json.dumps({"kod": kod, "sonuclar": sonuclar or [], "mesaj": mesaj}, ensure_ascii=False),
        encoding="utf-8")


# --------------------------------------------------------------------------- web tarafı

@dataclass
class Is:
    kimlik: str
    dizin: Path

    @property
    def bilgi(self) -> dict:
        try:
            return json.loads((self.dizin / "is.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @property
    def sonuc(self) -> dict | None:
        try:
            return json.loads((self.dizin / "sonuc.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @property
    def bekleme_mesaji(self) -> str:
        try:
            return (self.dizin / "bekle.txt").read_text(encoding="utf-8")
        except OSError:
            return ""

    @property
    def bekleme_no(self) -> int:
        """Her onay adımını ayırt etmek için bekle.txt'nin zamanı (aynı mesaj art arda gelebilir)."""
        try:
            return (self.dizin / "bekle.txt").stat().st_mtime_ns
        except OSError:
            return 0

    def cikti(self) -> str:
        try:
            return (self.dizin / "cikti.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def calisiyor(self) -> bool:
        if self.sonuc is not None:
            return False
        p = _SURECLER.get(self.kimlik)
        if p is not None:
            return p.poll() is None
        pid = self.bilgi.get("pid")
        if not pid:
            return False
        from timetableprogram import surec   # başka bir sunucu sürecinin başlattığı iş (zombi = bitmiş)
        return surec.canli(pid)

    @property
    def durum(self) -> str:
        """'bekliyor' | 'calisiyor' | 'tamam' | 'sorunlu' | 'durduruldu' | 'yarim'"""
        s = self.sonuc
        if s is not None:
            if s.get("mesaj") == "durduruldu":
                return "durduruldu"
            return "tamam" if s.get("kod") == 0 else "sorunlu"
        if self.calisiyor():
            return "bekliyor" if self.bekleme_mesaji else "calisiyor"
        return "yarim"

    def devam_et(self):
        if self.bekleme_mesaji:
            (self.dizin / "devam").touch()

    def durdur(self):
        pid = self.bilgi.get("pid")
        if pid and self.calisiyor():
            from timetableprogram import surec
            surec.durdur(pid)
            p = _SURECLER.get(self.kimlik)
            if p is not None:
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    surec.durdur(pid, zorla=True)
        if self.sonuc is None:
            sonuc_yaz(self.dizin, 1, mesaj="durduruldu")
        (self.dizin / "bekle.txt").unlink(missing_ok=True)


def _surec_secenekleri() -> dict:
    from timetableprogram import surec
    return surec.secenekler()


def isleri_listele() -> list[Is]:
    return [Is(d.name, d) for d in sorted(isler_koku().iterdir(), reverse=True) if d.is_dir()]


def is_getir(kimlik: str) -> Is | None:
    return next((i for i in isleri_listele() if i.kimlik == kimlik), None)


def calisan_is() -> Is | None:
    return next((i for i in isleri_listele() if i.calisiyor()), None)


def baslat(cozum_kimlik: str, subeler: list[str] | None, zorla: bool = False) -> Is:
    """subeler=None -> tüm şubeler."""
    if calisan_is():
        raise RuntimeError("Zaten çalışan bir E-Okul girişi var.")
    kimlik = datetime.now().strftime("%Y%m%d_%H%M%S")
    dizin = isler_koku() / kimlik
    dizin.mkdir()
    komut = [sys.executable, "-u", str(Path(settings.BASE_DIR) / "manage.py"), "eokul_gir", cozum_kimlik,
             *(subeler or ["--hepsi"]), "--evet", "--is-dizini", str(dizin)]
    if zorla:
        komut.append("--zorla")
    ortam = dict(os.environ, PYTHONUNBUFFERED="1")
    with open(dizin / "cikti.log", "wb") as cikti:
        p = subprocess.Popen(komut, cwd=settings.BASE_DIR, stdout=cikti, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env=ortam, **_surec_secenekleri())
    _SURECLER[kimlik] = p
    (dizin / "is.json").write_text(json.dumps({
        "cozum": cozum_kimlik, "subeler": subeler or "hepsi", "pid": p.pid,
        "baslangic": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
    }, ensure_ascii=False), encoding="utf-8")
    return Is(kimlik, dizin)
