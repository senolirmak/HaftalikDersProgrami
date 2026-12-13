"""
Kabul edilmiş (ya da bekleyen) bir çözümü iyileştirir ve sonucu FET'e kilitli doğrulatarak yeni çözüm üretir.

İş dizininde (timetablekopru İyileştirmeler ekranı hazırlar) şunlar bulunur: kurallar.json, nöbet listesi, <ad>_hazir.fet (çözümün
FET girdisi). Amaç:
  denge : öğretmenlerin günlük ders yükü dengesi (en yoğun − en hafif gün farkı, 7-8 saatlik günler)
  pencere: öğretmenlerin toplam penceresi (gün içi boş saat)
  ogle  : öğle arasına bitişik pencereler (+ denge); kurallar.json genel.ogle_arasi gerekir
  tumu  : pencere + öğle penceresi (ayarlıysa) + denge + 7-8 saatlik günler (önerilen)
  asamali: sırayla tek saatlik gün → nöbet günü hariç denge → öğle öncesi pencere → toplam pencere;
          her adım öncekilerin kazanımını korur (timetable/asamali.py). --asamalar ile adım seçilir,
          --adim adım başınadır. Rapor is dizinine asamalar.json olarak yazılır.
Ağırlıklar --pencere-agirlik, --denge-agirlik, --uzun-agirlik, --ogle-agirlik ile değiştirilebilir.
Yöntem:
  takas : aynı sınıfın aynı süreli iki dersinin yerini değiştiren benzetimli tavlama (hızlı, birkaç dakika)
  lns   : birkaç sınıfın tüm dersleri serbest bırakılıp FET'e yeniden yerleştirilir, daha iyi olan alınır;
          ardından takas (daha büyük değişiklikler; tur × alt süre kadar sürer)
Tüm zorunlu kurallar korunur; sonuç önce dogrulama.denetle, sonra fet-cl'e tümüyle kilitli verilerek doğrulanır.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from timetableprogram.timetable.asamali import ASAMALAR, SIRA, VARSAYILAN, asamali_iyilestir
from timetableprogram.timetable.calistirici import calistir
from timetableprogram.timetable.dogrulama import yerlesim_oku
from timetableprogram.timetable.iyilestir import AMACLAR, TAVAN, _Durum, amac_agirliklari, iyilestir
from timetableprogram.timetable.lns import _alt_problem_yaz, _puan_yaz, lns

# LNS komşuluk boyutu aralığı (serbest bırakılan sınıf sayısı); aralık genişse takılınca büyür, iyileşince küçülür
AGRESIFLIK = {"dengeli": (4, 4), "ince": (2, 3), "agresif": (5, 6), "uyarlamali": (2, 5)}
from timetableprogram.timetable.olcut import ADLAR, nobet_parametreleri, olc
from timetableprogram.timetable.ogle import ogle_ayari
from timetableprogram.timetable.veri import oku


class Command(BaseCommand):
    help = "Bir çözümü (denge / öğle penceresi) iyileştirir ve FET'e kilitli doğrulatıp yeni çözüm üretir."

    def add_arguments(self, parser):
        parser.add_argument("is_dizini")
        parser.add_argument("kaynak_xml", help="Kaynak çözümün *_activities.xml dosyası")
        parser.add_argument("--amac", choices=list(AMACLAR) + ["asamali"], default="denge")
        parser.add_argument("--asamalar", default=",".join(VARSAYILAN),
                            help="asamali: çalışacak adımlar, virgülle (" + ", ".join(SIRA) + "); sıra sabittir; varsayılan: " + ", ".join(VARSAYILAN))
        parser.add_argument("--pencere-agirlik", type=float, help="Pencere (boş saat) başına ceza")
        parser.add_argument("--denge-agirlik", type=float, help="(En yoğun − en hafif gün) başına ceza")
        parser.add_argument("--uzun-agirlik", type=float, help="7-8 saatlik gün başına ceza")
        parser.add_argument("--ogle-agirlik", type=float, help="Öğle penceresi başına ceza (varsayılan: kurallardaki)")
        parser.add_argument("--yontem", choices=["takas", "lns", "cpsat"], default="takas",
                            help="cpsat: aşamalı akışın tavan adımında komşulukları FET yerine CP-SAT ile eniyiler (OR-Tools); "
                                 "pencere/tavan ölçütleri nöbet günü hariç sayılır")
        parser.add_argument("--lns-adimlar", default="",
                            help="asamali + lns: LNS'in çalışacağı adımlar, virgülle; boşsa her adımda (önerilen akış: tavan)")
        parser.add_argument("--odak", action="append", default=[], metavar="ÖĞRETMEN",
                            help="Yalnız bu öğretmenin pencerelerini azalt (birden çok kez verilebilir; LNS gerekir, "
                                 "takas atlanır, başkalarının pencereleri artmaz)")
        parser.add_argument("--adim", type=int, default=2000000, help="Takas adımı")
        parser.add_argument("--sicaklik", type=float, help="Tavlama sıcaklığı (varsayılan: takas 500, asamali 10)")
        parser.add_argument("--tur", type=int, default=10, help="LNS tur sayısı")
        parser.add_argument("--paralel", type=int, default=12, help="LNS: tur başına paralel FET denemesi")
        parser.add_argument("--agresiflik", choices=list(AGRESIFLIK), default="dengeli",
                            help="LNS komşuluk boyutu (serbest bırakılan sınıf sayısı): " +
                                 ", ".join(f"{k} {v[0]}–{v[1]}" for k, v in AGRESIFLIK.items()))
        parser.add_argument("--sinif-araligi", default="", metavar="EN_AZ,EN_ÇOK",
                            help="LNS: komşuluk boyutu aralığını elle ver (örn. 2,8); verilirse --agresiflik'i geçersiz kılar")
        parser.add_argument("--cesitli-tetik", type=int, default=3,
                            help="LNS: art arda bu kadar tur iyileşme gelmezse çeşitli küme seçimi devreye girer (0=kapalı)")
        parser.add_argument("--komsuluk", choices=["dengeli", "hedefli"], default="dengeli",
                            help="LNS sınıf seçimi: dengeli (varsayılan) ya da hedefli (tavanı aşan öğretmenlerin sınıflarına ağırlık)")
        parser.add_argument("--nobet-gunu-haric", action="store_true",
                            help="Aşamalı: pencere/tavan ölçütleri öğretmenin nöbet günü boşluklarını saymasın "
                                 "(varsayılan: sayar). Zorunlu kurallar ve FET boşluk sınırları değişmez")
        parser.add_argument("--pencere-artmasin", action="store_true",
                            help="Odaklı LNS: serbest bırakılan derslerin öğretmenlerinin FET boşluğu mevcut değerden artmasın "
                                 "(odak dışı öğretmenlerin penceresi artıp puanı bozmasın); varsayılan kapalı")
        parser.add_argument("--pencere-pay", type=int, default=0,
                            help="--pencere-artmasin ile: öğretmen başına izin verilen ek boşluk (0=hiç artmasın, 1=en çok 1 artabilir)")
        parser.add_argument("--cok-baslangic", type=int, default=1,
                            help="LNS: >1 ise aynı başlangıçtan bu kadar bağımsız kısa keşif (farklı tohum) yapılır, en iyisinden "
                                 "kalan turlarla devam edilir (tohum gürültüsünü azaltır; toplam tur --tur'u aşmaz)")
        parser.add_argument("--kesif-tur", type=int, default=2, help="--cok-baslangic: her keşfin tur sayısı")
        parser.add_argument("--tavan", type=int, default=TAVAN,
                            help=f"Aşamalı: 'tavan' adımında öğretmen başına izin verilen haftalık pencere (varsayılan {TAVAN}); "
                                 "daha yüksek tavan, az pencereli öğretmenleri cezasız bırakır ve emeği tavanı aşanlara yöneltir")
        parser.add_argument("--alt-sure", type=int, default=60, help="LNS: alt problem FET süresi (sn)")
        parser.add_argument("--tohum", type=int, default=1)
        parser.add_argument("--sure", type=int, default=300, help="Kilitli FET doğrulamasının süre sınırı (sn)")

    @staticmethod
    def _aralik(o) -> tuple[int, int]:
        """LNS komşuluk boyutu aralığı: --sinif-araligi verildiyse o, yoksa --agresiflik ön ayarı."""
        if not o.get("sinif_araligi"):
            return AGRESIFLIK[o["agresiflik"]]
        try:
            a, b = (int(x) for x in o["sinif_araligi"].split(","))
        except ValueError:
            raise CommandError("--sinif-araligi 'en_az,en_çok' biçiminde olmalı (örn. 2,8).")
        if not 1 <= a <= b <= 12:
            raise CommandError("--sinif-araligi: 1 ≤ en_az ≤ en_çok ≤ 12 olmalı.")
        return a, b

    def handle(self, *args, **o):
        is_ = Path(o["is_dizini"]).resolve()
        yap = json.loads((is_ / "kurallar.json").read_text(encoding="utf-8"))
        oa = ogle_ayari(yap)
        if o["amac"] == "asamali":
            if o["yontem"] == "cpsat" and not o["nobet_gunu_haric"]:
                o["nobet_gunu_haric"] = True      # CP-SAT amacı nöbet günü boşluklarını saymaz; ölçüler de aynı tanımla
                self.stdout.write("CP-SAT: pencere/tavan ölçütleri nöbet günü boşluklarını saymaz (--nobet-gunu-haric açıldı).")
            return self._asamali(is_, yap, oa, o)
        ogle_kip = AMACLAR[o["amac"]][3]
        if ogle_kip == "gerekli" and not oa:
            raise CommandError("Öğle penceresi amacı için kurallar.json'da genel.ogle_arasi gerekli.")
        hazir = next(iter(sorted(is_.glob("*_hazir.fet"))), None)
        if not hazir:
            raise CommandError(f"{is_} içinde *_hazir.fet yok.")
        veri = oku(hazir)
        nargs = nobet_parametreleri(yap, is_)
        ogle_sonra = oa["sonra"] if oa else None
        w = amac_agirliklari(o["amac"], {"pencere": o["pencere_agirlik"], "denge": o["denge_agirlik"],
                                         "uzun": o["uzun_agirlik"]})
        ceza = {"agirlik": w}
        if ogle_kip and oa:
            ceza.update(ogle_sonra=ogle_sonra, ogle_agirlik=o["ogle_agirlik"] or oa["agirlik"])

        odak = set(o["odak"])
        if odak:
            bilinmeyen = sorted(odak - set(veri.ogretmenler))
            if bilinmeyen:
                raise CommandError("Odak öğretmen bulunamadı: " + ", ".join(bilinmeyen))
            o["yontem"] = "lns"
        yer = yer0 = yerlesim_oku(o["kaynak_xml"])
        once = olc(veri, yer, nargs, ogle_sonra)
        p0 = _Durum(veri, yer, *nargs, **ceza).toplam()
        self.stdout.write(f"Amaç: {AMACLAR[o['amac']][0]}  ·  yöntem: {o['yontem']}  ·  ağırlıklar: "
                          + ", ".join(f"{k} {v:g}" for k, v in w.items())
                          + (f", öğle {ceza['ogle_agirlik']:g}" if "ogle_agirlik" in ceza else "")
                          + (f"  ·  öğle arası {ogle_sonra}. ile {ogle_sonra + 1}. ders arası" if ogle_sonra else ""))
        self.stdout.write(f"Hedef: {AMACLAR[o['amac']][1]}")
        self.stdout.write(f"Başlangıç puanı {p0:,.1f}; ölçütler: " + ", ".join(f"{ADLAR[k]} {v}" for k, v in once.sozluk().items()
                                                                              if v is not None))
        if once.zorunlu:
            self.stdout.write(f"UYARI: kaynak çözüm bu kurallarla {once.zorunlu} zorunlu ihlal içeriyor; "
                              "iyileştirme bunları da gidermeye çalışır.")

        if o["yontem"] == "lns":
            self.stdout.write(f"\nLNS: {o['tur']} tur × {o['paralel']} paralel FET ({o['alt_sure']} sn)...")
            r = lns(veri, hazir, yer, nargs[0], is_ / "lns_calisma", *nargs[1:], tur=o["tur"], paralel=o["paralel"],
                    sure=o["alt_sure"], tohum=o["tohum"], ilerleme=lambda m: self.stdout.write("  " + m),
                    sinif_araligi=self._aralik(o), cesitli_tetik=o["cesitli_tetik"], odak=odak or None,
                    pencere_artmasin=o["pencere_artmasin"], pencere_pay=o["pencere_pay"], **ceza)
            yer = r.yer
            self.stdout.write(f"LNS: puan {r.baslangic:,.1f} → {r.bitis:,.1f}")

        def ilerleme(n, puan, en_iyi):
            if n % 200000 == 0:
                self.stdout.write(f"  adım {n:>8}: puan {puan:,.1f}  en iyi {en_iyi:,.1f}")

        if odak:   # odaklı çalışmada genel takas atlanır: başka öğretmenlerin programına dokunulmaz
            yeni = yer
        else:
            self.stdout.write(f"\nTakas: {o['adim']} adım...")
            s = iyilestir(veri, yer, *nargs, adim=o["adim"], sicaklik=o["sicaklik"] or 500.0, tohum=o["tohum"],
                          ilerleme=ilerleme, **ceza)
            yeni = s.yer
        sonra = olc(veri, yeni, nargs, ogle_sonra)
        p1 = _Durum(veri, yeni, *nargs, **ceza).toplam()

        self.stdout.write(f"\n{'Ölçüt':30} {'önce':>8} {'sonra':>8}")
        for k, v in once.sozluk().items():
            if v is not None:
                self.stdout.write(f"{ADLAR[k]:30} {v:>8} {getattr(sonra, k):>8}")
        ozet = [f"puan {p0:,.0f} → {p1:,.0f}"]
        ozet.append(f"toplam pencere {once.pencere} → {sonra.pencere}")
        if "ogle_sonra" in ceza:
            ozet.insert(0, f"öğle penceresi {once.ogle} → {sonra.ogle}")
        ozet.append(f"dağılım farkı {once.dagilim_farki} → {sonra.dagilim_farki}")
        ozet.append(f"7-8 saatlik gün {once.uzun_gun} → {sonra.uzun_gun}")
        self.stdout.write("Özet: " + "; ".join(ozet))

        if sonra.zorunlu:
            raise CommandError(f"İyileştirilmiş yerleşim {sonra.zorunlu} zorunlu kuralı ihlal ediyor; kaydedilmedi.")
        if odak:
            d0, d1 = _Durum(veri, yer0, *nargs, **ceza), _Durum(veri, yeni, *nargs, **ceza)
            a0, a1 = (sum(d.pencere_sayisi(t) for t in odak if t in d.ogr) for d in (d0, d1))
            for t in sorted(odak):
                self.stdout.write(f"  {t}: {d0.pencere_sayisi(t) if t in d0.ogr else 0} → {d1.pencere_sayisi(t) if t in d1.ogr else 0} pencere")
            self.stdout.write(f"Odak öğretmen pencereleri (nöbet günü hariç): {a0} → {a1}")
            ozet.insert(0, f"odak pencere {a0} → {a1}")
            iyilesme_yok = a1 >= a0
        else:
            iyilesme_yok = p1 >= p0 - 1e-6
        if iyilesme_yok and not once.zorunlu:
            self.stdout.write("İyileşme yok; yeni çözüm üretilmedi.")
            self.stdout.write(f"Durum: degismedi  |  {len(yer)}/{len(veri.aktif_etkinlikler)} etkinlik yerleşti")
            return

        self._kilitli_dogrula(is_, hazir, veri, yeni, o["sure"])

    def _kilitli_dogrula(self, is_, hazir, veri, yeni, sure):
        ad = hazir.stem.removesuffix("_hazir") + "_cozum"
        kilitli = is_ / "kilitli" / f"{ad}.fet"
        _alt_problem_yaz(hazir, yeni, set(), kilitli)
        self.stdout.write(f"\nFET kilitli doğrulama ({kilitli.name}, en fazla {sure} sn)...")
        r = calistir(kilitli, sure_siniri=sure, cikti_dizini=is_ / "cozum", html=True)
        self.stdout.write(f"Durum: {r.durum}  |  {r.yerlesen_sayisi}/{len(veri.aktif_etkinlikler)} etkinlik yerleşti")
        if not r.basarili:
            raise CommandError("FET kilitli yerleşimi kabul etmedi (bir kural ihlali olabilir); çözüm üretilmedi.")
        self.stdout.write(self.style.SUCCESS(f"Yeni çözüm: {r.sonuc_dizini}"))

    def _asamali(self, is_, yap, oa, o):
        hazir = next(iter(sorted(is_.glob("*_hazir.fet"))), None)
        if not hazir:
            raise CommandError(f"{is_} içinde *_hazir.fet yok.")
        secili = [x.strip() for x in o["asamalar"].split(",") if x.strip()]
        bilinmeyen = [x for x in secili if x not in ASAMALAR]
        if bilinmeyen or not secili:
            raise CommandError(f"Bilinmeyen adım: {bilinmeyen or '(boş)'}; geçerli: {', '.join(SIRA)}")
        veri = oku(hazir)
        nargs = nobet_parametreleri(yap, is_)
        ogle_sonra = oa["sonra"] if oa else None
        yer = yerlesim_oku(o["kaynak_xml"])
        once = olc(veri, yer, nargs, ogle_sonra)
        if once.zorunlu:
            raise CommandError(f"Kaynak program {once.zorunlu} zorunlu ihlal içeriyor; aşamalı iyileştirme geçerli bir "
                               "programdan başlar. Önce ihlalleri giderin.")
        self.stdout.write("Amaç: Aşamalı iyileştirme  ·  yöntem: " + o["yontem"] + f"  ·  adım başına {o['adim']} takas")
        self.stdout.write("Sıra: " + " → ".join(ASAMALAR[m][0] for m in SIRA if m in secili))
        lns_fn = None
        if o["yontem"] == "cpsat":
            from timetableprogram.timetable.cpsat import cpsat_lns
            lns_adimlar = {x.strip() for x in o["lns_adimlar"].split(",") if x.strip()} or {"tavan"}
            aralik = self._aralik(o) if o["sinif_araligi"] else (8, 16)

            def lns_fn(y, seviye):
                adim_kodu = next((m for m in SIRA if seviye.get(m) == 1), None)
                if adim_kodu not in lns_adimlar:
                    return y
                self.stdout.write(f"  CP-SAT: {o['tur']} tur × {o['paralel']} paralel komşuluk ({o['alt_sure']} sn, "
                                  f"{aralik[0]}–{aralik[1]} sınıf, tavan {o['tavan']})")
                return cpsat_lns(veri, y, nargs[0], *nargs[1:], tur=o["tur"], paralel=o["paralel"], sure=o["alt_sure"],
                                 tohum=o["tohum"], tavan=o["tavan"], sinif_araligi=aralik, ogle_sonra=ogle_sonra,
                                 ilerleme=lambda m: self.stdout.write("    " + m)).yer
        elif o["yontem"] == "lns":
            lns_adimlar = {x.strip() for x in o["lns_adimlar"].split(",") if x.strip()}

            def lns_fn(y, seviye):
                adim_kodu = next((m for m in SIRA if seviye.get(m) == 1), None)
                if lns_adimlar and adim_kodu not in lns_adimlar:
                    return y     # bu adımda yalnız takas
                def calis(g, tur, tohum):
                    return lns(veri, hazir, g, nargs[0], is_ / "lns_calisma", *nargs[1:], tur=tur, paralel=o["paralel"],
                               sure=o["alt_sure"], tohum=tohum, ilerleme=lambda m: self.stdout.write("    " + m),
                               ogle_sonra=ogle_sonra, seviye=seviye, sinif_araligi=self._aralik(o),
                               cesitli_tetik=o["cesitli_tetik"], komsuluk=o["komsuluk"],
                               pencere_odak=seviye.get("pencere") == 1 or seviye.get("tavan") == 1,
                               pencere_tavan=o["tavan"] if seviye.get("tavan") == 1 else 0,
                               nobet_gunu_haric=o["nobet_gunu_haric"], tavan=o["tavan"])

                tur = o["tur"]
                k = o["cok_baslangic"]
                if k > 1:
                    # Çok başlangıçlı arama: aynı başlangıçtan k bağımsız kısa keşif (farklı tohum); en iyisinden kalan
                    # turlarla devam edilir. Toplam tur sayısı (keşif k×n + devam) --tur'u aşmaz.
                    n = o["kesif_tur"]
                    if k * n >= tur:
                        raise CommandError(f"--cok-baslangic {k} × --kesif-tur {n} = {k * n} tur, --tur {tur}'u doldurur; "
                                           "devam turu kalmaz. Keşif turunu ya da başlangıç sayısını azaltın.")
                    en = None
                    for i in range(k):
                        self.stdout.write(f"  Keşif {i + 1}/{k}: {n} tur × {o['paralel']} paralel FET (tohum {o['tohum'] * 1000 + i})")
                        ri = calis(y, n, o["tohum"] * 1000 + i)
                        self.stdout.write(f"  Keşif {i + 1} sonucu: puan {_puan_yaz(ri.bitis)}")
                        if en is None or ri.bitis < en.bitis:
                            en, en_no = ri, i + 1
                    self.stdout.write(f"  En iyi keşif: {en_no}; ondan {tur - k * n} tur devam")
                    y, tur = en.yer, tur - k * n
                self.stdout.write(f"  LNS: {tur} tur × {o['paralel']} paralel FET ({o['alt_sure']} sn)")
                return calis(y, tur, o["tohum"]).yer
        s = asamali_iyilestir(veri, yer, nargs, secili, adim=o["adim"], sicaklik=o["sicaklik"] or 10.0, tohum=o["tohum"],
                              ogle_sonra=ogle_sonra, ilerleme=self.stdout.write, lns_fn=lns_fn,
                              nobet_gunu_haric=o["nobet_gunu_haric"], tavan=o["tavan"])
        (is_ / "asamalar.json").write_text(json.dumps({
            "baslangic": s.baslangic, "bitis": s.bitis, "asamalar": [a.sozluk() for a in s.asamalar],
            "adlar": {m: ASAMALAR[m][0] for m in SIRA}}, ensure_ascii=False, indent=2), encoding="utf-8")
        sonra = olc(veri, s.yer, nargs, ogle_sonra)
        ozet = [f"{ASAMALAR[m][0].lower()} {s.baslangic[m]} → {s.bitis[m]}" for m in SIRA
                if m in secili and s.baslangic[m] is not None]
        self.stdout.write("\nÖzet: " + "; ".join(ozet))
        if not o["nobet_gunu_haric"]:
            self.stdout.write("Not: pencere ve tavan sayıları öğretmenlerin nöbet günündeki boşlukları da içerir; kalite şeridi ve "
                              "program sayfalarındaki 'Boş pencere' bu boşlukları saymaz, bu yüzden oradaki sayı daha düşüktür.")
        if sonra.zorunlu:
            raise CommandError(f"İyileştirilmiş yerleşim {sonra.zorunlu} zorunlu kuralı ihlal ediyor; kaydedilmedi.")
        if sonra.farkli_gun > once.farkli_gun:
            raise CommandError("'Farklı günlerde' ihlali arttı; kaydedilmedi.")
        if not any(a.durum == "iyilesti" for a in s.asamalar):
            self.stdout.write("İyileşme yok; yeni çözüm üretilmedi.")
            return
        self._kilitli_dogrula(is_, hazir, veri, s.yer, o["sure"])
