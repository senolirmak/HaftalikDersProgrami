"""E-Okul OOK11002 sayfasından alınan sabit tablolar (eokulhaftalik projesinden taşındı)."""

# E-Okul OOK11002 ders listelerinden çıkarıldı: sınıf düzeyi -> {ders kodu: ders adı}
# Aynı sınıf düzeyindeki tüm şubelerde liste aynı (11 ABC/DEFG/H, 12 ABC/DEFG/H
# sayfaları karşılaştırıldı).
# "-1" = boş saat
DERSLER = {
    9: {
        "1020": "DİN KÜLTÜRÜ VE AHLÂK BİLGİSİ",
        "1025": "TARİH",
        "1035": "COĞRAFYA",
        "1040": "MATEMATİK",
        "1045": "FİZİK",
        "1050": "KİMYA",
        "1055": "BİYOLOJİ",
        "1070": "YABANCI DİL",
        "1076": "BEDEN EĞİTİMİ VE SPOR",
        "1086": "SAĞLIK BİLGİSİ VE TRAFİK KÜLTÜRÜ",
        "4706": "REHBERLİK VE YÖNLENDİRME",
        "6578": "TÜRK DİLİ VE EDEBİYATI",
        "6988": "GÖRSEL SANATLAR/MÜZİK",
        "9999": "SEÇMELİ DERS",
    },
    10: {
        "1020": "DİN KÜLTÜRÜ VE AHLÂK BİLGİSİ",
        "1025": "TARİH",
        "1035": "COĞRAFYA",
        "1040": "MATEMATİK",
        "1045": "FİZİK",
        "1050": "KİMYA",
        "1055": "BİYOLOJİ",
        "1065": "FELSEFE",
        "1070": "YABANCI DİL",
        "1076": "BEDEN EĞİTİMİ VE SPOR",
        "4706": "REHBERLİK VE YÖNLENDİRME",
        "6578": "TÜRK DİLİ VE EDEBİYATI",
        "6988": "GÖRSEL SANATLAR/MÜZİK",
        "9999": "SEÇMELİ DERS",
    },
    11: {
        "1020": "DİN KÜLTÜRÜ VE AHLÂK BİLGİSİ",
        "1025": "TARİH",
        "1065": "FELSEFE",
        "1070": "YABANCI DİL",
        "1076": "BEDEN EĞİTİMİ VE SPOR",
        "4706": "REHBERLİK VE YÖNLENDİRME",
        "6578": "TÜRK DİLİ VE EDEBİYATI",
        "6988": "GÖRSEL SANATLAR/MÜZİK",
        "9999": "SEÇMELİ DERS",
    },
    12: {
        "1020": "DİN KÜLTÜRÜ VE AHLÂK BİLGİSİ",
        "1030": "T.C. İNKILÂP TARİHİ VE ATATÜRKÇÜLÜK",
        "1070": "YABANCI DİL",
        "1077": "BEDEN EĞİTİMİ VE SPOR/GÖRSEL SANATLAR/MÜZİK",
        "4706": "REHBERLİK VE YÖNLENDİRME",
        "6578": "TÜRK DİLİ VE EDEBİYATI",
        "9999": "SEÇMELİ DERS",
    },
}


def sube_dersleri(sube):
    """'10/A' gibi şube adı için {ders kodu: ders adı} döndürür."""
    return DERSLER[int(sube.split("/")[0])]


# E-Okul OOK11002 şube listesinden çıkarıldı: "sınıf/şube" -> şube kodu
SUBELER = {
    "9/A": "11521963",
    "9/B": "11601059",
    "9/C": "11538964",
    "9/D": "11615347",
    "9/E": "11682323",
    "9/F": "11767987",
    "9/G": "11725432",
    "10/A": "11510132",
    "10/B": "11601041",
    "10/C": "11534880",
    "10/D": "11631361",
    "10/E": "11510145",
    "10/F": "11706836",
    "11/A": "11536906",
    "11/B": "11647716",
    "11/C": "11521982",
    "11/D": "11724768",
    "11/E": "11696806",
    "11/F": "11542961",
    "11/G": "11654306",
    "11/H": "11627284",
    "12/A": "11546911",
    "12/B": "11511116",
    "12/C": "11511173",
    "12/D": "11560667",
    "12/E": "11580021",
    "12/F": "11538063",
    "12/G": "11564619",
    "12/H": "11541204",
}
