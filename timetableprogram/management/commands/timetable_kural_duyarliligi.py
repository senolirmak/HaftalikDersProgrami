"""Kural duyarlılık analizi: her kural tek tek gevşetilerek (CP-SAT) tavanı aşan öğretmenlerin neden inemediği ölçülür.

Sonuçlar yalnız tanılamadır; gevşetilen kuralı ihlal eden çözümler programa uygulanmaz."""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.cpsat import KURALLAR, kural_duyarliligi
from timetableprogram.timetable.dogrulama import yerlesim_oku
from timetableprogram.timetable.iyilestir import TAVAN
from timetableprogram.timetable.ogle import ogle_ayari
from timetableprogram.timetable.olcut import nobet_parametreleri
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = "Her kuralı tek tek gevşeterek tavanı aşan pencerelerin hangi kurala takıldığını CP-SAT ile ölçer (tanılama)."

    def add_arguments(self, parser):
        parser.add_argument("is_dizini", help="*_hazir.fet, kurallar.json, NobetciListesi.xlsx içeren iş dizini")
        parser.add_argument("kaynak_xml", help="Başlangıç yerleşimi (activities.xml ya da yerleşim sözlüğü içeren .pkl)")
        parser.add_argument("--tavan", type=int, default=TAVAN)
        parser.add_argument("--sure", type=float, default=180, help="Her çözümün süre sınırı (sn)")
        parser.add_argument("--sinif", type=int, default=14, help="Komşuluktaki sınıf sayısı")
        parser.add_argument("--paralel", type=int, default=4, help="Aynı anda çözülen senaryo sayısı")
        parser.add_argument("--kurallar", default="", help=f"Virgülle; boşsa hepsi: {', '.join(KURALLAR)}")
        parser.add_argument("--tohum", type=int, default=1)
        parser.add_argument("--cikti", default="", help="Sonuç JSON dosyası (isteğe bağlı)")

    def handle(self, *args, **o):
        is_ = Path(o["is_dizini"]).resolve()
        yap = json.loads((is_ / "kurallar.json").read_text(encoding="utf-8"))
        oa = ogle_ayari(yap)
        hazir = next(iter(sorted(is_.glob("*_hazir.fet"))), None)
        if not hazir:
            raise CommandError(f"{is_} içinde *_hazir.fet yok.")
        veri = oku(hazir)
        nargs = nobet_parametreleri(yap, is_)
        kurallar = [x.strip() for x in o["kurallar"].split(",") if x.strip()] or None
        for k in kurallar or ():
            if k not in KURALLAR:
                raise CommandError(f"Bilinmeyen kural: {k}")
        self.stdout.write(f"Kural duyarlılığı: tavan {o['tavan']}, {o['sinif']} sınıf, {o['sure']:g} sn, paralel {o['paralel']}")
        yer0 = (__import__("pickle").loads(Path(o["kaynak_xml"]).read_bytes()) if o["kaynak_xml"].endswith(".pkl")
                else yerlesim_oku(o["kaynak_xml"]))
        sonuc = kural_duyarliligi(veri, yer0, nargs[0], *nargs[1:], tavan=o["tavan"], sure=o["sure"],
                                  sinif_sayisi=o["sinif"], paralel=o["paralel"], kurallar=kurallar, tohum=o["tohum"],
                                  ogle_sonra=oa["sonra"] if oa else None, ilerleme=lambda m: self.stdout.write("  " + m))
        if not sonuc:
            raise CommandError("Tavanı aşan öğretmen yok ya da komşuluk seçilemedi.")
        taban = sonuc[0]
        self.stdout.write(f"\nKomşuluk ({len(taban['siniflar'])} sınıf): {', '.join(taban['siniflar'])}")
        self.stdout.write("Tavanı aşan öğretmenler (başlangıç): " + ", ".join(f"{t} {n}" for t, n in taban["asan_ogretmenler"].items()))
        self.stdout.write("\nKural gevşetilince tavan fazlası (taban %s):" % taban["asan"])
        for s in sorted(sonuc[1:], key=lambda x: (x["asan"] if x["asan"] is not None else 99, x["pencere"] or 999)):
            fark = "" if s["asan"] is None or taban["asan"] is None else f"{s['asan'] - taban['asan']:+d}"
            self.stdout.write(f"  {s['kural']:<16} fazla {s['asan']} ({fark})  pencere {s['pencere']}  4+ {s['t4']}  "
                              f"[{s['durum'][:3]}]  {s['ad']}")
        if o["cikti"]:
            Path(o["cikti"]).write_text(json.dumps(sonuc, ensure_ascii=False, indent=1), encoding="utf-8")
