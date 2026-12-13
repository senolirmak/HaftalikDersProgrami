"""
fet-cl (FET komut satırı) çalıştırma ve sonuçlarını okuma.

fet-cl çıktı dizini yapısı (girdi adı = <ad>):
    <cikti>/logs/result.txt, difficult_activities.txt, max_placed_activities.txt ...
    <cikti>/timetables/<ad>/            -> başarılı tam çözüm
    <cikti>/timetables/<ad>-highest/    -> süre dolduysa: en çok yerleştirilen durum
    <cikti>/timetables/<ad>-current/    -> süre dolduysa: son durum
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from collections import deque
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from django.conf import settings


@dataclass
class Yerlesim:
    gun: str
    saat: str
    oda: str = ""


@dataclass
class CalistirmaSonucu:
    girdi: Path
    cikti_dizini: Path
    durum: str                      # "basarili" | "sure_doldu" | "imkansiz" | "hata"
    sure_sn: float
    yerlesimler: dict[int, Yerlesim] = field(default_factory=dict)
    zor_etkinlikler_metni: str = ""
    yumusak_catismalar_metni: str = ""
    stdout: str = ""
    sonuc_dizini: Path | None = None   # tablo/HTML dosyalarının bulunduğu dizin

    @property
    def yerlesen_sayisi(self) -> int:
        return sum(1 for y in self.yerlesimler.values() if y.gun)

    @property
    def basarili(self) -> bool:
        return self.durum == "basarili"


def fet_cl_komutu(girdi: Path | None = None, cikti: Path | None = None) -> list[str]:
    """fet-cl'yi başlatan komutun başı. settings.FET_CL_PODMAN doluysa podman kapsayıcısıdır: ağsız, kullanıcı
    kimliği korunur (çıktı dosyaları kullanıcıya ait olur), girdi dizini salt okunur, çıktı dizini yazılır."""
    imaj = getattr(settings, "FET_CL_PODMAN", None)
    if not imaj:
        return [fet_cl_yolu()]
    komut = ["podman", "run", "--rm", "--network=none", "--userns=keep-id", "--log-driver=none"]
    girdi_d = Path(girdi).parent if girdi else None
    cikti = Path(cikti) if cikti else None
    if girdi_d and cikti and (girdi_d == cikti or cikti in girdi_d.parents):      # girdi çıktı dizininde ya da altında
        komut += ["-v", f"{cikti}:{cikti}"]
    elif girdi_d and cikti and girdi_d in cikti.parents:                          # çıktı girdi dizininin altında
        komut += ["-v", f"{girdi_d}:{girdi_d}"]
    else:
        if girdi_d:
            komut += ["-v", f"{girdi_d}:{girdi_d}:ro"]
        if cikti:
            komut += ["-v", f"{cikti}:{cikti}"]
    if cikti:
        komut += ["-w", str(cikti)]
    return komut + [imaj]


def fet_cl_yolu() -> str:
    yol = getattr(settings, "FET_CL_YOLU", None) or shutil.which("fet-cl")
    if not yol:
        raise FileNotFoundError("fet-cl bulunamadı. settings.FET_CL_YOLU ayarlayın veya FET'i kurun.")
    return yol


def yerlesimleri_oku(xml_yolu: Path) -> dict[int, Yerlesim]:
    sonuc: dict[int, Yerlesim] = {}
    if not xml_yolu.exists():
        return sonuc
    for a in ET.parse(xml_yolu).getroot().findall("Activity"):
        id_ = int(a.findtext("Id", "0"))
        sonuc[id_] = Yerlesim(
            gun=(a.findtext("Day") or "").strip(),
            saat=(a.findtext("Hour") or "").strip(),
            oda=(a.findtext("Room") or "").strip(),
        )
    return sonuc


def _oku(yol: Path) -> str:
    return yol.read_text(encoding="utf-8-sig", errors="replace") if yol.exists() else ""


_ANLIK = re.compile(r"added_act==(\d+)")


def _izleyerek_calistir(komut: list[str], cwd: Path, zaman_asimi: float, ilerleme: Path) -> str:
    """fet-cl --verbose çıktısını akış hâlinde okur; anlık yerleşen sayısını dosyaya yazar."""
    ilerleme.parent.mkdir(parents=True, exist_ok=True)
    gecici = ilerleme.with_suffix(".tmp")
    son_satirlar: deque[str] = deque(maxlen=300)
    p = subprocess.Popen(komut, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                         cwd=cwd, bufsize=1 << 16)
    zamanlayici = threading.Timer(zaman_asimi, p.kill)
    zamanlayici.start()
    anlik, yazilan, son_yazim = None, None, 0.0
    try:
        for satir in p.stdout:
            m = _ANLIK.search(satir)
            if m:
                anlik = int(m.group(1))
            elif "==" not in satir:          # ayrıntı satırları ("x==y") atlanır
                son_satirlar.append(satir.rstrip("\n"))
            simdi = time.monotonic()
            if anlik is not None and anlik != yazilan and simdi - son_yazim >= 0.5:
                gecici.write_text(f"{anlik}\n", encoding="utf-8")
                gecici.replace(ilerleme)
                yazilan, son_yazim = anlik, simdi
        p.wait()
    finally:
        zamanlayici.cancel()
        if p.poll() is None:
            p.kill()
    if not zamanlayici.is_alive() and p.returncode and p.returncode < 0 and not son_satirlar:
        son_satirlar.append("fet-cl zaman aşımına uğradı")
    return "\n".join(son_satirlar)


def calistir(
    girdi: str | Path,
    sure_siniri: int = 600,
    cikti_dizini: str | Path | None = None,
    dil: str = "tr",
    html: bool = False,
    tohum: tuple[int, int, int, int, int, int] | None = None,
    ek_secenekler: dict[str, str] | None = None,
    ilerleme_dosyasi: str | Path | None = None,
) -> CalistirmaSonucu:
    """fet-cl'i çalıştırır, bitmesini bekler ve sonucu okur.

    html=False iken yalnızca XML/istatistik çıktıları yazılır (hızlı, az yer kaplar).
    ilerleme_dosyasi verilirse fet-cl --verbose ile çalışır; FET'in o anda yerleştirmiş olduğu etkinlik sayısı
    ("Trying to place activity number added_act==N") yarım saniyede bir bu dosyaya yazılır. Ayrıntılı çıktı
    çok hacimli olduğundan saklanmaz; yalnız ayrıntı olmayan son satırlar tutulur.
    """
    girdi = Path(girdi).resolve()
    if cikti_dizini is None:
        kok = Path(settings.TIMETABLE_CALISMA_DIZINI)
        cikti_dizini = kok / f"{girdi.stem}_{datetime.now():%Y%m%d_%H%M%S}"
    cikti_dizini = Path(cikti_dizini).resolve()
    cikti_dizini.mkdir(parents=True, exist_ok=True)

    secenekler = {
        "inputfile": str(girdi),
        "outputdir": str(cikti_dizini),
        "timelimitseconds": str(sure_siniri),
        "language": dil,
        "htmllevel": "2" if html else "0",
        "warnifusinggroupactivitiesininitialorder": "false",
        "warnsubgroupswiththesameactivities": "false",
    }
    if not html:
        for anahtar in ("dayshorizontal", "daysvertical", "timehorizontal", "timevertical"):
            secenekler[f"writetimetables{anahtar}"] = "false"
    if tohum:
        for ad, deger in zip(("10", "11", "12", "20", "21", "22"), tohum):
            secenekler[f"randomseeds{ad}"] = str(deger)
    secenekler.update(ek_secenekler or {})

    if ilerleme_dosyasi:
        secenekler["verbose"] = "true"
    komut = fet_cl_komutu(girdi, cikti_dizini) + [f"--{k}={v}" for k, v in secenekler.items()]
    baslangic = time.monotonic()
    if ilerleme_dosyasi:
        stdout = _izleyerek_calistir(komut, cikti_dizini, sure_siniri + 120, Path(ilerleme_dosyasi))
    else:
        try:
            p = subprocess.run(komut, capture_output=True, text=True,
                               timeout=sure_siniri + 120, cwd=cikti_dizini)
            stdout = p.stdout + p.stderr
        except subprocess.TimeoutExpired as e:
            stdout = f"fet-cl zaman aşımına uğradı: {e}"
    gecen = time.monotonic() - baslangic

    ad = girdi.stem
    tablolar = cikti_dizini / "timetables"
    log = cikti_dizini / "logs"
    sonuc_txt = _oku(log / "result.txt") + "\n" + stdout

    tam = tablolar / ad / f"{ad}_activities.xml"
    en_yuksek = tablolar / f"{ad}-highest" / f"{ad}_activities.xml"

    if tam.exists():
        durum, xml_yolu = "basarili", tam
    elif "Time exceeded" in sonuc_txt:
        durum, xml_yolu = "sure_doldu", en_yuksek
    elif "mpossible" in sonuc_txt:   # "Impossible" / "impossible"
        durum, xml_yolu = "imkansiz", en_yuksek
    else:
        durum, xml_yolu = "hata", en_yuksek

    return CalistirmaSonucu(
        girdi=girdi,
        cikti_dizini=cikti_dizini,
        durum=durum,
        sure_sn=gecen,
        yerlesimler=yerlesimleri_oku(xml_yolu),
        zor_etkinlikler_metni=_oku(log / "difficult_activities.txt"),
        yumusak_catismalar_metni=_oku(xml_yolu.parent / f"{ad}_soft_conflicts.txt"),
        stdout=stdout,
        sonuc_dizini=xml_yolu.parent if xml_yolu.parent.exists() else None,
    )
