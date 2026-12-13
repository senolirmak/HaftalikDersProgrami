"""
Haftalık ders programını Playwright ile E-Okul OOK11002 (Ders Programı) sayfasına girer.

eokulhaftalik/programgir.py'den taşındı; yalnızca veri kaynağı değişti (çarşaf yerine FET çözümü).
Akış: tarayıcı açılır -> kullanıcı MEBBIS'e girip OOK11002'yi açar -> her şube için
listele, 40 saati seç, kaydet, yeniden listeleyip doğrula.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .program import GUNLER


class Kayit:
    """Saatli olarak ekrana ve kayıt dosyasına yazar."""

    def __init__(self, dizin: Path, yaz=print):
        dizin.mkdir(parents=True, exist_ok=True)
        self.dosya = dizin / f"programgir_{datetime.now():%Y%m%d_%H%M%S}.log"
        self._yaz = yaz

    def __call__(self, mesaj: str):
        satir = f"[{datetime.now():%H:%M:%S}] {mesaj}"
        self._yaz(satir)
        with open(self.dosya, "a", encoding="utf-8") as f:
            f.write(satir + "\n")


def _girdi(mesaj: str):
    input(mesaj)


def calistir(program: dict[str, dict[str, list[str]]], subeler: dict[str, str], secili: list[str],
             log: Kayit, girdi=_girdi, gorunur: bool = True,
             baslangic: str = "https://mebbis.meb.gov.tr/default.aspx") -> list[tuple[str, str, float]]:
    """program: {şube: {gün: [8 kod]}}, subeler: {şube: E-Okul şube kodu}. (şube, durum, süre) listesi döner."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    @contextmanager
    def bekleme(ad, timeout_sn):
        """Sayfa yenilenmesini bekleyen işlemi süresiyle raporlar; uzarsa 10 sn'de bir haber verir."""
        log(f"  {ad}: E-Okul yanıtı bekleniyor...")
        basla, bitti = time.monotonic(), threading.Event()

        def haber_ver():  # yalnızca yazdırır, Playwright'a dokunmaz
            while not bitti.wait(10):
                log(f"  {ad}: hâlâ bekleniyor ({time.monotonic() - basla:.0f} sn / en fazla {timeout_sn} sn)")

        threading.Thread(target=haber_ver, daemon=True).start()
        try:
            yield
        except PlaywrightTimeout:
            raise RuntimeError(f"{ad}: E-Okul {timeout_sn} sn içinde yanıt vermedi") from None
        finally:
            bitti.set()
        log(f"  {ad}: tamamlandı ({time.monotonic() - basla:.1f} sn)")

    def eokul_mesaji(page, ad):
        mesaj = page.inner_text("#OOMPageHeader1_lblHata").strip()
        if mesaj:
            log(f"  {ad}: E-Okul mesajı: {mesaj}")
        return mesaj

    def sube_listele(page, sube_kodu, ad="Listeleme"):
        page.select_option("#Us_SinifSube1_ddlSinifSube", sube_kodu)
        with bekleme(ad, 30), page.expect_navigation(timeout=30_000):
            page.click("#btnListele")
        eokul_mesaji(page, ad)
        if page.input_value("#hdnSubeKodu") != sube_kodu:
            raise RuntimeError(f"{sube_kodu} listelenemedi")

    def programi_doldur(page, haftalik):
        for gun in GUNLER:
            for i, kod in enumerate(haftalik[gun]):
                sel = f"#dgListe_ddlDersAdi{gun}_{i}"
                mevcut = page.eval_on_selector_all(f"{sel} option", "els => els.map(e => e.value)")
                if kod not in mevcut:
                    raise ValueError(f"{gun} {i + 1}. ders: {kod} bu şubede yok")
                page.select_option(sel, value=kod)

    def kaydet(page):
        with bekleme("Kaydetme", 60), page.expect_navigation(timeout=60_000):
            page.click("img[alt='Kaydet']")
        if not eokul_mesaji(page, "Kaydetme"):
            log("  Kaydetme: E-Okul mesaj göstermedi")

    def dogrula(page, haftalik):
        farklar = []
        for gun in GUNLER:
            for i, kod in enumerate(haftalik[gun]):
                secili_kod = page.input_value(f"#dgListe_ddlDersAdi{gun}_{i}")
                if secili_kod != kod:
                    farklar.append(f"{gun} {i + 1}. saat: beklenen {kod}, E-Okul'da {secili_kod}")
        for f in farklar:
            log(f"  FARK: {f}")
        return not farklar

    sonuclar: list[tuple[str, str, float]] = []
    with sync_playwright() as p:
        # Tek (kalıcı) context: elle açılan sekmeler de bu context'e düşer. "" = geçici profil.
        context = p.chromium.launch_persistent_context("", headless=not gorunur, ignore_https_errors=True)

        def dialog_kabul(pg):
            pg.on("dialog", lambda d: (log(f"  E-Okul uyarı penceresi: {d.message!r}"), d.accept()))

        context.on("page", dialog_kabul)

        def pompa(sure_ms=500):
            """Playwright olaylarını işletir (sekme/adres bilgisi güncellenir, uyarı pencereleri kabul edilir)."""
            for pg in reversed(context.pages):
                try:
                    pg.wait_for_timeout(sure_ms)
                    return
                except Exception:
                    continue
            time.sleep(sure_ms / 1000)

        if hasattr(girdi, "pompa"):
            girdi.pompa = pompa
        page = context.pages[0] if context.pages else context.new_page()
        dialog_kabul(page)

        page.goto(baslangic)
        girdi("MEBBIS'e giriş yapın, E-Okul'a geçin, OOK11002 (Ders Programı) sayfasını açın, Enter'a basın...")

        def ders_programi_frame():
            """E-Okul yeni sekmede ya da iframe içinde açılabilir: OOK11002 olan frame'i bul."""
            for _ in range(6):   # sayfa o an yükleniyor olabilir: birkaç kez, olayları işleterek dene
                fr = _frame_ara()
                if fr is not None:
                    return fr
                pompa(500)
            return None

        def _frame_ara():
            for pg in reversed(context.pages):
                for fr in pg.frames:
                    try:
                        if "OOK11002" in fr.url or fr.query_selector("#Us_SinifSube1_ddlSinifSube"):
                            return fr
                    except Exception:
                        pass  # o an yeniden yüklenen frame
            return None

        while (frame := ders_programi_frame()) is None:
            log(f"Ders Programı (OOK11002) sayfası bulunamadı. Açık sekme sayısı: {len(context.pages)}")
            for pg in context.pages:
                try:
                    baslik = pg.title()
                except Exception:
                    baslik = "?"
                log(f"  - {pg.url}  [{baslik}]")
            girdi("Sayfayı script'in açtığı bu tarayıcı penceresinde açıp Enter'a basın...")

        frame.wait_for_selector("#Us_SinifSube1_ddlSinifSube", state="attached", timeout=15_000)
        frame.page.bring_to_front()

        log(f"Başlıyor: {len(secili)} şube, kayıt dosyası {log.dosya}")
        for n, sube in enumerate(secili, 1):
            kod, haftalik = subeler[sube], program[sube]
            log(f"--- {sube} ({kod}) [{n}/{len(secili)}] ---")
            basla = time.monotonic()
            try:
                sube_listele(frame, kod)
                programi_doldur(frame, haftalik)
                log(f"  Dersler seçildi ({sum(len(v) for v in haftalik.values())} saat)")
                kaydet(frame)
                sube_listele(frame, kod, "Kontrol için yeniden listeleme")
                durum = "tamam" if dogrula(frame, haftalik) else "FARK VAR"
            except Exception as e:
                log(f"  HATA: {e}")
                durum = "HATA"
            sure = time.monotonic() - basla
            log(f"  Sonuç: {durum} ({sure:.1f} sn)")
            sonuclar.append((sube, durum, sure))
            frame.wait_for_timeout(2000)  # sunucuyu yormamak için

        sorunlu = [s for s, d, _ in sonuclar if d != "tamam"]
        log(f"ÖZET: {len(secili) - len(sorunlu)}/{len(secili)} şube sorunsuz girildi, "
            f"toplam {sum(t for *_, t in sonuclar) / 60:.1f} dk")
        for s, d, t in sonuclar:
            log(f"  {s:6} {d:9} {t:5.1f} sn")
        if sorunlu:
            log(f"Sorunlu şubeler: {' '.join(sorunlu)}")

        girdi("Bitti, kapatmak için Enter...")
        context.close()
        log("Tarayıcı kapatıldı.")
    return sonuclar
