"""Adres dönüştürücüsü: çalışma adreste kısa adıyla (aralik-2026-program) görünür; görünüm yine çalışma numarasını (pk) alır.
Eski numaralı adresler (/13/...) de çalışır."""
import re


class CalismaDonusturucu:
    regex = r"[0-9]+|[a-z0-9]+(?:-[a-z0-9]+)*"

    def to_python(self, deger: str) -> int:
        from .models import Calisma
        if deger.isdigit():
            return int(deger)
        pk = Calisma.objects.filter(kisa_ad=deger).values_list("pk", flat=True).first()
        if pk is None:
            raise ValueError(deger)          # çözümleyici sıradaki desene geçer; sonunda 404
        return pk

    def to_url(self, deger) -> str:
        from .models import Calisma
        if isinstance(deger, str) and not deger.isdigit():
            return deger
        ad = Calisma.objects.filter(pk=int(deger)).values_list("kisa_ad", flat=True).first()
        return ad or str(int(deger))
