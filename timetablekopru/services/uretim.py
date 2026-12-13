"""Üretim: çalışmayı dışa aktarıp hazırlar, fet-cl'i paralel denemelerle arka planda çalıştırır.

Her çalıştırma ayrı dizinde (settings.TIMETABLE_CALISMA_DIZINI/timetablekopru/c<id>_run<no>_<zaman>/):
  <ad>.fet, kurallar.json, NobetciListesi.xlsx, etkinlikler.json  (dışa aktarım)
  <ad>_hazir.fet                                                   (hazırlanmış; fet-cl girdisi)
  p1/ p2/ ...                                                      (fet-cl çıktıları)
  uretim.log
İş `manage.py timetablekopru_uret <id>` komutuyla ayrı süreçte yürür (sayfa kapansa da sürer).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from timetableprogram import surec
from timetableprogram.timetable.dogrulama import yerlesim_oku
from timetableprogram.timetable.veri import oku

from ..models import Calisma, ProgramHucresi, UretimCalistirmasi
from . import kural_kaydi

VARSAYILAN = {"sure": 600, "paralel": 4, "html": 0, "tohum": "otomatik", "hatalara_ragmen": False}
SIMULASYON = {"sure": 120, "paralel": 4, "html": 0, "tohum": "otomatik", "hatalara_ragmen": True, "nobetsiz": True}


def kok() -> Path:
    return Path(settings.TIMETABLE_CALISMA_DIZINI) / "timetablekopru"


def calisiyor_mu(r: UretimCalistirmasi) -> bool:
    from timetableprogram import surec
    return surec.canli(r.pid)


def durumu_tazele(r: UretimCalistirmasi) -> UretimCalistirmasi:
    """Süreç beklenmedik biçimde bittiyse (durduruldu/çöktü) kaydı düzeltir."""
    if r.durum in ("bekliyor", "suruyor") and r.pid and not calisiyor_mu(r):
        r.durum = "durduruldu" if r.metrikler.get("durdur") else "hata"
        r.bitis = r.bitis or timezone.now()
        r.save(update_fields=["durum", "bitis"])
    return r


def calisan(calisma: Calisma | None = None) -> UretimCalistirmasi | None:
    qs = UretimCalistirmasi.objects.filter(durum__in=["bekliyor", "suruyor"])
    if calisma:
        qs = qs.filter(calisma=calisma)
    for r in qs:
        if calisiyor_mu(durumu_tazele(r)):
            return r
    return None


def komut_onizleme(calisma: Calisma, p: dict, no: int | None = None) -> str:
    from .timetable_disa import dosya_adi
    no = no or (calisma.calistirmalar.count() + 1)
    return (f"fet-cl --inputfile={dosya_adi(calisma)}_hazir.fet\n"
            f"  --outputdir={kok()}/c{calisma.pk}_run{no}_…/p<n>\n"
            f"  --timelimitseconds={p['sure']} --htmllevel={2 if p.get('html') else 0}\n"
            f"  --language=tr" + ("" if p.get("tohum") == "otomatik" else "  --randomseeds…=sabit"))


def uyku_kilidi(komut: list[str], neden: str) -> list[str]:
    """Komutu, bitene kadar bilgisayarın uykuya/boşta beklemeye geçmesini engelleyen systemd-inhibit ile sarar.
    Kilit yalnız işlem sürerken geçerlidir; genel güç ayarlarına dokunulmaz. systemd-inhibit yoksa ya da yetki
    vermiyorsa komut olduğu gibi döner (üretim yine çalışır)."""
    yol = shutil.which("systemd-inhibit")
    if not yol or not getattr(settings, "TIMETABLEKOPRU_UYKU_KILIDI", True):
        return komut
    try:
        ok = subprocess.run([yol, "--what=sleep:idle", "--who=timetablekopru", "--why=deneme", "--mode=block", "true"],
                            capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return [yol, "--what=sleep:idle", "--who=timetablekopru (FET üretimi)", f"--why={neden}", "--mode=block", *komut] \
        if ok else komut


def baslat(calisma: Calisma, parametreler: dict, kaynak: UretimCalistirmasi | None = None) -> UretimCalistirmasi:
    if calisan():
        raise RuntimeError("Bir üretim zaten çalışıyor; bitmesini bekleyin ya da durdurun.")
    p = {**VARSAYILAN, **parametreler}
    p["sure"] = max(10, min(int(p["sure"]), 7200))
    p["paralel"] = max(1, min(int(p["paralel"]), os.cpu_count() or 4, 16))
    no = (calisma.calistirmalar.order_by("-no").values_list("no", flat=True).first() or 0) + 1
    # Rol: nöbet simülasyonu ayrı; kaynak verilirse kilitli ÇATAL (yalnız asıldan); asıl varken kaynaksız üretim
    # sıfırdan ADAY (çatal) olur ve asılı bozmaz; asıl yoksa ASIL olur
    if p.get("nobetsiz"):
        rol = "simulasyon"
    elif kaynak is not None:
        if kaynak.calisma_id != calisma.pk or kaynak.rol != "asil":
            raise RuntimeError("Kilitlerden çatal yalnızca çalışmanın asıl üretiminden oluşturulabilir.")
        rol = "catal"
    else:
        rol = "catal" if calisma.calistirmalar.filter(rol="asil").exists() else "asil"
    dizin = kok() / f"c{calisma.pk}_run{no}_{datetime.now():%Y%m%d_%H%M%S}"
    dizin.mkdir(parents=True)
    r = UretimCalistirmasi.objects.create(calisma=calisma, no=no, parametreler=p, cikti_klasoru=str(dizin), rol=rol,
                                          kaynak_calistirma=kaynak, baslangic=timezone.now(),
                                          kural_kaydi=kural_kaydi.al(calisma))
    komut = uyku_kilidi([sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "timetablekopru_uret", str(r.pk)],
                        f"run_{no} sürüyor; bitince bilgisayar normal güç ayarlarına döner")
    with open(dizin / "uretim.log", "w", encoding="utf-8") as log:
        s = subprocess.Popen(komut, cwd=settings.BASE_DIR, stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUNBUFFERED": "1"},
                             **surec.secenekler())
    r.pid = s.pid
    r.save(update_fields=["pid"])
    return r


def durdur(r: UretimCalistirmasi) -> None:
    r.metrikler = {**r.metrikler, "durdur": True}
    r.save(update_fields=["metrikler"])
    if r.pid and calisiyor_mu(r):
        surec.durdur(r.pid)


def gunluk(r: UretimCalistirmasi, son: int = 60) -> str:
    p = Path(r.cikti_klasoru) / "uretim.log"
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-son:])


def canli_yerlesen(r: UretimCalistirmasi, deneme: str) -> int | None:
    """Süren denemede FET'in şimdiye kadar ulaştığı en çok yerleşen etkinlik sayısı.
    fet-cl bunu çalışırken logs/max_placed_activities.txt'e satır satır yazar ("… 606 ders yerleştirildi")."""
    p = Path(r.cikti_klasoru) / deneme / "logs" / "max_placed_activities.txt"
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400))
            satirlar = [s for s in f.read().decode("utf-8", errors="replace").splitlines() if s.strip()]
    except OSError:
        return None
    for s in reversed(satirlar):
        sayilar = re.findall(r"\d+", s)
        if sayilar and any(k in s for k in ("yerleştirildi", "placed", "ders", "activit")):
            return int(sayilar[-1])
    return None


def anlik_yerlesen(r: UretimCalistirmasi, deneme: str) -> int | None:
    """FET'in şu anda yerleştirmiş durduğu etkinlik sayısı (ileri-geri gezinir); fet-cl --verbose akışından."""
    try:
        return int((Path(r.cikti_klasoru) / deneme / "canli.txt").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def hazir_fet(r: UretimCalistirmasi) -> Path | None:
    d = Path(r.cikti_klasoru)
    return next(iter(sorted(d.glob("*_hazir.fet"))), None) if d.exists() else None


def kaynak_fet(r: UretimCalistirmasi) -> Path | None:
    d = Path(r.cikti_klasoru)
    return next((p for p in sorted(d.glob("*.fet")) if not p.stem.endswith("_hazir")), None) if d.exists() else None


def deneme_xml(r: UretimCalistirmasi, deneme: str) -> Path | None:
    """p<n> denemesinin activities.xml'i (tam çözüm ya da en çok yerleşen)."""
    hazir = hazir_fet(r)
    if not hazir:
        return None
    ad = hazir.stem
    d = Path(r.cikti_klasoru) / deneme / "timetables"
    for alt in (ad, f"{ad}-highest"):
        x = d / alt / f"{ad}_activities.xml"
        if x.exists():
            return x
    return None


def kilitleri_yaz(hazir: Path, kilitler: list[tuple[int, str, str]]) -> int:
    """Hazır .fet'e kilit (ConstraintActivityPreferredStartingTime, %100, kalıcı) ekler."""
    raw = hazir.read_bytes().decode("utf-8-sig")
    agac = ET.ElementTree(ET.fromstring(raw))
    liste = agac.getroot().find("Time_Constraints_List")
    for i, g, h in kilitler:
        k = ET.SubElement(liste, "ConstraintActivityPreferredStartingTime")
        for etiket, deger in (("Weight_Percentage", "100"), ("Activity_Id", str(i)), ("Preferred_Day", g),
                              ("Preferred_Hour", h), ("Permanently_Locked", "true"), ("Active", "true"),
                              ("Comments", "timetablekopru: kilit")):
            ET.SubElement(k, etiket).text = deger
    ET.indent(agac, space="  ")
    agac.write(hazir, encoding="UTF-8", xml_declaration=True)
    return len(kilitler)


def kilitsiz_kopya(hazir: Path, hedef: Path) -> int:
    """Hazır .fet'in 'timetablekopru: kilit' kısıtlarını ayıklayıp hedefe yazar; ayıklanan sayısını döner.
    Çatalın üretim aşamasındaki sabitlemeleri, çıkan programı iyileştirirken (LNS/takas) engel olur:
    iyileştirme yeni konumları ayrıca kilitleyip FET'e doğrulattığından eski kilitle çakışır ('no allowed slot')."""
    agac = ET.ElementTree(ET.fromstring(hazir.read_bytes().decode("utf-8-sig")))
    liste = agac.getroot().find("Time_Constraints_List")
    kilitler = [k for k in liste if (k.findtext("Comments") or "") == "timetablekopru: kilit"]
    for k in kilitler:
        liste.remove(k)
    agac.write(hedef, encoding="UTF-8", xml_declaration=True)
    return len(kilitler)


def kilit_eslestir(kaynak: UretimCalistirmasi, etkinlikler: dict[int, dict]) -> list[tuple[int, str, str]]:
    """Kaynak çalıştırmadaki kilitli hücreleri yeni etkinlik id'lerine eşler (atama + parça no ile)."""
    yeni = {(tuple(v["atamalar"]), v["parca"]): int(i) for i, v in etkinlikler.items()}
    out = []
    for h in kaynak.hucreler.filter(kilitli=True).exclude(gun=""):
        bilgi = (kaynak.metrikler.get("etkinlikler") or {}).get(str(h.etkinlik_id))
        if not bilgi:
            continue
        i = yeni.get((tuple(bilgi["atamalar"]), bilgi["parca"]))
        if i:
            out.append((i, h.gun, h.saat))
    return out


@transaction.atomic
def yedek_dizini(r: UretimCalistirmasi) -> Path:
    return Path(r.cikti_klasoru) / "yedekler"


def yedek_al(r: UretimCalistirmasi, neden: str) -> str | None:
    """Tablonun (iyileştirme/elle değişiklik/kilit içeren) o anki hâlini üretim klasörüne yedekler.
    Değişiklik ya da kilit yoksa yedeklenecek bir şey yoktur (ham deneme zaten dosyada)."""
    h = list(r.hucreler.values("etkinlik_id", "gun", "saat", "derslik", "degisti", "kilitli"))
    if not r.secili_deneme or not any(x["degisti"] or x["kilitli"] for x in h):
        return None
    d = yedek_dizini(r)
    d.mkdir(parents=True, exist_ok=True)
    ad = f"{datetime.now():%Y%m%d_%H%M%S}_{r.secili_deneme}.json"
    (d / ad).write_text(json.dumps({
        "deneme": r.secili_deneme, "neden": neden, "zaman": datetime.now().isoformat(timespec="seconds"),
        "degisen": sum(1 for x in h if x["degisti"]), "kilitli": sum(1 for x in h if x["kilitli"]), "hucreler": h,
    }, ensure_ascii=False), encoding="utf-8")
    return ad


def yedekler(r: UretimCalistirmasi) -> list[dict]:
    out = []
    for p in sorted(yedek_dizini(r).glob("*.json"), reverse=True) if yedek_dizini(r).exists() else []:
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"ad": p.name, "deneme": j.get("deneme", ""), "neden": j.get("neden", ""), "zaman": j.get("zaman", ""),
                    "degisen": j.get("degisen", 0), "kilitli": j.get("kilitli", 0)})
    return out


def yedekten_yukle(r: UretimCalistirmasi, ad: str) -> tuple[str, int]:
    """Yedeği tabloya geri yükler (önce mevcut hâl de yedeklenir, böylece işlem geri alınabilir)."""
    secili = next((y for y in yedekler(r) if y["ad"] == ad), None)   # yalnız listelenen adlar (yol taşmasını önler)
    if not secili:
        raise RuntimeError("Yedek bulunamadı.")
    j = json.loads((yedek_dizini(r) / ad).read_text(encoding="utf-8"))
    yedek_al(r, f"{ad} yedeği yüklenmeden önce")
    ice_al(r, j["deneme"], yedekle=False)
    durum = {x["etkinlik_id"]: x for x in j["hucreler"]}
    for h in r.hucreler.all():
        x = durum.get(h.etkinlik_id)
        if x:
            h.gun, h.saat, h.derslik, h.degisti, h.kilitli = x["gun"], x["saat"], x["derslik"], x["degisti"], x["kilitli"]
            h.save(update_fields=["gun", "saat", "derslik", "degisti", "kilitli"])
    return j["deneme"], j.get("degisen", 0)


def ice_al(r: UretimCalistirmasi, deneme: str, yedekle: bool = True) -> int:
    """Seçilen denemenin yerleşimini ProgramHucresi kayıtlarına yazar (öncekiler silinir; iyileştirme/kilit içeren
    mevcut tablo önce yedeklenir)."""
    xml = deneme_xml(r, deneme)
    hazir = hazir_fet(r)
    if not xml or not hazir:
        raise RuntimeError("Denemenin sonuç dosyası bulunamadı.")
    veri = oku(hazir)
    yer = yerlesim_oku(xml)
    etk = {int(k): v for k, v in json.loads((Path(r.cikti_klasoru) / "etkinlikler.json").read_text(encoding="utf-8")).items()}
    if yedekle:
        yedek_al(r, f"{deneme} içe alınmadan önce")
    r.hucreler.all().delete()
    r.oneriler.all().delete()
    gecerli = set(r.calisma.atamalar.values_list("id", flat=True))
    hucreler = []
    for e in veri.aktif_etkinlikler:
        g, h, odalar = yer.get(e.id, ("", "", []))
        b = etk.get(e.id, {})
        hucreler.append(ProgramHucresi(
            calistirma=r, etkinlik_id=e.id, atama_id=next((a for a in b.get("atamalar") or [] if a in gecerli), None), parca=b.get("parca", 0),
            ogretmenler=" + ".join(e.ogretmenler), sube=",".join(e.ogrenciler), ders=e.ders, gun=g, saat=h,
            sure=e.sure, derslik=",".join(odalar)))
    ProgramHucresi.objects.bulk_create(hucreler)
    r.secili_deneme = deneme
    r.metrikler = {**r.metrikler, "etkinlikler": {str(k): v for k, v in etk.items()}}
    r.save(update_fields=["secili_deneme", "metrikler"])
    return len(hucreler)


def onerilen_deneme(denemeler: dict) -> str:
    """Biten denemeler arasında ham ölçütlere göre en iyisi (boş: ayırt edilemiyor ya da tek aday var).

    Sıra: zorunlu ihlal, nöbet uygun olmayan gün sayısı, yumuşak ihlal, 4+ boşluklu öğretmen, toplam boşluk (hepsi az
    olan iyi). Ham ölçüt iyileştirme sonrası sonucun garantisi değildir; yalnız kaynak ve zaman harcamadan önce elemek
    içindir. Birinci sıra başkasıyla eşitse öneri yapılmaz."""
    def anahtar(d):
        return (d.get("zorunlu") or 0, (d.get("nobet_gun") or 0) - (d.get("nobet_uygun") or 0),
                d.get("yumusak") or 0, d.get("bosluk4") or 0, d.get("bosluk") or 0)
    adaylar = {ad: d for ad, d in denemeler.items() if d.get("durum") == "bitti" and d.get("yerlesen") == d.get("toplam")}
    if len(adaylar) < 2:
        return ""
    sirali = sorted(adaylar.items(), key=lambda x: anahtar(x[1]))
    return sirali[0][0] if anahtar(sirali[0][1]) != anahtar(sirali[1][1]) else ""
