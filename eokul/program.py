"""
Seçilen FET çözümünden E-Okul (OOK11002) haftalık ders programını üretir.

Kaynak, fet-cl'in tam çözümüdür (timetableprogram.timetable.sonuclar). FET'teki ders adları E-Okul ders
adlarıyla aynı olduğundan eşleştirme tablosuna gerek yoktur:
  - ad, şubenin sınıf düzeyindeki E-Okul ders listesinde varsa o kod,
  - "SEÇMELİ ..." ile başlıyorsa 9999 (E-Okul'da 11-12 alan dersleri ve seçmeliler tek kod),
  - ikisi de değilse ÖZEL_ESLESTIRME'ye bakılır, yoksa hata.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from timetableprogram.timetable.sonuclar import YukluCozum, ders_rengi, program_kur

from .kodlar import DERSLER, SUBELER

# FET gün adı -> E-Okul alan kimliklerindeki yazım (#dgListe_ddlDersAdi<Gün>_<saat>)
GUN_KIMLIKLERI = {"Pazartesi": "Pazartesi", "Salı": "Sali", "Çarşamba": "Carsamba",
                  "Perşembe": "Persembe", "Cuma": "Cuma"}
GUNLER = list(GUN_KIMLIKLERI.values())
SAAT = 8
BOS = "-1"
SECMELI_KODU = "9999"

# Adı E-Okul listesinde birebir geçmeyen ve SEÇMELİ ile başlamayan dersler için: {FET ders adı: kod}
OZEL_ESLESTIRME: dict[str, str] = {}


def _buyuk(s: str) -> str:
    return " ".join(s.replace("i", "İ").replace("ı", "I").upper().split())


def ders_kodu(ders: str, duzey: int) -> str | None:
    if ders in OZEL_ESLESTIRME:
        return OZEL_ESLESTIRME[ders]
    ad = _buyuk(ders)
    for kod, eokul_adi in DERSLER.get(duzey, {}).items():
        if _buyuk(eokul_adi) == ad:
            return kod
    if ad.startswith("SEÇMELİ"):
        return SECMELI_KODU
    return None


def sube_duzeyi(sube: str) -> int | None:
    try:
        return int(sube.split("/")[0])
    except ValueError:
        return None


@dataclass
class Saat:
    kod: str
    dersler: list[str]          # FET ders adları (aynı saatte birden çok seçmeli olabilir)
    ogretmenler: list[str]
    odalar: list[str]


@dataclass
class SubeProgrami:
    sube: str
    sube_kodu: str | None
    duzey: int | None
    gunler: dict[str, list[Saat | None]]   # E-Okul gün kimliği -> 8 saat

    def kodlar(self) -> dict[str, list[str]]:
        """programgir'in beklediği biçim: {gün: [8 ders kodu, boşsa "-1"]}"""
        return {g: [s.kod if s else BOS for s in saatler] for g, saatler in self.gunler.items()}

    def ders_adi(self, kod: str) -> str:
        return DERSLER.get(self.duzey, {}).get(kod, "")

    @property
    def satirlar(self):
        """Şablon için: [(FET gün adı, [(Saat|None, E-Okul ders adı, renk), ...]), ...]"""
        adlar = {v: k for k, v in GUN_KIMLIKLERI.items()}
        return [(adlar[g], [(s, self.ders_adi(s.kod), ders_rengi(s.dersler[0])) if s else (None, "", "")
                            for s in saatler])
                for g, saatler in self.gunler.items()]

    @property
    def ders_saati(self) -> int:
        return sum(1 for saatler in self.gunler.values() for s in saatler if s)


@dataclass
class EokulProgrami:
    cozum: YukluCozum
    subeler: dict[str, SubeProgrami] = field(default_factory=dict)
    hatalar: list[str] = field(default_factory=list)

    @property
    def gecerli(self) -> bool:
        return not self.hatalar

    def kodlar(self) -> dict[str, dict[str, list[str]]]:
        return {s: p.kodlar() for s, p in self.subeler.items()}

    @property
    def duzeyler(self) -> list[tuple[int | None, list[str]]]:
        """Şube seçimi için: [(sınıf düzeyi, [şubeler]), ...] düzey sırasıyla."""
        gruplar: dict[int | None, list[str]] = {}
        for s, p in self.subeler.items():
            gruplar.setdefault(p.duzey, []).append(s)
        return sorted(gruplar.items(), key=lambda x: (x[0] is None, x[0] or 0))


def _sube_sirasi(s: str):
    d = sube_duzeyi(s)
    return (d if d is not None else 99, s)


def program_olustur(y: YukluCozum) -> EokulProgrami:
    v = y.veri
    sonuc = EokulProgrami(cozum=y)

    bilinmeyen_gun = [g for g in v.gunler if g not in GUN_KIMLIKLERI]
    if bilinmeyen_gun or len(v.gunler) != len(GUNLER):
        sonuc.hatalar.append(f"FET günleri E-Okul ile uyuşmuyor: {v.gunler}")
    if len(v.saatler) != SAAT:
        sonuc.hatalar.append(f"FET'te günde {len(v.saatler)} saat var, E-Okul {SAAT} saat bekliyor")
    if sonuc.hatalar:
        return sonuc

    for sube in sorted(y.siniflar, key=_sube_sirasi):
        duzey = sube_duzeyi(sube)
        if sube not in SUBELER:
            sonuc.hatalar.append(f"{sube}: E-Okul şube listesinde yok")
        if duzey not in DERSLER:
            sonuc.hatalar.append(f"{sube}: sınıf düzeyi E-Okul ders listesinde yok")
            continue
        izinli = DERSLER[duzey]
        p = program_kur(y, "sinif", sube)
        gunler: dict[str, list[Saat | None]] = {GUN_KIMLIKLERI[g]: [] for g in v.gunler}
        for h, (saat_adi, hucreler) in enumerate(p.satirlar):
            for gun, hucre in zip(v.gunler, hucreler):
                girdiler = [x for x in ([hucre] + hucre.ekler)
                            if x.durum in ("ders", "cakisma")]
                if not girdiler:
                    gunler[GUN_KIMLIKLERI[gun]].append(None)
                    continue
                kodlar = set()
                for x in girdiler:
                    kod = ders_kodu(x.ders, duzey)
                    if kod is None:
                        sonuc.hatalar.append(f"{sube} {gun} {h + 1}. saat: '{x.ders}' için E-Okul kodu "
                                             f"bulunamadı (eokul/program.py OZEL_ESLESTIRME)")
                    elif kod not in izinli:
                        sonuc.hatalar.append(f"{sube} {gun} {h + 1}. saat: '{x.ders}' -> {kod} "
                                             f"bu sınıf düzeyinde E-Okul'da yok")
                    else:
                        kodlar.add(kod)
                if len(kodlar) > 1:
                    sonuc.hatalar.append(f"{sube} {gun} {h + 1}. saat: aynı saatte farklı E-Okul kodları "
                                         f"{sorted(kodlar)} ({', '.join(x.ders for x in girdiler)})")
                gunler[GUN_KIMLIKLERI[gun]].append(Saat(
                    kod=min(kodlar) if kodlar else BOS,
                    dersler=sorted({x.ders for x in girdiler}),
                    ogretmenler=sorted({t for x in girdiler for t in x.ogretmenler}),
                    odalar=sorted({o for x in girdiler for o in x.odalar}),
                ) if kodlar else None)
        sonuc.subeler[sube] = SubeProgrami(sube, SUBELER.get(sube), duzey, gunler)

    eksik = sorted(set(SUBELER) - set(sonuc.subeler), key=_sube_sirasi)
    if eksik:
        sonuc.hatalar.append(f"E-Okul'da olup FET çözümünde olmayan şubeler: {', '.join(eksik)}")
    return sonuc


def excel_yaz(ep: EokulProgrami, cikti) -> int:
    """Kontrol listesi: bir satır = şube + saat."""
    import openpyxl
    from openpyxl.styles import Font

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Program"
    ws.append(["Şube", "Şube Kodu", "Gün", "Saat", "FET Ders", "E-Okul Kodu", "E-Okul Ders Adı",
               "Öğretmen(ler)", "Derslik"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for sube, p in ep.subeler.items():
        for gun, saatler in p.satirlar:
            for i, (s, ad, _) in enumerate(saatler, 1):
                if s:
                    ws.append([sube, p.sube_kodu, gun, i, " + ".join(s.dersler), s.kod, ad,
                               ", ".join(s.ogretmenler), ", ".join(s.odalar)])
    for col, g in zip("ABCDEFGHI", [7, 11, 11, 6, 40, 12, 40, 50, 12]):
        ws.column_dimensions[col].width = g
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(cikti)
    return ws.max_row - 1
