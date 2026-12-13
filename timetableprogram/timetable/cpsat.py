"""CP-SAT komşuluk çözücüsü (LNS'in FET yerine kısıt çözücüyle çalışan hâli).

FET yalnız geçerli bir yerleşim bulur, en iyisini aramaz; bu yüzden "bir öğretmenin penceresi azalsın, başkasınınki
tavana kadar artabilsin" gibi amaçlar FET alt probleminde ya çözümsüz kalır ya da rastgele bir çözüm verir. Burada
serbest bırakılan derslerin (seçilen sınıfların tüm dersleri) yeniden yerleştirilmesi bir CP-SAT modeli olarak kurulur
ve amaç doğrudan eniyilenir:

    en aza indir:  A × Σ_t max(0, pencere_t − tavan)  +  B × Σ_t pencere_t  +  C × (yeri değişen ders sayısı)

Kural kümesi `iyilestir._Durum` ile aynıdır (değişmez kural 6): çakışmalar, kapalı saatler, günlük/haftalık sınırlar,
FET boşluk sınırları, nöbet kapsama ve nöbet günü ders sınırı, "boş gün olamaz", eşzamanlı sınırlar, tekil çiftler,
günler arası en az fark. Her sonuç ayrıca `_Durum` ile yeniden ölçülür (zorunlu ihlal artmamalı); eksik modellenen bir kural
sonucu bozarsa bu denetim ya da komuttaki FET kilitli doğrulama yakalar.

Odalar: serbest dersin odası değişmez (mevcut oda ataması geçerlidir); yalnız oda çakışması denetlenir.
"""

from __future__ import annotations

import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from .iyilestir import _Durum
from .lns import LnsSonucu, _puan_yaz, _sinif_sec, _sinif_sec_hedefli

A_ASAN, B_TOPLAM, C_DEGISEN = 10_000, 100, 1


@dataclass
class CozumBilgisi:
    durum: str = ""
    yer: dict | None = None            # id -> [gün, başlangıç indeksi, odalar]  (yalnız bulunduysa)
    degisen: int = 0
    sure: float = 0.0
    hedef: float | None = None
    notlar: list[str] = field(default_factory=list)


KURALLAR = {
    "kapali": "öğretmen kapalı saatleri (izin, Cuma namazı…)",
    "max_gun": "öğretmen haftalık en çok gün", "min_gun": "öğretmen haftalık en az gün",
    "max_saat": "öğretmen günlük en çok ders saati", "min_saat": "günlük en az ders (boş gün serbest değilse)",
    "bosluk_hafta": "FET haftalık boşluk sınırı", "bosluk_gun": "FET günlük boşluk sınırı",
    "gelmeli": "'boş gün olamaz' (seçili saatlerde en az ders)",
    "nobet_gunu_ders": "nöbet günü 3–4 ders sınırı", "nobet_kapsama": "her saatte en az 4 boş nöbetçi",
    "eszaman": "eşzamanlı etkinlik sınırı (nöbet günü FET kısıtı)",
    "grup": "tekil çift (aynı gün art arda)", "mindays": "günler arası en az fark / ardışık",
}


def komsuluk_coz(d: _Durum, serbest: set[int], tavan: int, sure: float = 20.0, calisan: int = 4, tohum: int = 1,
                 nobet_gunu_haric: bool = True, gevsek: frozenset[str] | set[str] = frozenset()) -> CozumBilgisi:
    """`serbest` derslerini yeniden yerleştirir, diğerleri `d`deki yerinde sabittir. Mevcut yerleşim ipucu olarak
    verilir (geçerlidir), bu yüzden çözüm bulunduğunda mevcuttan kötü olmaz."""
    G, ns = d.G, d.ns
    S = sorted(i for i in serbest if i in d.yer)
    Sset = set(S)
    m = cp_model.CpModel()

    sabit_ogr = {t: {k for k, i in v.items() if i not in Sset} for t, v in d.ogr.items()}
    sabit_sube = {t: {k for k, i in v.items() if i not in Sset} for t, v in d.sube.items()}
    sabit_oda = {t: {k for k, i in v.items() if i not in Sset} for t, v in d.oda.items()}
    dokunulan = sorted({t for a in S for t in d.akt[a].ogretmenler})
    dok = set(dokunulan)

    # --- değişkenler: x[a][(g, s)] = a dersi g gününde s. saatte başlar
    x: dict[int, dict[tuple[str, int], cp_model.IntVar]] = {}
    kapsa: dict[int, dict[tuple[str, int], list]] = {}       # a -> (g, i) -> o saati kaplayan x değişkenleri
    mevcut_baslangic = {}
    gevsek = set(gevsek)      # KURALLAR anahtarlarından: bu kurallar modele konmaz (duyarlılık analizi için)
    for a in S:
        e = d.akt[a]
        odalar = d.yer[a][2]
        x[a], kapsa[a] = {}, defaultdict(list)
        mevcut_baslangic[a] = (d.yer[a][0], d.yer[a][1])
        for g in G:
            for s in range(0, ns - e.sure + 1):
                saatler = [(g, s + k) for k in range(e.sure)]
                if any((k in d.na[t] and "kapali" not in gevsek) or k in sabit_ogr.get(t, ()) for t in e.ogretmenler for k in saatler):
                    continue
                if any(k in sabit_sube.get(o, ()) for o in e.ogrenciler for k in saatler):
                    continue
                if any(k in sabit_oda.get(r, ()) for r in odalar for k in saatler):
                    continue
                v = m.NewBoolVar(f"x{a}_{g}_{s}")
                x[a][(g, s)] = v
                for k in saatler:
                    kapsa[a][k].append(v)
        if not x[a]:
            return CozumBilgisi(durum="MODEL_GECERSIZ", notlar=[f"{a}: uygun başlangıç yok"])
        m.AddExactlyOne(list(x[a].values()))

    # --- çakışma: öğretmen, öğrenci kümesi, oda (serbest dersler kendi aralarında)
    def en_fazla_bir(anahtar_fn):
        kovalar = defaultdict(list)
        for a in S:
            for ad in anahtar_fn(a):
                for k, vs in kapsa[a].items():
                    kovalar[(ad, k)].extend(vs)
        for vs in kovalar.values():
            if len(vs) > 1:
                m.AddAtMostOne(vs)

    en_fazla_bir(lambda a: d.akt[a].ogretmenler)
    en_fazla_bir(lambda a: d.akt[a].ogrenciler)
    en_fazla_bir(lambda a: d.yer[a][2])

    # --- dokunulan öğretmenlerin doluluk değişkenleri
    o: dict[str, dict[tuple[str, int], cp_model.IntVar]] = {}
    for t in dokunulan:
        o[t] = {}
        for g in G:
            for i in range(ns):
                vs = [v for a in S if t in d.akt[a].ogretmenler for v in kapsa[a].get((g, i), ())]
                sabit = 1 if (g, i) in sabit_ogr.get(t, ()) else 0
                if not vs:
                    o[t][(g, i)] = m.NewConstant(sabit)
                    continue
                b = m.NewBoolVar(f"o_{t}_{g}_{i}")
                m.Add(b == sum(vs) + sabit)
                o[t][(g, i)] = b

    # --- gün başına ders sayısı, çalışılan gün, boşluklar
    gun_say, calisilan = {}, {}
    gap = {}                                  # (t, g, i) -> boşluk bool
    for t in dokunulan:
        for g in G:
            satir = [o[t][(g, i)] for i in range(ns)]
            gun_say[(t, g)] = sum(satir)
            w = m.NewBoolVar(f"w_{t}_{g}")
            m.AddMaxEquality(w, satir)
            calisilan[(t, g)] = w
            onceki, sonraki = [], []
            for i in range(ns):
                b = m.NewBoolVar(f"b_{t}_{g}_{i}")
                m.AddMaxEquality(b, satir[:i + 1])
                onceki.append(b)
                c = m.NewBoolVar(f"c_{t}_{g}_{i}")
                m.AddMaxEquality(c, satir[i:])
                sonraki.append(c)
            for i in range(ns):
                gp = m.NewBoolVar(f"g_{t}_{g}_{i}")
                m.Add(gp >= onceki[i] + sonraki[i] - satir[i] - 1)
                gap[(t, g, i)] = gp

    def timetable_bosluk(t, g=None):
        return sum(gap[(t, gg, i)] for gg in G if g in (None, gg) for i in range(ns) if (gg, i) not in d.na[t])

    pencere = {}
    for t in dokunulan:
        ng = d.nobet_gunu.get(t) if nobet_gunu_haric else None
        pencere[t] = sum(gap[(t, g, i)] for g in G if g != ng for i in range(ns) if (g, i) not in d.pk[t])

    # --- öğretmen kuralları (_Durum.ogretmen_puani'nin zorunlu kısmı)
    for t in dokunulan:
        if t in d.max_gun and d.max_gun[t] < len(G) and "max_gun" not in gevsek:
            m.Add(sum(calisilan[(t, g)] for g in G) <= d.max_gun[t])
        if d.min_gun.get(t) and "min_gun" not in gevsek:
            m.Add(sum(calisilan[(t, g)] for g in G) >= d.min_gun[t])
        if t in d.sert and "max_saat" not in gevsek:
            for g in G:
                m.Add(gun_say[(t, g)] <= d.sert[t])
        ms = d.min_saat.get(t) or d.min_saat_genel
        if ms and "min_saat" not in gevsek:
            n, bos_izin = ms
            for g in G:
                if bos_izin:
                    m.Add(gun_say[(t, g)] >= n).OnlyEnforceIf(calisilan[(t, g)])
                else:
                    m.Add(gun_say[(t, g)] >= n)
        sinirlar = [v for v in (d.bosluk, d.bosluk_t.get(t)) if v is not None]
        if sinirlar and "bosluk_hafta" not in gevsek:
            m.Add(timetable_bosluk(t) <= min(sinirlar))
        if t in d.gunluk_bosluk and "bosluk_gun" not in gevsek:
            for g in G:
                m.Add(timetable_bosluk(t, g) <= d.gunluk_bosluk[t])
        for bas, n in d.aralik.get(t, ()):
            gunler = []
            for g in G:
                v = m.NewBoolVar(f"ar_{t}_{g}")
                m.AddMaxEquality(v, [o[t][(g, i)] for i in range(bas, ns)] or [m.NewConstant(0)])
                gunler.append(v)
            m.Add(sum(gunler) <= n)
        for g, saatler, n in (d.gelmeli.get(t, ()) if "gelmeli" not in gevsek else ()):
            m.Add(sum(o[t][(g, i)] for i in saatler) >= n)
        ng = d.nobet_gunu.get(t)
        if ng and "nobet_gunu_ders" not in gevsek:
            m.Add(gun_say[(t, ng)] >= d.nmin)
            m.Add(gun_say[(t, ng)] <= d.nmax)

    # --- nöbet kapsama: her gün/saatte boş nöbetçi sayısı eşikten az olmasın (şu andan kötü olmasın)
    for g in (G if "nobet_kapsama" not in gevsek else ()):
        for i in range(ns):
            terimler, sabit = [], 0
            for t in d.gun_nobetci.get(g, []):
                if (g, i) in d.na[t]:
                    continue
                if t in dok:
                    terimler.append(1 - o[t][(g, i)])
                elif (g, i) not in d.ogr[t]:
                    sabit += 1
            if not terimler:
                continue
            simdiki = sum(1 for t in d.gun_nobetci.get(g, []) if (g, i) not in d.ogr[t] and (g, i) not in d.na[t])
            m.Add(sum(terimler) + sabit >= min(d.esik_gs.get((g, i), d.esik[i]), simdiki))

    # --- eşzamanlı etkinlik sınırları (nöbet günü FET kısıtı)
    for g in (G if "eszaman" not in gevsek else ()):
        for ids, saatler, enfazla in d.eszaman.get(g, ()):
            if not (ids & Sset):
                continue
            for i in saatler:
                sabit = sum(1 for a in ids if a not in Sset and a in d.yer and d.yer[a][0] == g
                            and d.yer[a][1] <= i < d.yer[a][1] + d.akt[a].sure)
                vs = [v for a in ids & Sset for v in kapsa[a].get((g, i), ())]
                simdiki = sum(1 for a in ids if a in d.yer and d.yer[a][0] == g and d.yer[a][1] <= i < d.yer[a][1] + d.akt[a].sure)
                if vs:
                    m.Add(sum(vs) + sabit <= max(enfazla, simdiki))

    # --- tekil çiftler: aynı gün, art arda (sıra serbest)
    for a, b in (d.grup if "grup" not in gevsek else ()):
        if a not in Sset and b not in Sset:
            continue
        for p, q in ((a, b), (b, a)):
            if p not in Sset:
                continue
            dp, dq = d.akt[p].sure, d.akt[q].sure
            for (g, s), v in x[p].items():
                if q in Sset:
                    olas = [x[q][k] for k in ((g, s + dp), (g, s - dq)) if k in x[q]]
                    if olas:
                        m.Add(sum(olas) >= 1).OnlyEnforceIf(v)
                    else:
                        m.Add(v == 0)
                else:
                    gq, sq = d.yer[q][0], d.yer[q][1]
                    if not (g == gq and (s + dp == sq or sq + dq == s)):
                        m.Add(v == 0)

    # --- günler arası en az fark ('farklı günlerde'); ardışık olsun seçeneği
    def gun_ifadesi(a, g):
        if a in Sset:
            return sum(v for (gg, _), v in x[a].items() if gg == g)
        return 1 if (a in d.yer and d.yer[a][0] == g) else 0

    for n_, ids in (enumerate(d.mindays) if "mindays" not in gevsek else ()):
        yerli = [a for a in ids if a in d.yer]
        if not (set(yerli) & Sset):
            continue
        simdi = d.mindays_ihlali(n_)
        for ix, a in enumerate(yerli):
            for b in yerli[ix + 1:]:
                if a not in Sset and b not in Sset:
                    continue
                if simdi == 0:
                    for g in G:
                        m.Add(gun_ifadesi(a, g) + gun_ifadesi(b, g) <= 1)
                elif d.ardisik[n_]:
                    for p, q in ((a, b), (b, a)):
                        if p not in Sset:
                            continue
                        dp, dq = d.akt[p].sure, d.akt[q].sure
                        for (g, s), v in x[p].items():
                            if q in Sset:
                                komsu = [x[q][k] for k in ((g, s + dp), (g, s - dq)) if k in x[q]]
                                m.Add(v + gun_ifadesi(q, g) - sum(komsu) <= 1)
                            else:
                                gq, sq = d.yer[q]
                                if g == gq and not (s + dp == sq or sq + dq == s):
                                    m.Add(v == 0)

    # --- amaç
    asan, terimler = [], []
    for t in dokunulan:
        f = m.NewIntVar(0, ns * len(G), f"asan_{t}")
        m.Add(f >= pencere[t] - tavan)
        asan.append(f)
        terimler.append(A_ASAN * f + B_TOPLAM * pencere[t])
    degisen = []
    for a in S:
        mevcut = x[a].get(mevcut_baslangic[a])
        if mevcut is not None:
            degisen.append(1 - mevcut)
        else:
            degisen.append(1)
    m.Minimize(sum(terimler) + C_DEGISEN * sum(degisen))

    for a in S:
        for k, v in x[a].items():
            m.AddHint(v, 1 if k == mevcut_baslangic[a] else 0)

    cozucu = cp_model.CpSolver()
    cozucu.parameters.max_time_in_seconds = float(sure)
    cozucu.parameters.num_workers = max(1, calisan)
    cozucu.parameters.random_seed = int(tohum) % (2**31 - 1)
    cozucu.parameters.log_search_progress = False
    durum = cozucu.Solve(m)
    ad = cozucu.StatusName(durum)
    bilgi = CozumBilgisi(durum=ad, sure=cozucu.WallTime())
    if durum not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return bilgi
    yeni = {i: [v[0], v[1], list(v[2])] for i, v in d.yer.items()}
    for a in S:
        for k, v in x[a].items():
            if cozucu.Value(v):
                yeni[a][0], yeni[a][1] = k
                if k != mevcut_baslangic[a]:
                    bilgi.degisen += 1
                break
    bilgi.yer, bilgi.hedef = yeni, cozucu.ObjectiveValue()
    return bilgi


def yer_sozluk(d: _Durum, yeni: dict) -> dict:
    """_Durum iç gösterimini (id -> [gün, indeks, odalar]) yerleşim sözlüğüne (id -> (gün, saat adı, odalar)) çevirir."""
    saat = d.v.saatler
    return {i: (g, saat[b], list(r)) for i, (g, b, r) in yeni.items()}


def olcut(d: _Durum, tavan: int) -> dict:
    """Karşılaştırma ölçüleri: zorunlu ihlal, 'farklı günlerde' ihlali, tavanı aşan fazla, toplam pencere (nöbet günü hariç)."""
    pen = {t: d.pencere_sayisi(t) for t in d.v.ogretmenler if d.ogr[t]}
    z = sum(d.ogretmen_puani(t)[0] for t in d.v.ogretmenler)
    z += sum(d.nobet_ihlali(g) for g in d.G) + sum(d.grup_ihlali(n) for n in range(len(d.grup)))
    md = sum(d.mindays_ihlali(n) for n in range(len(d.mindays)))
    return {"zorunlu": z, "mindays": md, "asan": sum(max(0, n - tavan) for n in pen.values()),
            "pencere": sum(pen.values()), "t4": sum(1 for n in pen.values() if n > tavan)}


def cpsat_lns(veri, yer: dict, nobet, min_ders, max_ders, en_az_bos, saat_bazli_bos, tur: int = 10, paralel: int = 4,
              sure: float = 20.0, tohum: int = 1, tavan: int = 3, sinif_araligi: tuple[int, int] = (4, 8),
              ilerleme=None, ogle_sonra=None, calisan: int | None = None, kayit=None) -> LnsSonucu:
    """CP-SAT komşulukla LNS. Her turda `paralel` komşuluk (hedefli sınıf seçimi) bağımsız çözülür; en iyisi kabul edilir.
    Kabul: zorunlu/farklı-gün ihlali artmaz VE (tavanı aşan fazla, toplam pencere) sözlük sırasıyla azalır."""
    import os

    rnd = random.Random(tohum)
    calisan = calisan or max(1, (os.cpu_count() or 8) // max(1, paralel))
    sb = saat_bazli_bos or {}

    def durum(y):
        return _Durum(veri, y, nobet, min_ders, max_ders, en_az_bos, sb, ogle_sonra, 300, None, None, True, tavan)

    mevcut = dict(yer)
    dm = durum(mevcut)
    om = olcut(dm, tavan)
    p0 = om["asan"] * 1000 + om["pencere"]
    p = p0
    kucuk, buyuk = sinif_araligi
    gecmis = []
    sabir = 0
    for t in range(tur):
        if om["asan"] == 0:
            gecmis.append("Tavanı aşan öğretmen kalmadı; arama bitirildi.")
            if ilerleme:
                ilerleme(gecmis[-1])
            break
        isler = []
        for j in range(paralel):
            boy = rnd.randint(kucuk, buyuk)
            siniflar = _sinif_sec_hedefli(dm, veri, rnd, boy, tavan) or _sinif_sec(dm, veri, rnd, boy, True, tavan)
            serbest = {i for i, e in dm.akt.items() if set(e.ogrenciler) & siniflar}
            isler.append((siniflar, serbest, rnd.randint(1, 2**30)))

        def coz(is_):
            siniflar, serbest, ts = is_
            return siniflar, komsuluk_coz(dm, serbest, tavan, sure=sure, calisan=calisan, tohum=ts)

        with ThreadPoolExecutor(paralel) as ex:
            sonuclar = list(ex.map(coz, isler))
        en_iyi, adaylar = None, 0
        durumlar = ",".join(sorted({b.durum[:3] for _, b in sonuclar}))      # OPT: en iyisi kanıtlandı, FEA: süre doldu
        for siniflar, b in sonuclar:
            if b.yer is None:
                continue
            adaylar += 1
            y2 = yer_sozluk(dm, b.yer)
            d2 = durum(y2)
            o2 = olcut(d2, tavan)
            if o2["zorunlu"] > om["zorunlu"] or o2["mindays"] > om["mindays"]:
                continue
            q = o2["asan"] * 1000 + o2["pencere"]
            if q < p - 1e-9 and (en_iyi is None or q < en_iyi[0]):
                en_iyi = (q, y2, siniflar, o2, b)
        if en_iyi:
            q, mevcut, siniflar, o2, b = en_iyi
            dm, om, p = durum(mevcut), o2, q
            sabir = 0
            if kayit:
                import pickle
                kayit.write_bytes(pickle.dumps(mevcut))
            msg = (f"tur {t + 1}: {adaylar}/{paralel} çözüldü, tavan fazlası → {om['asan']} (4+ pencereli {om['t4']}), "
                   f"toplam pencere → {om['pencere']}, {b.degisen} ders yer değiştirdi, {len(siniflar)} sınıf [{durumlar}]")
        else:
            sabir += 1
            msg = f"tur {t + 1}: {adaylar}/{paralel} çözüldü, iyileşme yok (tavan fazlası {om['asan']}, pencere {om['pencere']}) [{durumlar}]"
        gecmis.append(msg)
        if ilerleme:
            ilerleme(msg)
    return LnsSonucu(mevcut, p0, p, gecmis)


def kural_duyarliligi(veri, yer: dict, nobet, min_ders, max_ders, en_az_bos, saat_bazli_bos, tavan: int = 3,
                      sure: float = 180.0, sinif_sayisi: int = 14, paralel: int = 4, calisan: int | None = None,
                      kurallar: list[str] | None = None, tohum: int = 1, ogle_sonra=None, ilerleme=None) -> list[dict]:
    """Her kuralı tek tek gevşeterek (modele koymadan) aynı komşulukta tavanı aşan fazlanın ne kadar düştüğünü ölçer.
    Komşuluk: tavanı aşan öğretmenlerin sınıflarından ağırlıklı seçilen `sinif_sayisi` sınıf (hepsi için aynı).
    Dönen: [{kural, ad, asan, pencere, t4, ogretmenler: {aşan öğretmen: pencere}, durum, sure, ihlal}]; ilk satır tabandır
    (hiçbir kural gevşetilmeden). Gevşetilen kuralın ihlali sonuçta olabilir: bu sonuçlar YALNIZ tanılama içindir,
    programa uygulanmaz. 'ihlal' o sonucun _Durum'a göre zorunlu ihlal sayısıdır (gevşetilen kuralın bedeli)."""
    import os

    sb = saat_bazli_bos or {}

    def durum(y):
        return _Durum(veri, y, nobet, min_ders, max_ders, en_az_bos, sb, ogle_sonra, 300, None, None, True, tavan)

    dm = durum(dict(yer))
    rnd = random.Random(tohum)
    siniflar = None
    for _ in range(20):
        siniflar = _sinif_sec_hedefli(dm, veri, rnd, sinif_sayisi, tavan)
        if siniflar:
            break
    if not siniflar:
        return []
    serbest = {i for i, e in dm.akt.items() if set(e.ogrenciler) & siniflar}
    asanlar = sorted(t for t in veri.ogretmenler if dm.ogr[t] and dm.pencere_sayisi(t) > tavan)
    calisan = calisan or max(1, (os.cpu_count() or 8) // max(1, paralel))
    liste = [None] + list(kurallar or KURALLAR)

    def bir(kural):
        b = komsuluk_coz(dm, serbest, tavan, sure=sure, calisan=calisan, tohum=tohum,
                         gevsek={kural} if kural else frozenset())
        satir = {"kural": kural or "(taban)", "ad": KURALLAR.get(kural, "hiçbiri gevşetilmedi"), "durum": b.durum,
                 "sure": round(b.sure), "asan": None, "pencere": None, "t4": None, "ogretmenler": {}, "ihlal": None}
        if b.yer is not None:
            d2 = durum(yer_sozluk(dm, b.yer))
            o = olcut(d2, tavan)
            satir.update(asan=o["asan"], pencere=o["pencere"], t4=o["t4"], ihlal=o["zorunlu"],
                         ogretmenler={t: d2.pencere_sayisi(t) for t in asanlar})
        if ilerleme:
            ilerleme(f"{satir['kural']:<16} {satir['durum'][:3]}  tavan fazlası {satir['asan']}  pencere {satir['pencere']}  "
                     f"ihlal {satir['ihlal']}  ({satir['sure']} sn)")
        return satir

    with ThreadPoolExecutor(paralel) as ex:
        sonuc = list(ex.map(bir, liste))
    sonuc[0]["siniflar"] = sorted(siniflar)
    sonuc[0]["asan_ogretmenler"] = {t: dm.pencere_sayisi(t) for t in asanlar}
    return sonuc
