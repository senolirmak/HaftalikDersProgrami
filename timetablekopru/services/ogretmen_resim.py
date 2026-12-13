"""Öğretmenlere haftalık ders programını resim (PNG) olarak hazırlama: WhatsApp ile elle gönderim için.

Yayındaki (uygulanmış, onaylı) çözümden çizilir (timetable.sonuclar); nöbet günü ve yeri çözümün kendi nöbet listesindendir. Resim yerel Chromium (Playwright) ile üretilir; dış servis ya da ağ bağımlılığı yoktur.
Otomatik gönderim yoktur: `wa_baglantisi` yalnız yöneticinin kendi WhatsApp'ında sohbeti açar."""
from __future__ import annotations

import io
import re
import urllib.parse
import zipfile
from pathlib import Path

from .yardimci import tr_sira

GUN_KISA = {"Pazartesi": "Pzt", "Salı": "Sal", "Çarşamba": "Çar", "Perşembe": "Per", "Cuma": "Cum"}


def telefon_duzelt(ham: str) -> str:
    """Rakamlara indirger; Türkiye numarası ise başına 90 koyar ("0 532 123 45 67" → "905321234567"). Geçersizse ""."""
    r = re.sub(r"\D", "", ham or "")
    if r.startswith("00"):
        r = r[2:]
    if r.startswith("0") and len(r) == 11:
        r = "9" + r
    elif len(r) == 10 and r.startswith("5"):
        r = "90" + r
    return r if 11 <= len(r) <= 15 else ""


def wa_baglantisi(telefon: str, metin: str = "") -> str:
    t = telefon_duzelt(telefon)
    if not t:
        return ""
    return f"https://wa.me/{t}" + (f"?text={urllib.parse.quote(metin)}" if metin else "")


def _dosya_adi(ad: str) -> str:
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    return re.sub(r"[^A-Za-z0-9]+", "_", ad.translate(tr)).strip("_")


def yazi_png(html_metni: str, adlar: list[str]) -> dict[str, bytes]:
    """Tebliğ yazısı HTML'indeki (timetableprogram tebligat.html) her `section.yazi` bölümünü A4 resmi (PNG) yapar.
    adlar: bölümlerin sırasıyla öğretmen adları. Tek tarayıcı açılışı (yerel Chromium, ağ gerekmez)."""
    from playwright.sync_api import sync_playwright
    sonuc: dict[str, bytes] = {}
    with sync_playwright() as p:
        tarayici = p.chromium.launch(headless=True)
        try:
            sayfa = tarayici.new_page(viewport={"width": 794, "height": 1123}, device_scale_factor=2)
            sayfa.set_content(html_metni, wait_until="load")
            bolumler = sayfa.locator("section.yazi")
            for i, ad in enumerate(adlar):
                sonuc[ad] = bolumler.nth(i).screenshot(type="png")
        finally:
            tarayici.close()
    return sonuc


def zip_yap(png: dict[str, bytes]) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_STORED) as z:
        for ad, b in sorted(png.items(), key=lambda x: tr_sira(x[0])):
            z.writestr(f"{_dosya_adi(ad)}.png", b)
    return tampon.getvalue()


def dosya_adi(ad: str) -> str:
    return _dosya_adi(ad)
