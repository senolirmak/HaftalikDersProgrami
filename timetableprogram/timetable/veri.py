"""
.fet dosyasını okuma / yazma.

XML ağacı (``TimetableVeri.agac``) olduğu gibi saklanır; böylece dosya değiştirilip
tekrar yazıldığında FET'in bildiği ama burada modellenmeyen hiçbir alan kaybolmaz.
Dataclass'lar yalnızca analiz ve raporlama için okunabilir bir görünüm sunar.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

KOPRU_ONEKI = "okul-kopru:"

def _metin(e: ET.Element | None, etiket: str, varsayilan: str = "") -> str:
    if e is None:
        return varsayilan
    alt = e.find(etiket)
    if alt is None or alt.text is None:
        return varsayilan
    return alt.text.strip()


def kopru_coz(yorum: str) -> list[tuple[str, str, str]]:
    """'okul-kopru:[["ÖĞRETMEN", "SINIF", "DERS"], ...]' -> [(öğretmen, sınıf, ders), ...]"""
    if not yorum or not yorum.startswith(KOPRU_ONEKI):
        return []
    try:
        return [tuple(x) for x in json.loads(yorum[len(KOPRU_ONEKI):])]
    except (json.JSONDecodeError, TypeError, ValueError):
        return []


def kopru_yaz(kayitlar: list[tuple[str, str, str]]) -> str:
    return KOPRU_ONEKI + json.dumps([list(k) for k in kayitlar], ensure_ascii=False)


@dataclass
class Etkinlik:
    id: int
    ogretmenler: list[str]
    ders: str
    ogrenciler: list[str]
    sure: int
    toplam_sure: int
    grup_id: int
    aktif: bool
    etiketler: list[str]
    yorum: str
    eleman: ET.Element = field(repr=False)

    @property
    def kopru(self) -> list[tuple[str, str, str]]:
        return kopru_coz(self.yorum)

    def kisa(self) -> str:
        return (f"#{self.id} {','.join(self.ogretmenler) or '-'} | {self.ders} | "
                f"{','.join(self.ogrenciler) or '-'} | {self.sure} saat")


@dataclass
class Kisit:
    tur: str
    agirlik: float
    aktif: bool
    eleman: ET.Element = field(repr=False)

    def deger(self, etiket: str, varsayilan: str = "") -> str:
        return _metin(self.eleman, etiket, varsayilan)


@dataclass
class TimetableVeri:
    yol: Path
    agac: ET.ElementTree = field(repr=False)
    gunler: list[str]
    saatler: list[str]
    dersler: list[str]
    ogretmenler: list[str]
    yillar: dict[str, list[str]]          # "9. Sınıf" -> ["9/A", ...]
    gruplar: dict[str, list[str]]         # "9/A" -> alt gruplar (yoksa [])
    etkinlikler: list[Etkinlik]
    zaman_kisitlari: list[Kisit]
    mekan_kisitlari: list[Kisit]

    @property
    def kok(self) -> ET.Element:
        return self.agac.getroot()

    @property
    def slot_sayisi(self) -> int:
        return len(self.gunler) * len(self.saatler)

    @property
    def aktif_etkinlikler(self) -> list[Etkinlik]:
        return [e for e in self.etkinlikler if e.aktif]

    def etkinlik(self, id_: int) -> Etkinlik | None:
        return self._etkinlik_idx.get(id_)

    def __post_init__(self):
        self._etkinlik_idx = {e.id: e for e in self.etkinlikler}

    def ogrenci_siniflari(self, ad: str) -> list[str]:
        """Öğrenci kümesi adını (yıl/grup/alt grup) sınıf (grup) listesine çevirir."""
        if ad in self.yillar:
            return list(self.yillar[ad])
        if ad in self.gruplar:
            return [ad]
        for g, altlar in self.gruplar.items():
            if ad in altlar:
                return [g]
        return [ad]

    def kisitlar(self, tur: str, sadece_aktif: bool = True) -> list[Kisit]:
        return [k for k in self.zaman_kisitlari + self.mekan_kisitlari
                if k.tur == tur and (k.aktif or not sadece_aktif)]

    def kaydet(self, yol: str | Path) -> Path:
        yol = Path(yol)
        ET.indent(self.agac, space="  ")
        self.agac.write(yol, encoding="UTF-8", xml_declaration=True)
        return yol


def oku(yol: str | Path) -> TimetableVeri:
    yol = Path(yol)
    return _olustur(yol, ET.parse(yol))


def yenile(veri: TimetableVeri) -> TimetableVeri:
    """XML ağacı değiştirildikten sonra (etkinlik/kısıt silme vb.) görünümü yeniden kurar."""
    return _olustur(veri.yol, veri.agac)


def _olustur(yol: Path, agac: ET.ElementTree) -> TimetableVeri:
    kok = agac.getroot()

    gunler = [_metin(d, "Name") for d in kok.findall("Days_List/Day")]
    saatler = [_metin(h, "Name") for h in kok.findall("Hours_List/Hour")]
    dersler = [_metin(s, "Name") for s in kok.findall("Subjects_List/Subject")]
    ogretmenler = [_metin(t, "Name") for t in kok.findall("Teachers_List/Teacher")]

    yillar: dict[str, list[str]] = {}
    gruplar: dict[str, list[str]] = {}
    for y in kok.findall("Students_List/Year"):
        yad = _metin(y, "Name")
        yillar[yad] = []
        for g in y.findall("Group"):
            gad = _metin(g, "Name")
            yillar[yad].append(gad)
            gruplar[gad] = [_metin(s, "Name") for s in g.findall("Subgroup")]

    etkinlikler = []
    for a in kok.findall("Activities_List/Activity"):
        etkinlikler.append(Etkinlik(
            id=int(_metin(a, "Id", "0")),
            ogretmenler=[t.text.strip() for t in a.findall("Teacher") if t.text],
            ders=_metin(a, "Subject"),
            ogrenciler=[s.text.strip() for s in a.findall("Students") if s.text],
            sure=int(_metin(a, "Duration", "1")),
            toplam_sure=int(_metin(a, "Total_Duration", "1")),
            grup_id=int(_metin(a, "Activity_Group_Id", "0")),
            aktif=_metin(a, "Active", "true") == "true",
            etiketler=[t.text.strip() for t in a.findall("Activity_Tag") if t.text],
            yorum=_metin(a, "Comments"),
            eleman=a,
        ))

    def kisitlari_oku(liste: str) -> list[Kisit]:
        return [Kisit(tur=k.tag,
                      agirlik=float(_metin(k, "Weight_Percentage", "100")),
                      aktif=_metin(k, "Active", "true") == "true",
                      eleman=k)
                for k in kok.findall(f"{liste}/*")]

    return TimetableVeri(
        yol=yol, agac=agac, gunler=gunler, saatler=saatler, dersler=dersler,
        ogretmenler=ogretmenler, yillar=yillar, gruplar=gruplar,
        etkinlikler=etkinlikler,
        zaman_kisitlari=kisitlari_oku("Time_Constraints_List"),
        mekan_kisitlari=kisitlari_oku("Space_Constraints_List"),
    )
