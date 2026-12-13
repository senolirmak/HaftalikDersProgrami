from django.db import migrations, models


def doldur(apps, schema_editor):
    from django.utils.text import slugify
    Calisma = apps.get_model("timetablekopru", "Calisma")
    kullanilan = set()
    cevir = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    for c in Calisma.objects.order_by("pk"):
        taban = slugify(c.ad.translate(cevir).replace("_", "-"))[:50].strip("-") or "calisma"
        if taban.isdigit():
            taban = f"calisma-{taban}"
        ad, n = taban, 1
        while ad in kullanilan:
            n += 1
            ad = f"{taban}-{n}"
        kullanilan.add(ad)
        c.kisa_ad = ad
        c.save(update_fields=["kisa_ad"])


class Migration(migrations.Migration):

    dependencies = [
        ('timetablekopru', '0018_yer_tutucu_turu_kaldir'),
    ]

    operations = [
        migrations.AddField(
            model_name='calisma',
            name='kisa_ad',
            field=models.SlugField(blank=True, db_index=False, default='', max_length=60, verbose_name='Adres adı'),
            preserve_default=False,
        ),
        migrations.RunPython(doldur, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='calisma',
            name='kisa_ad',
            field=models.SlugField(blank=True, max_length=60, unique=True, verbose_name='Adres adı'),
        ),
    ]
