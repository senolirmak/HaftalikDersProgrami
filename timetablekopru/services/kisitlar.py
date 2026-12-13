"""
Kısıt kataloğu: Kisit.tur anahtarı -> ad, kategori, FET karşılığı, kapsam biçimi, varsayılan.

Kapsam (JSON) biçimleri:
  ogretmen_uygun_degil : {"ogretmen": AD, "kapali": {"Pazartesi": [1, 2], ...}}          (öğretmen başına bir satır)
  ogretmen_max_gun     : {"ogretmenler": "tumu" | [AD...], "deger": 4}
  ogretmen_min_gun     : {"ogretmenler": "tumu" | [AD...], "deger": 5}
  ogretmen_min_saat    : {"ogretmenler": "tumu" | [AD...], "haric": [AD...], "deger": 3, "bos_gun_serbest": true}
  ogretmen_max_saat    : {"deger": 7, "dengeli": false, "istisnalar": {AD: 8}}             (kurallar.json gunluk_yuk)
  ogretmen_max_bosluk  : {"deger": 4, "nobetci_ek": 0, "istisnalar": {AD: 5}}            (kurallar.json genel.bos_saat_haftalik)
  ogretmen_gelmeli_gun : {"gunler": {AD: ["Çarşamba", ...]}}                             (boş günü bu gün(ler) olamaz)
  ogle_arasi           : {"sonra": 6, "agirlik": 300}                                    (FET dışı: ölçüm/iyileştirme)
  sube_max_bosluk      : {"subeler": "tumu" | [AD...], "deger": 0}
  sube_uygun_degil     : {"sube": AD, "kapali": {...}}
  ders_ayni_gun        : {"min_gun": 1, "ardisik": true}                                 (tüm blok gruplarına)
  derslik_uygun_degil  : {"derslik": AD, "kapali": {...}}
  tekil_ardisik        : {"a": {"ogretmen", "ders", "sube", "sira"}, "b": {...}, "kaynak": "oneri"|"elle"}
                         (çift başına bir satır; services/tekil.py)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KisitTuru:
    anahtar: str
    ad: str
    kategori: str
    fet: str
    yalniz_100: bool = False     # FET yalnız %100 kabul ediyor
    timetable_disi: bool = False


KATALOG: dict[str, KisitTuru] = {k.anahtar: k for k in [
    KisitTuru("ogretmen_uygun_degil", "Uygun olmadığı zamanlar", "ogretmen", "ConstraintTeacherNotAvailableTimes", True),
    KisitTuru("ogretmen_max_gun", "Haftalık en fazla gün", "ogretmen",
              "ConstraintTeachersMaxDaysPerWeek / ConstraintTeacherMaxDaysPerWeek", True),
    KisitTuru("ogretmen_min_gun", "Haftalık en az gün", "ogretmen",
              "ConstraintTeachersMinDaysPerWeek / ConstraintTeacherMinDaysPerWeek", True),
    KisitTuru("ogretmen_min_saat", "Günlük en az ders", "ogretmen",
              "ConstraintTeachersMinHoursDaily / ConstraintTeacherMinHoursDaily", True),
    KisitTuru("ogretmen_max_saat", "Günlük en fazla ders", "ogretmen",
              "ConstraintTeacherMaxHoursDaily (öğretmen bazlı; nöbet günü 3–4 ders ile uyumlu)", True),
    KisitTuru("ogretmen_max_bosluk", "Haftalık en fazla boşluk", "ogretmen",
              "ConstraintTeachersMaxGapsPerWeek / ConstraintTeacherMaxGapsPerWeek"),
    KisitTuru("ogretmen_max_bosluk_gunluk", "Günlük en fazla boşluk", "ogretmen",
              "ConstraintTeachersMaxGapsPerDay / ConstraintTeacherMaxGapsPerDay"),
    KisitTuru("ogretmen_gelmeli_gun", "Boş gün olamayacak günler", "ogretmen",
              "ConstraintActivitiesOccupyMinTimeSlotsFromSelection (öğretmenin o gün en az 1 dersi)"),
    KisitTuru("ogle_arasi", "Öğle arası penceresi", "ogretmen", "FET'te karşılığı yok — ölçülür, iyileştirmede kullanılır",
              timetable_disi=True),
    KisitTuru("sube_max_bosluk", "Şube boşluk yapmaz", "sube",
              "ConstraintStudentsMaxGapsPerWeek / ConstraintStudentsSetMaxGapsPerWeek"),
    KisitTuru("sube_uygun_degil", "Şubenin uygun olmadığı zamanlar", "sube", "ConstraintStudentsSetNotAvailableTimes", True),
    KisitTuru("ders_ayni_gun", "Aynı ders aynı gün tekrar etmez", "ders", "ConstraintMinDaysBetweenActivities"),
    KisitTuru("tekil_ardisik", "Tekil dersler art arda", "ders",
              "ConstraintTwoActivitiesGrouped (Özel Ayarlar · tekil ders eşleştirme)"),
    KisitTuru("derslik_uygun_degil", "Dersliğin kullanılamadığı zamanlar", "derslik", "ConstraintRoomNotAvailableTimes", True),
]}

# Tasarım belgesindeki varsayılanlar (§3.6). Boş başlayan çalışmaya bu satırlar eklenir; içe aktarılan
# çalışmada .fet'te karşılığı olmayanlar pasif olarak eklenir (kullanıcı görsün, isterse açsın).
VARSAYILANLAR = [
    ("ogretmen_max_gun", {"ogretmenler": "tumu", "deger": 4}, 100, True),
    ("ogretmen_min_saat", {"ogretmenler": "tumu", "haric": [], "deger": 3, "bos_gun_serbest": True}, 100, True),
    ("ogretmen_max_bosluk", {"deger": 4, "nobetci_ek": 0, "istisnalar": {}}, 95, True),
    ("sube_max_bosluk", {"subeler": "tumu", "deger": 0}, 100, True),
    ("ders_ayni_gun", {"min_gun": 1, "ardisik": True}, 95, True),
    ("ogretmen_max_saat", {"deger": 7, "dengeli": False, "istisnalar": {}}, 100, False),
    ("ogretmen_max_bosluk_gunluk", {"deger": 2, "istisnalar": {}}, 100, False),
]


def kapali_ozeti(kapali: dict, gunler: list[str]) -> str:
    parcalar = []
    for g in gunler:
        s = sorted(kapali.get(g, []))
        if not s:
            continue
        parcalar.append(f"{g} tüm gün" if len(s) >= 8 else f"{g} {_aralik(s)}")
    return ", ".join(parcalar) or "kapalı saat yok"


def _aralik(s: list[int]) -> str:
    out, bas, onceki = [], s[0], s[0]
    for x in s[1:] + [None]:
        if x is not None and x == onceki + 1:
            onceki = x
            continue
        out.append(f"{bas}" if bas == onceki else f"{bas}–{onceki}")
        if x is not None:
            bas = onceki = x
    return ",".join(out) + ". saat"


def _kimler(v, tumu="tüm öğretmenler") -> str:
    if v == "tumu" or v is None:
        return tumu
    v = list(v)
    return f"{len(v)} öğretmen" if len(v) > 3 else ", ".join(v)


def kapsam_ozeti(tur: str, k: dict, gunler: list[str]) -> str:
    """Kısıt satırında gösterilen tek satırlık kapsam açıklaması."""
    k = k or {}
    if tur in ("ogretmen_uygun_degil", "sube_uygun_degil", "derslik_uygun_degil"):
        kim = k.get("ogretmen") or k.get("sube") or k.get("derslik") or "?"
        return f"{kim}: {kapali_ozeti(k.get('kapali', {}), gunler)}"
    if tur == "ogretmen_max_gun":
        return f"{_kimler(k.get('ogretmenler'))}, en fazla {k.get('deger')} gün"
    if tur == "ogretmen_min_gun":
        return f"{_kimler(k.get('ogretmenler'))}, en az {k.get('deger')} gün"
    if tur == "ogretmen_min_saat":
        haric = k.get("haric") or []
        return (f"{_kimler(k.get('ogretmenler'))}, geldiği gün en az {k.get('deger')} saat (idareciler muaf"
                + (f"; ayrıca {', '.join(haric)} hariç)" if haric else ")"))
    if tur == "ogretmen_max_saat":
        ist = k.get("istisnalar") or {}
        return (f"tüm öğretmenler, günde en fazla {k.get('deger')} saat"
                + (", dengeli dağılım" if k.get("dengeli") else "")
                + (f"; {len(ist)} istisna" if ist else ""))
    if tur == "ogretmen_max_bosluk":
        ist = k.get("istisnalar") or {}
        return (f"tüm öğretmenler, haftada en fazla {k.get('deger')} boş saat"
                + (f" (nöbetçiye +{k['nobetci_ek']})" if k.get("nobetci_ek") else "")
                + (f"; {len(ist)} istisna" if ist else ""))
    if tur == "ogretmen_max_bosluk_gunluk":
        ist = k.get("istisnalar") or {}
        return (f"tüm öğretmenler, günde en fazla {k.get('deger')} boş saat (pencere)"
                + (f"; {len(ist)} istisna" if ist else ""))
    if tur == "ogretmen_gelmeli_gun":
        g = {t: x for t, x in (k.get("gunler") or {}).items() if x}
        if not g:
            return "öğretmen seçilmemiş"
        metin = "; ".join(f"{t}: {', '.join(x)}" for t, x in list(g.items())[:3])
        return metin + (f" … (+{len(g) - 3} öğretmen)" if len(g) > 3 else "") + " — boş gün olamaz"
    if tur == "ogle_arasi":
        return f"{k.get('sonra')}. ile {int(k.get('sonra', 6)) + 1}. ders arası öğle; iyileştirme puanı {k.get('agirlik')}"
    if tur == "sube_max_bosluk":
        return f"{_kimler(k.get('subeler'), 'tüm şubeler')}, haftada en fazla {k.get('deger')} boşluk"
    if tur == "tekil_ardisik":
        from .tekil import cift_metni
        return cift_metni(k)
    if tur == "ders_ayni_gun":
        return (f"blok parçaları arası ≥{k.get('min_gun', 1)} gün"
                + ("; aynı güne düşerse ardışık" if k.get("ardisik", True) else ""))
    return str(k)


def ogretmen_kapali(kisitlar, ad: str) -> dict[str, set[int]]:
    """Aktif %100 'uygun olmadığı zamanlar' kısıtlarından öğretmenin kapalı saatleri."""
    out: dict[str, set[int]] = {}
    for k in kisitlar:
        if k.tur == "ogretmen_uygun_degil" and k.aktif and (k.kapsam or {}).get("ogretmen") == ad:
            for g, s in (k.kapsam.get("kapali") or {}).items():
                out.setdefault(g, set()).update(int(x) for x in s)
    return out


def ogretmene_uygulananlar(kisitlar, ad: str, gunler: list[str]) -> list[dict]:
    """Öğretmen kategorisindeki genel kısıtlardan bu öğretmene uygulananlar ("uygun olmadığı zamanlar" hariç:
    o, ızgarada görünür). Satır: ad, kapsam özeti (sol listedeki gibi), öğretmene özel not, ağırlık, açık/kapalı."""
    sira = list(KATALOG)
    out = []
    for k in kisitlar:
        t = KATALOG.get(k.tur)
        if not t or t.kategori != "ogretmen" or k.tur == "ogretmen_uygun_degil":
            continue
        kp = k.kapsam or {}
        not_ = ""
        if k.tur in ("ogretmen_max_gun", "ogretmen_min_gun", "ogretmen_min_saat"):
            kimler = kp.get("ogretmenler")
            if kimler not in (None, "tumu") and ad not in kimler:
                continue
            if ad in (kp.get("haric") or []):
                not_ = "bu öğretmen hariç"
        elif k.tur == "ogretmen_gelmeli_gun":
            gun = (kp.get("gunler") or {}).get(ad)
            if not gun:
                continue
            not_ = f"bu öğretmen: {', '.join(gun)} boş gün olamaz"
        elif k.tur in ("ogretmen_max_saat", "ogretmen_max_bosluk", "ogretmen_max_bosluk_gunluk"):
            ist = kp.get("istisnalar") or {}
            if ad in ist:
                not_ = f"bu öğretmene özel sınır: {ist[ad]}"
        elif k.tur != "ogle_arasi":
            continue
        out.append({"pk": k.pk, "ad": t.ad, "ozet": kapsam_ozeti(k.tur, kp, gunler), "not": not_,
                    "agirlik": k.agirlik, "aktif": k.aktif, "fet": t.fet, "_s": sira.index(k.tur)})
    out.sort(key=lambda x: (x["_s"], x["pk"]))
    return out

# ---------------------------------------------------------------- form tabanlı kapsam düzenleme
# Alan türleri: sayi (tam sayı), evet (onay kutusu), kimler ("tumu" ya da ad listesi),
# liste (ad listesi), istisna ({ad: sayı}), gun_istisna ({ad: [gün, ...]}; satır başına öğretmen + gün). "kaynak": ogretmen | sube (seçenek listesi).

@dataclass(frozen=True)
class FormAlani:
    anahtar: str
    etiket: str
    tip: str
    kaynak: str = "ogretmen"
    en_az: int = 0
    en_cok: int | None = None      # None: gün/saat sayısına göre ("gun" / "saat") ya da sınırsız
    sinir: str = ""                # "gun" | "saat": en_cok çalışmadan alınır
    yardim: str = ""


FORM_ALANLARI: dict[str, list[FormAlani]] = {
    "ogretmen_max_gun": [
        FormAlani("deger", "En fazla gün", "sayi", en_az=1, sinir="gun", yardim="Öğretmen haftada en çok bu kadar gün okula gelir."),
        FormAlani("ogretmenler", "Uygulanacak öğretmenler", "kimler"),
    ],
    "ogretmen_min_gun": [
        FormAlani("deger", "En az gün", "sayi", en_az=1, sinir="gun", yardim="Öğretmen haftada en az bu kadar gün okula gelir."),
        FormAlani("ogretmenler", "Uygulanacak öğretmenler", "kimler"),
    ],
    "ogretmen_min_saat": [
        FormAlani("deger", "Geldiği gün en az ders", "sayi", en_az=1, sinir="saat"),
        FormAlani("bos_gun_serbest", "Boş gün serbest (hiç gelmediği gün sayılmaz)", "evet"),
        FormAlani("ogretmenler", "Uygulanacak öğretmenler", "kimler"),
        FormAlani("haric", "Hariç tutulanlar", "liste",
                  yardim="Hariç tutulan varsa FET'e her öğretmen için ayrı kısıt yazılır (ör. müdür)."),
    ],
    "ogretmen_max_saat": [
        FormAlani("deger", "Günde en fazla ders", "sayi", en_az=1, sinir="saat"),
        FormAlani("dengeli", "Dengeli dağılım", "evet"),
        FormAlani("istisnalar", "Öğretmene özel sınır", "istisna", en_az=1, sinir="saat",
                  yardim="Bu öğretmenlere genel sınır yerine buradaki değer uygulanır."),
    ],
    "ogretmen_max_bosluk": [
        FormAlani("deger", "Haftada en fazla boş saat", "sayi", en_az=0, en_cok=40),
        FormAlani("nobetci_ek", "Nöbetçiye ek boş saat", "sayi", en_az=0, en_cok=20),
        FormAlani("istisnalar", "Öğretmene özel sınır", "istisna", en_az=0, en_cok=40),
    ],
    "ogretmen_max_bosluk_gunluk": [
        FormAlani("deger", "Günde en fazla boş saat (pencere)", "sayi", en_az=0, sinir="saat",
                  yardim="Öğretmenin bir gündeki ilk ve son dersi arasındaki boş saat sayısı."),
        FormAlani("istisnalar", "Öğretmene özel sınır", "istisna", en_az=0, sinir="saat"),
    ],
    "ogretmen_gelmeli_gun": [
        FormAlani("gunler", "Öğretmen ve boş günü olamayacak gün", "gun_istisna",
                  yardim="Öğretmen bu gün okula gelir (en az 1 ders; geldiği gün en az ders kuralı ayrıca geçerli). "
                         "Birden çok gün için aynı öğretmeni yeniden ekleyin. Boş günü kalan günlerden FET seçer."),
    ],
    "ogle_arasi": [
        FormAlani("sonra", "Öğle arası bu dersten sonra", "sayi", en_az=1, sinir="saat"),
        FormAlani("agirlik", "İyileştirme puanı", "sayi", en_az=0, en_cok=100),
    ],
    "sube_max_bosluk": [
        FormAlani("deger", "Haftada en fazla boşluk", "sayi", en_az=0, en_cok=40),
        FormAlani("subeler", "Uygulanacak şubeler", "kimler", kaynak="sube"),
    ],
    "ders_ayni_gun": [
        FormAlani("min_gun", "Blok parçaları arası en az gün", "sayi", en_az=1, sinir="gun"),
        FormAlani("ardisik", "Aynı güne düşerse ardışık olsun", "evet"),
    ],
}


def varsayilan_kapsam(tur: str) -> dict:
    for t, kapsam, _, _ in VARSAYILANLAR:
        if t == tur:
            return dict(kapsam)
    out: dict = {}
    for a in FORM_ALANLARI.get(tur, []):
        out[a.anahtar] = {"sayi": a.en_az, "evet": False, "kimler": "tumu", "liste": [], "istisna": {},
                          "gun_istisna": {}}[a.tip]
    return out


def alan_siniri(a: FormAlani, gun_sayisi: int, saat_sayisi: int) -> int | None:
    return {"gun": gun_sayisi, "saat": saat_sayisi}.get(a.sinir, a.en_cok)


def _ad_listesi(degerler) -> list[str]:
    gorulen, out = set(), []
    for x in degerler:
        x = (x or "").strip()
        if x and x not in gorulen:
            gorulen.add(x)
            out.append(x)
    return out


def kapsam_formdan(tur: str, post, eski: dict, gun_sayisi: int, saat_sayisi: int,
                   gunler: list[str] | None = None) -> tuple[dict, list[str]]:
    """Form alanlarından kapsamı kurar; şemada olmayan eski anahtarlar korunur. Döndürür: (kapsam, hatalar)."""
    kapsam = dict(eski or {})
    hatalar = []
    for a in FORM_ALANLARI[tur]:
        ad = f"k_{a.anahtar}"
        ust = alan_siniri(a, gun_sayisi, saat_sayisi)
        aralik = f"{a.en_az}–{ust}" if ust is not None else f"en az {a.en_az}"
        if a.tip == "sayi":
            try:
                v = int(post.get(ad, ""))
            except ValueError:
                hatalar.append(f"{a.etiket}: sayı girin.")
                continue
            if v < a.en_az or (ust is not None and v > ust):
                hatalar.append(f"{a.etiket}: {aralik} arasında olmalı.")
                continue
            kapsam[a.anahtar] = v
        elif a.tip == "evet":
            kapsam[a.anahtar] = bool(post.get(ad))
        elif a.tip == "kimler":
            if post.get(ad + "_mod") == "tumu":
                kapsam[a.anahtar] = "tumu"
            else:
                secili = _ad_listesi(post.getlist(ad))
                if not secili:
                    hatalar.append(f"{a.etiket}: en az bir seçim yapın ya da 'Tümü'nü seçin.")
                    continue
                kapsam[a.anahtar] = secili
        elif a.tip == "liste":
            kapsam[a.anahtar] = _ad_listesi(post.getlist(ad))
        elif a.tip == "istisna":
            out = {}
            for kim, deger in zip(post.getlist(ad + "_ad"), post.getlist(ad + "_deger")):
                kim = (kim or "").strip()
                if not kim:
                    continue
                try:
                    v = int(deger)
                except ValueError:
                    hatalar.append(f"{a.etiket} · {kim}: sayı girin.")
                    continue
                if v < a.en_az or (ust is not None and v > ust):
                    hatalar.append(f"{a.etiket} · {kim}: {aralik} arasında olmalı.")
                    continue
                if kim in out:
                    hatalar.append(f"{a.etiket}: {kim} iki kez yazılmış.")
                    continue
                out[kim] = v
            kapsam[a.anahtar] = out
        elif a.tip == "gun_istisna":
            out: dict[str, list[str]] = {}
            for kim, gun in zip(post.getlist(ad + "_ad"), post.getlist(ad + "_gun")):
                kim, gun = (kim or "").strip(), (gun or "").strip()
                if not kim:
                    continue
                if gunler is not None and gun not in gunler:
                    hatalar.append(f"{a.etiket} · {kim}: gün seçin.")
                    continue
                if gun not in out.setdefault(kim, []):
                    out[kim].append(gun)
            if gunler is not None:
                out = {k: sorted(v, key=gunler.index) for k, v in out.items()}
            kapsam[a.anahtar] = out
    return kapsam, hatalar
