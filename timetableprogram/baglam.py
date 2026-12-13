"""Tüm şablonlara: site başlığı (okul adı/yıl/dönem), FET kullanım bilgisi ve stil dosyası sürümü."""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path

from django.db import DatabaseError

VARSAYILAN_BASLIK = "Haftalık Ders Programları"
OKUL_CSS = Path(__file__).resolve().parent / "static" / "timetableprogram" / "css" / "okul.css"


def css_surumu() -> str:
    """okul.css'in değişme zamanı: adrese eklenir, dosya değişince tarayıcı önbellekteki eski sürümü kullanmaz."""
    try:
        return str(int(OKUL_CSS.stat().st_mtime))
    except OSError:
        return ""


@lru_cache(maxsize=1)
def fet_bilgisi() -> dict:
    """`fet-cl --version` çıktısından sürüm, lisans ve telif satırları (bir kez okunur)."""
    from .timetable.calistirici import fet_cl_komutu

    bilgi = {"surum": "", "lisans": "", "telif": ""}
    try:
        cikti = subprocess.run([*fet_cl_komutu(), "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired, FileNotFoundError):
        return bilgi
    for satir in (s.strip() for s in cikti.splitlines()):
        if satir.startswith("FET version"):
            bilgi["surum"] = satir.split()[-1]
        elif "license" in satir.lower():
            bilgi["lisans"] = satir
        elif satir.startswith("Copyright"):
            bilgi["telif"] = satir
    return bilgi


def rapor_donusu(request) -> dict:
    """Raporlar sayfasından (`/<çalışma>/raporlar/`) gelen istek `?rapor=<çalışma pk>` taşır. Bu durumda FET
    sayfalarının sol menüsü yalnız GERİ içerir (rapor_donus); gezinti bağlantıları parametreyi korur
    (rapor_ek: `&rapor=N`, rapor_ilk: `?rapor=N`)."""
    pk = request.GET.get("rapor", "")
    if not pk.isdigit():
        return {}
    from django.urls import reverse

    from timetablekopru.models import Calisma
    if not Calisma.objects.filter(pk=int(pk)).exists():
        return {}
    # kaynak=cozumler: Çözümler sayfasından gelindi; GERİ oraya döner (varsayılan Raporlar)
    cozumlerden = request.GET.get("kaynak") == "cozumler"
    ek = f"rapor={pk}" + ("&kaynak=cozumler" if cozumlerden else "")
    return {"rapor_donus": reverse("timetablekopru:cozumler" if cozumlerden else "timetablekopru:raporlar", args=[int(pk)]),
            "rapor_ek": f"&{ek}", "rapor_ilk": f"?{ek}"}


def site(request):
    from .models import OkulVeriAktarimi

    try:
        a = OkulVeriAktarimi.son()
    except DatabaseError:
        a = None
    return {
        "site_basligi": a.baslik if a else VARSAYILAN_BASLIK,
        "fet": fet_bilgisi(),
        "css_surumu": css_surumu(),
        **rapor_donusu(request),
    }
