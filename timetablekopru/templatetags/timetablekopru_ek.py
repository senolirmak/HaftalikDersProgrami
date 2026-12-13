from django import template

register = template.Library()


@register.filter
def get_item(d, k):
    try:
        return d.get(k)
    except AttributeError:
        return None


@register.filter
def index(lst, i):
    try:
        return lst[int(i)]
    except (IndexError, TypeError, ValueError):
        return None


@register.simple_tag
def surumlu_static(yol: str) -> str:
    """Statik dosya adresi + değişim zamanı (?v=...): dosya değişince tarayıcı önbelleği kendiliğinden yenilenir."""
    from django.contrib.staticfiles import finders
    from django.templatetags.static import static
    bulunan = finders.find(yol)
    try:
        from pathlib import Path
        surum = int(Path(bulunan).stat().st_mtime) if bulunan else 0
    except OSError:
        surum = 0
    return f"{static(yol)}?v={surum}"


# kısıt / nöbet / özel ayar sayfaları: iyileştirme sürerken değişikliğin ona yansımayacağı uyarılır
AYAR_SAYFALARI = {"ana", "ogretmenler", "dersler", "atama_ogretmen", "atama_sube", "kisitlar", "ozel"}


@register.simple_tag
def iyilestirme_suren(calisma, request):
    if getattr(getattr(request, "resolver_match", None), "url_name", "") not in AYAR_SAYFALARI:
        return []
    from timetablekopru.services.iyilestirme import calisma_iyilestirmesi_suren
    return calisma_iyilestirmesi_suren(calisma)


@register.filter
def is_gunluk(metin: str):
    """İyileştirme işi günlüğünü satır türüne göre renklendirir (adım başlığı, tur, iyileşme, sonuç, hata).
    Metin önce kaçışlanır; yalnız sabit sınıflı <span>/<div> eklenir."""
    import re

    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    cikti = []
    for satir in (metin or "").splitlines():
        e = escape(satir)
        s = satir.strip()
        if not s:
            sinif = "bos"
        elif re.match(r"^(CommandError|Traceback|.*Error: )", s):
            sinif = "hata"
        elif re.match(r"^(Amaç|Sıra):", s):
            sinif = "ust"
        elif re.match(r"^\[\d+/\d+\]", s):
            sinif = "adim"
        elif re.match(r"^(LNS:|Keşif \d+/\d+)", s):
            sinif = "bilgi"
        elif re.match(r"^tur \d+:", s):
            m = re.match(r"^(tur \d+)(: )(\d+/\d+)( çözüldü, )(.*)$", s)
            sinif = "yok" if "iyileşme yok" in s else "iyi"
            if m:
                bosluk = escape(satir[:len(satir) - len(satir.lstrip())])
                e = (f'{bosluk}<span class="g-tur">{escape(m.group(1))}</span>{escape(m.group(2))}'
                     f'<span class="g-oran">{escape(m.group(3))}</span>{escape(m.group(4))}{escape(m.group(5))}')
        elif s.startswith("→"):
            sinif = "sonuc-ok" if "iyilesti" in s else "sonuc-yok"
        elif s.startswith("Özet:"):
            sinif = "ozet"
        elif s.startswith("Durum:"):
            sinif = "sonuc-ok" if "basarili" in s else "hata"
        elif s.startswith(("Yeni çözüm", "FET kilitli")):
            sinif = "sonuc-ok" if s.startswith("Yeni") else "bilgi"
        elif s.startswith(("Not:", "İyileşme yok")):
            sinif = "yok"
        else:
            sinif = "duz"
        cikti.append(f'<span class="g g-{sinif}">{e}</span>')
    return mark_safe("".join(cikti))


@register.filter
def aktif_say(isler):
    """Sürmekte ya da içe alınmayı bekleyen iyileştirme işi sayısı."""
    return sum(1 for i in isler if i.get("aktif"))


@register.filter
def gecmis_say(isler):
    """Tabloya alınmış, iyileşme sağlamamış ya da hata vermiş (geçmiş) iyileştirme işi sayısı."""
    return sum(1 for i in isler if not i.get("aktif"))


@register.simple_tag
def resmi_baslik():
    """Resmi yazı başlığı (satırlar <br> ile): .env OKUL_BASLIK ('|' ayraçlı); boşsa 'T.C.' + Okul kaydındaki ad."""
    from django.conf import settings
    from django.utils.html import format_html_join
    from django.utils.safestring import mark_safe
    satirlar = [x.strip() for x in (getattr(settings, "OKUL_BASLIK", "") or "").split("|") if x.strip()]
    if not satirlar:
        from timetablekopru.models import Okul
        o = Okul.objects.order_by("id").first()
        satirlar = ["T.C.", (o.ad if o else "OKUL ADI").replace("i", "İ").replace("ı", "I").upper()]
    return format_html_join(mark_safe("<br>"), "{}", ((x,) for x in satirlar))
