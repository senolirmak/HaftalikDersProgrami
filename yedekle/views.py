"""Veritabanı yedekleme sayfaları: yedek al, listele, indir, geri yükle, sil. Çalışmaya bağlı değildir."""
from django.conf import settings
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render

from . import servis as YD


def yedekleme(request):
    """Yedekleme sayfası: veritabanı / tam yedek al, doğrula, indir, geri yükle, sil, eskileri temizle."""
    if request.method == "POST":
        islem = request.POST.get("islem")
        if islem == "al":
            try:
                yol = YD.al()
            except YD.YedekHatasi as e:
                messages.error(request, f"Yedek alınamadı: {e}")
            else:
                messages.success(request, f"Yedek alındı: {yol.name}")
        elif islem == "tam":
            try:
                yol = YD.tam_al()
            except YD.YedekHatasi as e:
                messages.error(request, f"Tam yedek alınamadı: {e}")
            else:
                messages.success(request, f"Tam yedek alındı: {yol.name}")
        elif islem == "kopyala":
            if not YD.kopya_hedefleri():
                messages.error(request, "Kopya hedefi tanımlı değil: .env içine YEDEK_KOPYA_DIZINI (USB) ve/veya YEDEK_KOPYA_SSH yazın.")
            for r in YD.kopyala():
                if r["hata"]:
                    messages.error(request, r["hata"])
                else:
                    messages.success(request, f"{r['hedef']}: {r['kopyalanan']} yedek kopyalandı.")
        elif islem == "yukle_dosya":
            dosya = request.FILES.get("yedek")
            if not dosya:
                messages.error(request, "Yüklenecek dosyayı seçin.")
            else:
                try:
                    yol, r = YD.yukle_dosya(dosya.chunks())
                except YD.YedekHatasi as e:
                    messages.error(request, f"Yedek yüklenemedi ({dosya.name}): {e}")
                else:
                    messages.success(request, f"Yedek yüklendi ve doğrulandı: {yol.name} ({'tam yedek' if r['tur'] == 'tam' else 'veritabanı'}). "
                                              "Geri yüklemek için listeden seçip YÜKLE onayını verin.")
        elif islem == "dogrula":
            ad = request.POST.get("ad", "")
            try:
                r = YD.dogrula(ad)
            except YD.YedekHatasi as e:
                messages.error(request, f"{ad} doğrulanamadı: {e}")
            else:
                ek = ", ".join(f"{k}: {v} dosya" for k, v in r["dosyalar"].items())
                messages.success(request, f"{ad} sağlam: veritabanı dökümü {r['db_boyut']} bayt" + (f"; {ek}" if ek else "") + ".")
        elif islem == "temizle":
            try:
                n = int(request.POST.get("sakla", ""))
                silinen = YD.temizle(n)
            except (ValueError, YD.YedekHatasi) as e:
                messages.error(request, f"Temizlenemedi: {e}")
            else:
                messages.success(request, f"{len(silinen)} eski yedek silindi (her türden en yeni {n} kaldı).")
        elif islem == "yukle":
            ad = request.POST.get("ad", "")
            if request.POST.get("onay") != "YÜKLE":
                messages.error(request, "Geri yükleme için onay kutusuna YÜKLE yazılmalı.")
            else:
                try:
                    oncesi = YD.geri_yukle(ad)
                except YD.YedekHatasi as e:
                    messages.error(request, f"Geri yüklenemedi: {e}")
                else:
                    messages.success(request, f"{ad} geri yüklendi. Önceki veri {oncesi.name} olarak saklandı.")
        elif islem == "sil":
            ad = request.POST.get("ad", "")
            if YD.sil(ad):
                messages.success(request, f"Yedek silindi: {ad}")
            else:
                messages.error(request, "Yedek bulunamadı.")
        return redirect("yedekle:yedekleme")
    yedekler = YD.listele()
    return render(request, "yedekleme.html", {
        "yedekler": yedekler, "kopya_hedefleri": YD.kopya_hedefleri(), "durum": YD.durum_oku(), "zamanlayici": YD.zamanlayici_durumu(), "sakla": settings.YEDEK_SAKLA, "dosyalar": [a for a, _ in YD._dosya_listesi()], "motor": YD.motor(), "dizin": YD.dizin(), "konteyner": settings.DB_KONTEYNER,
        "toplam_boyut": sum(y["boyut"] for y in yedekler)})


def yedek_indir(request, ad):
    yol = YD.yol(ad)
    if not yol:
        raise Http404("Yedek bulunamadı.")
    return FileResponse(open(yol, "rb"), as_attachment=True, filename=yol.name)
