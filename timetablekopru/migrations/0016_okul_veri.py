from django.db import migrations


def okullari_bagla(apps, schema_editor):
    """Mevcut çalışmaları kurum adına göre bir Okul kaydına bağlar (okul kodu timetablekopru_okul_aktar ile tamamlanır)."""
    Okul, Calisma = apps.get_model("timetablekopru", "Okul"), apps.get_model("timetablekopru", "Calisma")
    for c in Calisma.objects.filter(okul__isnull=True):
        okul, _ = Okul.objects.get_or_create(ad=c.kurum_adi.strip() or "Okul")
        c.okul = okul
        c.save(update_fields=["okul"])


class Migration(migrations.Migration):
    dependencies = [("timetablekopru", "0015_okul")]
    operations = [migrations.RunPython(okullari_bagla, migrations.RunPython.noop)]
