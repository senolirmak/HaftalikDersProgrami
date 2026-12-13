"""timetablekopru üretim işi: dışa aktar → hazırla → (kilitler) → paralel fet-cl → ölç. Arayüzden başlatılır."""

from __future__ import annotations

import random
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from timetablekopru.models import UretimCalistirmasi
from timetablekopru.services import uretim
from timetablekopru.services.timetable_disa import disa_aktar, dosya_adi
from timetablekopru.services.olcum import olc
from timetableprogram.timetable.calistirici import calistir
from timetableprogram.timetable.dogrulama import yerlesim_oku
from timetableprogram.timetable.hazirla import YapilandirmaHatasi, hazirla
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = "timetablekopru üretim çalıştırmasını yürütür (arayüz başlatır)."

    def add_arguments(self, parser):
        parser.add_argument("id", type=int)

    def yaz(self, metin: str) -> None:
        self.stdout.write(f"[{time.strftime('%H:%M:%S')}] {metin}")
        self.stdout.flush()

    def handle(self, *args, **o):
        r = UretimCalistirmasi.objects.select_related("calisma", "kaynak_calistirma").get(pk=o["id"])
        try:
            self.yurut(r)
        except Exception as e:   # her hata günlüğe ve kayda düşsün
            self.yaz(f"HATA: {e}")
            self.stdout.write(traceback.format_exc())
            r.refresh_from_db()
            r.durum = "hata"
            r.metrikler = {**r.metrikler, "hata": str(e)}
            r.bitis = timezone.now()
            r.save()

    def paketten_hazirla(self, r, paket: Path, dizin: Path):
        """Çözümün kendi ayar paketiyle (kullanılan .fet, kurallar.json, nöbet listesi, etkinlikler.json) üretim:
        veritabanındaki güncel kısıtlar/ayarlar KULLANILMAZ. Kaynak çalıştırmadan kalma kilitler ayıklanır."""
        import json
        import shutil
        import xml.etree.ElementTree as ET
        from types import SimpleNamespace

        fet = next(iter(sorted(paket.glob("*_kullanilan.fet"))), None)
        if not fet or not (paket / "kurallar.json").exists():
            raise RuntimeError(f"{paket.name}: ayar paketi eksik (kullanılan .fet ya da kurallar.json yok).")
        for ad in ("kurallar.json", "NobetciListesi.xlsx", "etkinlikler.json"):
            if (paket / ad).exists():
                shutil.copy2(paket / ad, dizin / ad)
        hedef = dizin / fet.name.replace("_kullanilan", "")
        agac = ET.ElementTree(ET.fromstring(fet.read_bytes().decode("utf-8-sig")))
        liste = agac.getroot().find("Time_Constraints_List")
        kilitler = [k for k in liste if (k.findtext("Comments") or "") == "timetablekopru: kilit"]
        for k in kilitler:
            liste.remove(k)
        agac.write(hedef, encoding="UTF-8", xml_declaration=True)
        self.yaz(f"'{paket.name}' çözümünün kendi ayarlarıyla üretiliyor (veritabanı ayarları kullanılmıyor"
                 + (f"; {len(kilitler)} eski kilit ayıklandı" if kilitler else "") + ").")
        etk = {int(i): v for i, v in json.loads((dizin / "etkinlikler.json").read_text(encoding="utf-8")).items()}
        d = SimpleNamespace(etkinlikler=etk, kurallar=dizin / "kurallar.json", fet=hedef, uyarilar=[])
        h = SimpleNamespace(hedef=hedef, hatalar=[], uyarilar=[])
        return d, h, {"hatalar": [], "uyarilar": [f"Ayar paketi: {paket.name}"], "tekil_cift": 0, "paket": paket.name}

    def hazirla_db(self, r, p, dizin: Path):
        self.yaz(f"run_{r.no}: '{r.calisma}' dışa aktarılıyor…")
        d = disa_aktar(r.calisma, dizin, dosya_adi(r.calisma))
        for u in d.uyarilar:
            self.yaz(f"UYARI: {u}")
        self.yaz(f"{len(d.etkinlikler)} etkinlik yazıldı: {d.fet.name}")
        if p.get("nobetsiz"):
            # Nöbet simülasyonu: nöbet kuralları olmadan üret; öğretmenlerin doğal günlük ders yoğunluğu ölçülür
            import json
            yap = json.loads(d.kurallar.read_text(encoding="utf-8"))
            if yap.pop("nobet", None) is not None:
                d.kurallar.write_text(json.dumps(yap, ensure_ascii=False, indent=1), encoding="utf-8")
            self.yaz("Nöbet simülasyonu: nöbet kuralları uygulanmadan üretilecek.")

        self.yaz("Hazırlanıyor (nöbet, Cuma namazı, günlük yük, boşluk)…")
        try:
            h = hazirla(d.kurallar, hedef=dizin / f"{d.fet.stem}_hazir.fet")
        except YapilandirmaHatasi as e:
            raise RuntimeError(f"Hazırlama hatası: {e}") from None
        for satir in h.rapor.satirlar if hasattr(h.rapor, "satirlar") else []:
            self.stdout.write("    " + satir)
        for u in h.uyarilar[:20]:
            self.yaz(f"UYARI: {u}")
        hazir_bilgi = {"hatalar": h.hatalar[:30], "uyarilar": h.uyarilar[:30],
                       # tekil.takilma_gecmisi yalnız eşleştirmesiz üretimleri sayar
                       "tekil_cift": r.calisma.kisitlar.filter(tur="tekil_ardisik", aktif=True).count()}
        if h.hatalar:
            for x in h.hatalar[:20]:
                self.yaz(f"ÖN KONTROL HATASI: {x}")
            if not p.get("hatalara_ragmen"):
                r.metrikler = {**r.metrikler, "hazirlama": hazir_bilgi}
                r.durum, r.bitis = "hata", timezone.now()
                r.save()
                self.yaz("Hazırlama hataları nedeniyle fet-cl çalıştırılmadı.")
                return None, None, None
        return d, h, hazir_bilgi

    def yurut(self, r: UretimCalistirmasi) -> None:
        p = r.parametreler
        dizin = Path(r.cikti_klasoru)
        r.durum = "suruyor"
        r.save(update_fields=["durum"])
        if p.get("paket"):
            d, h, hazir_bilgi = self.paketten_hazirla(r, Path(p["paket"]), dizin)
        else:
            d, h, hazir_bilgi = self.hazirla_db(r, p, dizin)
            if h is None:
                return
        if r.kaynak_calistirma:
            kilitler = uretim.kilit_eslestir(r.kaynak_calistirma, d.etkinlikler)
            n = uretim.kilitleri_yaz(h.hedef, kilitler)
            self.yaz(f"run_{r.kaynak_calistirma.no} kilitlerinden {n} etkinlik sabitlendi.")
        veri = oku(h.hedef)
        toplam = len(veri.aktif_etkinlikler)
        n = int(p["paralel"])
        denemeler = {f"p{i}": {"ad": f"p{i}", "durum": "suruyor", "yerlesen": 0, "toplam": toplam}
                     for i in range(1, n + 1)}
        r.metrikler = {**r.metrikler, "hazirlama": hazir_bilgi, "denemeler": denemeler, "toplam": toplam,
                       "timetable_baslangic": time.time()}
        r.save(update_fields=["metrikler"])
        self.yaz(f"fet-cl başlatılıyor: {n} deneme × {p['sure']} sn ({toplam} etkinlik)")
        sabit = random.Random(p.get("tohum_degeri", 20261124)) if p.get("tohum") == "sabit" else random.Random()
        tohumlar = {f"p{i}": tuple(sabit.randint(1, 4_000_000_000) for _ in range(6)) for i in range(1, n + 1)}

        def bir(ad):
            return ad, calistir(h.hedef, sure_siniri=int(p["sure"]), cikti_dizini=dizin / ad,
                                html=bool(p.get("html")), tohum=tohumlar[ad],
                                ilerleme_dosyasi=dizin / ad / "canli.txt")

        with ThreadPoolExecutor(n) as ex:
            for f in as_completed([ex.submit(bir, ad) for ad in denemeler]):
                ad, s = f.result()
                close_old_connections()
                bilgi = {"ad": ad, "durum": "bitti" if s.basarili else "takildi", "timetable_durum": s.durum,
                         "yerlesen": s.yerlesen_sayisi, "toplam": toplam, "sure_sn": round(s.sure_sn)}
                if s.basarili:
                    xml = uretim.deneme_xml(r, ad)
                    m = olc(veri, yerlesim_oku(xml), d.kurallar)
                    bilgi.update({k: m.get(k) for k in ("bosluk", "bosluk4", "yumusak", "zorunlu", "nobet_uygun",
                                                         "nobet_gun", "ogle")})
                    self.yaz(f"[{ad}] Program oluşturuldu ({s.sure_sn:.0f} sn): boşluk {m['bosluk']}, "
                             f"yumuşak ihlal {m['yumusak']}"
                             + (f", nöbet {m['nobet_uygun']}/{m['nobet_gun']} gün" if 'nobet_gun' in m else ""))
                else:
                    yerlesmeyen = [veri.etkinlik(i) for i, y in s.yerlesimler.items() if not y.gun]
                    yerlesmeyen = [e for e in yerlesmeyen if e]
                    sayac = Counter(t for e in yerlesmeyen for t in e.ogretmenler)
                    bilgi["yerlesmeyen"] = [e.kisa() for e in yerlesmeyen[:8]]
                    bilgi["neden"] = ", ".join(f"{t} ({k})" for t, k in sayac.most_common(4))
                    self.yaz(f"[{ad}] {s.durum}: {s.yerlesen_sayisi}/{toplam} yerleşti")
                    for e in yerlesmeyen[:3]:
                        self.yaz(f"[{ad}] Yerleştirilemeyen etkinlik: {e.kisa()}")
                    if bilgi["neden"]:
                        self.yaz(f"[{ad}] Olası neden (en çok geçen öğretmen): {bilgi['neden']}")
                    zor = (s.zor_etkinlikler_metni or "").strip().splitlines()
                    if zor:
                        self.yaz(f"[{ad}] FET: {' '.join(x.strip() for x in zor[:8])[:600]}")
                r.refresh_from_db(fields=["metrikler"])
                r.metrikler["denemeler"][ad] = bilgi
                r.save(update_fields=["metrikler"])
        r.refresh_from_db()
        basarili = [x for x in r.metrikler["denemeler"].values() if x["durum"] == "bitti"]
        r.durum = "bitti" if basarili else "takildi"
        r.bitis = timezone.now()
        r.save(update_fields=["durum", "bitis"])
        self.yaz(f"Bitti: {len(basarili)}/{n} deneme tam çözüm üretti.")
