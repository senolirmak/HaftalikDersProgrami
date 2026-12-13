from django.core.management.base import BaseCommand

from timetablekopru.services.okul_kaydi import okul_aktar
from timetableprogram.okul_yonetim import AktarimHatasi


class Command(BaseCommand):
    help = "Okul Yönetim'deki OkulBilgi kayıtlarını (salt okuma) yerel Okul tablosuna aktarır: ad, kod, aktif eğitim yılı ve dönem."

    def handle(self, *a, **k):
        try:
            for okul, yeni in okul_aktar():
                self.stdout.write(f"{'Eklendi' if yeni else 'Güncellendi'}: {okul.okul_kodu} {okul.ad} · {okul.egitim_yili} {okul.donem}")
        except AktarimHatasi as e:
            self.stderr.write(str(e))
