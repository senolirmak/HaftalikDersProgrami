"""
Aşamalı (sözlük sıralı) program iyileştirme.

Geçerli bir programdan başlayıp öğretmen programlarını beş adımda iyileştirir. Her adım önceki adımların
kazanımını korur: önceki ölçütler 1000'er kat ağır puanlanır ve adım sonunda kötüleşen bir ölçüt varsa o adım
geri alınır. Zorunlu kurallar ve 'farklı günlerde' / esnek günlük sınır ihlalleri hiçbir adımda artmaz.

Adımların sırası (gerekçesiyle):
  1. tek       Tek saatlik gün: öğretmenin bir gününde yalnız 1 saat dersi olmasın. Dersi başka güne taşır, yani
               günlük yükleri değiştirir. Bu yüzden ilk sırada; sonrakiler bunun üstüne kurulur.
  2. denge     Haftalık dağılım dengesi (nöbet günü hariç): çalışılan günlerde en yoğun ve en hafif gün farkı.
               Nöbet günü 3–4 ders kuralıyla sabit olduğu için hesaba katılmaz. Bu da günler arası bir düzenleme.
  3. ogle_once Öğle arasından önceki pencere: öğle arasından hemen önceki saatin boş kalması (bekleme öğle
               arasıyla birleşip uzar). Gün içi düzen; günlük yükler sabitken ders saatlerini kaydırır.
  4. tavan     Öğretmen başına pencere tavanı (TAVAN, 2): tavanı aşan boşlukların toplamı azalır; fazlaların karesi
               ikincil ölçüttür, böylece en çok boşluğu olanlar önce çekilir.
  5. pencere   Haftalık pencere (boş saat) sayısı. Öğle öncesi pencereler toplam pencerenin bir parçası olduğundan
               önce onlar giderilir, sonra toplam bu kazanımı bozmadan azaltılır.

Hareket: aynı şubenin aynı süreli iki dersinin yerini değiştirmek (iyilestir._Durum.takas) ya da bu iki zaman dilimi
arasında Kempe zinciri (_Durum.kempe: takasın doğuracağı öğretmen/şube çakışmalarını, aynı iki dilimdeki başka
derslerin de yer değiştirmesiyle çözer). Şube programları her zaman dolu kalır. İsteğe bağlı olarak her adımda önce LNS (birkaç şubeyi FET'e yeniden yerleştirme) çalışır.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .iyilestir import TAVAN, _Durum, iyilestir

# kod -> (ad, açıklama)
ASAMALAR = {
    "tek": ("Tek saatlik gün",
            "Öğretmenin bir gününde yalnız 1 saatlik dersi kalmasın; ders başka bir güne taşınır."),
    "denge": ("Haftalık dağılım dengesi",
              "Dersler haftaya dengeli dağılsın (nöbet günü hariç): en yoğun ve en hafif gün farkı azalır."),
    "ogle_once": ("Öğle arası öncesi pencere",
                  "Öğle arasından hemen önceki saat boş kalmasın (bekleme öğle arasıyla birleşip uzamasın)."),
    "tavan": ("Öğretmen başına pencere tavanı",
              f"Hiçbir öğretmenin haftalık penceresi {TAVAN}'yi aşmasın: en çok boşluğu olanların fazlası az boşluğu olanlara dağıtılır."),
    "pencere": ("Haftalık pencere (boş saat)",
                "Öğretmenin gün içindeki iki dersi arasındaki boş saatler azalsın."),
}
SIRA = ["tek", "denge", "ogle_once", "tavan", "pencere"]
# Varsayılan seçim: önceden LNS ile iyileşmiş bir çözümde "denge" adımı toplam pencereyi artırabildi (denemede 129 → 147);
# pencere hedefi için yalnız bu iki adım önerilir. Diğer adımlar isteğe bağlıdır (komutta --asamalar, arayüzde işaret).
VARSAYILAN = ["tavan", "pencere"]
# Önerilen akış (gerçek veride ölçüldü: pencere 129 → 123, 2'yi aşan fazla 52 → 39): tavan adımında önce LNS (sert sınırlı karma),
# ardından takas; pencere adımı yalnız takas. Üretim ayarı değişmez (öğretmen başına haftalık 6 / günlük 2).
ONERILEN = {"asamalar": ["tavan", "pencere"], "yontem": "lns", "lns_adimlar": ["tavan"]}
KAT = 1000.0                     # bir üst adımın ağırlık katı
SONRAKI = 0.01                   # sonraki adımların ölçüt ağırlığı (bir birimlik kazancı asla dengeleyemez)
KARE = 0.05                      # denge adımında ikincil 'kareler toplamı' ağırlığı (bir denge biriminden küçük)
TAVAN_KARE = 0.02                # tavan adımında fazlaların karesi ağırlığı (en kötüleri önce çeker; bir birimden küçük kalır)


def durum(veri, yer, nargs, ogle_sonra, seviye=None, nobet_gunu_haric: bool = False, tavan: int = TAVAN) -> _Durum:
    return _Durum(veri, yer, *nargs, ogle_sonra=ogle_sonra, seviye=seviye or {}, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan)


def hedef_ogretmenler(d: _Durum, en_fazla: int | None = None, olcut: str = "pencere",
                      tavan: int = TAVAN) -> list[tuple[str, int]]:
    """Hedef öğretmenler: (öğretmen, değer) çiftleri, değere göre azalan (eşitte ad sırası). Tek kaynak: _Durum'un
    pencere ölçütü (kapalı saatler ve nöbet günü sayılmaz; ham sayım değil). Her çağrıda güncel yerleşimden hesaplanır
    (aşama başında yeniden hesaplanabilir). LNS'e bağımlı değildir; takas/Kempe ve 'odak' kipi de kullanabilir.
    olcut='pencere': değer = haftalık pencere sayısı (>0 olanlar); olcut='tavan': değer = pencere sayısı - tavan
    (yalnız tavanı aşanlar). en_fazla: en çok bu kadar öğretmen."""
    if olcut not in ("pencere", "tavan"):
        raise ValueError(f"olcut 'pencere' ya da 'tavan' olmalı: {olcut!r}")
    esik = tavan if olcut == "tavan" else 0
    sonuc = []
    for t in sorted(d.ogr):
        if d.ogr[t] and (n := d.pencere_sayisi(t) - esik) > 0:
            sonuc.append((t, n))
    sonuc.sort(key=lambda x: (-x[1], x[0]))
    return sonuc[:en_fazla] if en_fazla else sonuc


def hedef_siniflar(d: _Durum, ogretmenler: list[tuple[str, int]]) -> dict[str, float]:
    """Sınıf -> ağırlık: sınıfta dersi olan her hedef öğretmenin (değer ** 2) x (derslerinde o sınıfın payı) toplamı.
    Hedef öğretmenlere ders alınmayan sınıflar sözlükte yer almaz."""
    agirlik: dict[str, float] = {}
    for t, n in ogretmenler:
        ders = [s for e in d.akt.values() if t in e.ogretmenler for s in e.ogrenciler]
        for s in ders:
            agirlik[s] = agirlik.get(s, 0.0) + n * n / len(ders)
    return agirlik


def olcutler(d: _Durum, ayrinti: bool = False) -> dict:
    """Toplamlar ({ölçüt: değer}); ayrinti=True ise ek olarak 'ogretmen': {ölçüt: [(öğretmen, değer)…]}"""
    top = dict.fromkeys(SIRA, 0)
    liste = {m: [] for m in SIRA}
    for t in d.v.ogretmenler:
        if not d.ogr[t]:
            continue
        o = d.ogretmen_olcutleri(t)
        for m in SIRA:
            top[m] += o[m]
            if o[m]:
                liste[m].append((t, o[m]))
    if not d.ogle:
        top["ogle_once"] = None
    if ayrinti:
        top["ogretmen"] = {m: sorted(v, key=lambda x: (-x[1], x[0])) for m, v in liste.items()}
    return top


def seviye_agirliklari(etkin: list[str], k: int) -> dict:
    """k. adım (0 tabanlı, etkin listesinde) için ağırlıklar: etkin[k] 1, öncekiler 1000, 1e6, ..., sonrakiler 0,01"""
    w = {m: KAT ** (k - j) for j, m in enumerate(etkin[: k + 1])}
    w.update({m: SONRAKI for m in etkin[k + 1:]})   # sırası gelmemiş ölçütler boşuna bozulmasın (eşitlik bozucu)
    if etkin[k] == "denge":
        w["kare"] = KARE
    if etkin[k] == "tavan":
        w["tavan_kare"] = TAVAN_KARE
    return w


@dataclass
class AsamaRaporu:
    kod: str
    ad: str
    once: dict
    sonra: dict
    durum: str                  # iyilesti | degismedi | geri_alindi | atlandi
    not_: str = ""

    def sozluk(self) -> dict:
        return {"kod": self.kod, "ad": self.ad, "once": self.once, "sonra": self.sonra, "durum": self.durum,
                "not": self.not_}


@dataclass
class AsamaliSonuc:
    yer: dict
    asamalar: list[AsamaRaporu] = field(default_factory=list)
    baslangic: dict = field(default_factory=dict)
    bitis: dict = field(default_factory=dict)


def tam_denetim(veri, yer: dict, nargs: tuple, ogle_sonra: int | None) -> tuple[list[str], int]:
    """Kaydetmeden önceki denetimin aynısı: (zorunlu ihlal iletileri, 'farklı günlerde' ihlali sayısı)."""
    from .dogrulama import denetle
    d = denetle(veri, yer, *nargs, ogle_sonra=ogle_sonra)
    farkli = sum(1 for x in d.bilgiler + d.hatalar if x.startswith("Aynı güne düşen"))
    return d.hatalar, farkli


def _yeni_ihlal(denetim: tuple[list[str], int], hatalar0: list[str], farkli0: int) -> str:
    """Başlangıca göre yeni zorunlu ihlal / 'farklı günlerde' artışı varsa açıklaması, yoksa ''."""
    hatalar, farkli = denetim
    yeni = [h for h in hatalar if h not in hatalar0]
    if yeni:
        return "Zorunlu kural ihlali doğurdu (adım dışlandı): " + "; ".join(yeni[:3]) + (" …" if len(yeni) > 3 else "")
    if farkli > farkli0:
        return f"'Farklı günlerde' ihlali arttı ({farkli0} → {farkli}); adım dışlandı."
    return ""


def _anahtar(o: dict, etkin: list[str]) -> tuple:
    return tuple(o[m] or 0 for m in etkin)


def asamali_iyilestir(veri, yer: dict, nargs: tuple, secili: list[str] | None = None, adim: int = 1_000_000,
                      sicaklik: float = 10.0, tohum: int = 1, ogle_sonra: int | None = None, ilerleme=None,
                      lns_fn=None, kempe: float = 0.8,
                      odak_pencere: float = 0.5, nobet_gunu_haric: bool = False, tavan: int = TAVAN) -> AsamaliSonuc:
    """secili: çalışacak adım kodları (sıra her zaman SIRA'dır). lns_fn(yer, seviye) -> yer: verilirse her adımda
    takastan önce çağrılır. ilerleme(metin) günlük satırı yazar.
    odak_pencere: 'pencere' adımında hamlelerin bu oranı, en çok boşluğu olan öğretmenlere ağırlıklı yönelir.
    nobet_gunu_haric: pencere/tavan ölçütleri öğretmenin nöbet günü boşluklarını saymaz (varsayılan: sayar)."""
    yaz = ilerleme or (lambda _m: None)
    secili = [m for m in SIRA if m in (secili or SIRA)]
    etkin = [m for m in secili if not (m == "ogle_once" and not ogle_sonra)]
    sonuc = AsamaliSonuc(yer=dict(yer))
    sonuc.baslangic = olcutler(durum(veri, yer, nargs, ogle_sonra, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan))
    mevcut = dict(yer)
    # Güvenlik ağı: takas araması bazı kuralları artımlı denetler; her adımın sonucu ayrıca tam denetimden geçer.
    # Zorunlu ihlal ya da 'farklı günlerde' artışı doğuran adım geri alınır, sonraki adım son geçerli programdan sürer.
    hatalar0, farkli0 = tam_denetim(veri, mevcut, nargs, ogle_sonra)
    for m in secili:
        if m not in etkin:
            o = olcutler(durum(veri, mevcut, nargs, ogle_sonra, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan))
            sonuc.asamalar.append(AsamaRaporu(m, ASAMALAR[m][0], o, o, "atlandi",
                                              "Öğle arası tanımlı değil (Kısıtlar → Öğle arası penceresi)."))
            yaz(f"\n[{ASAMALAR[m][0]}] atlandı: öğle arası tanımlı değil.")
            continue
        k = etkin.index(m)
        w = seviye_agirliklari(etkin, k)
        once = olcutler(durum(veri, mevcut, nargs, ogle_sonra, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan))
        korunan = ", ".join(f"{ASAMALAR[x][0].lower()} {once[x]}" for x in etkin[:k])
        yaz(f"\n[{k + 1}/{len(etkin)}] {ASAMALAR[m][0]} — başlangıç {once[m]}" + (f" (korunan: {korunan})" if k else ""))
        aday = mevcut
        if lns_fn:
            aday = lns_fn(aday, w)
        s = iyilestir(veri, aday, *nargs, adim=adim, sicaklik=sicaklik, tohum=tohum + k,
                      ogle_sonra=ogle_sonra, seviye=w, kempe=kempe,
                      odak_pencere=odak_pencere if m in ("pencere", "tavan") else 0.0,
                      odak_tavan=tavan if m == "tavan" else 0, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan,
                      ilerleme=lambda n, p, e: n and n % 250000 == 0 and yaz(f"  adım {n:>8}"))
        sonra = olcutler(durum(veri, s.yer, nargs, ogle_sonra, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan))
        korunan_bozuldu = [x for x in etkin[:k] if (sonra[x] or 0) > (once[x] or 0)]
        if korunan_bozuldu:
            durum_, notu = "geri_alindi", "Önceki adım ölçütü kötüleşti: " + ", ".join(korunan_bozuldu)
            sonra = once
        elif _anahtar(sonra, etkin[: k + 1]) < _anahtar(once, etkin[: k + 1]) and \
                (ihlal := _yeni_ihlal(tam_denetim(veri, s.yer, nargs, ogle_sonra), hatalar0, farkli0)):
            durum_, notu = "geri_alindi", ihlal
            sonra = once
        elif _anahtar(sonra, etkin[: k + 1]) < _anahtar(once, etkin[: k + 1]):
            durum_, notu = "iyilesti", ""
            mevcut = s.yer
            ust = [x for x in etkin[:k] if (sonra[x] or 0) < (once[x] or 0)]
            if ust:                      # bu adımın araması, öncelikli bir ölçütü de iyileştirdi
                notu = "Ayrıca " + ", ".join(f"{ASAMALAR[x][0].lower()} {once[x]} → {sonra[x]}" for x in ust)
        else:
            durum_, notu = "degismedi", ""
            sonra = once
        sonuc.asamalar.append(AsamaRaporu(m, ASAMALAR[m][0], once, sonra, durum_, notu))
        yaz(f"  → {ASAMALAR[m][0]}: {once[m]} → {sonra[m]} ({durum_.replace('_', ' ')}){' — ' + notu if notu else ''}")
    sonuc.yer = mevcut
    sonuc.bitis = olcutler(durum(veri, mevcut, nargs, ogle_sonra, nobet_gunu_haric=nobet_gunu_haric, tavan=tavan))
    return sonuc
