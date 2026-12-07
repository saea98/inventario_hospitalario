from django.db import migrations, models


def seed_defaults(apps, schema_editor):
    Almacen = apps.get_model('inventario', 'Almacen')
    UbicacionAlmacen = apps.get_model('inventario', 'UbicacionAlmacen')
    pares = (
        ('XXXX010101', 'staging'),
        ('vallejo', 'Staging_vallejo'),
    )
    for alm_codigo, ubi_codigo in pares:
        alm = Almacen.objects.filter(codigo=alm_codigo).first()
        if not alm:
            continue
        ubi = (
            UbicacionAlmacen.objects.filter(almacen=alm, codigo__iexact=ubi_codigo).first()
            or UbicacionAlmacen.objects.filter(almacen=alm, codigo__iexact=ubi_codigo.lower()).first()
        )
        if not ubi:
            continue
        UbicacionAlmacen.objects.filter(almacen=alm, es_default_entrada=True).update(
            es_default_entrada=False
        )
        ubi.es_default_entrada = True
        ubi.save(update_fields=['es_default_entrada'])


def unseed_defaults(apps, schema_editor):
    UbicacionAlmacen = apps.get_model('inventario', 'UbicacionAlmacen')
    UbicacionAlmacen.objects.filter(es_default_entrada=True).update(es_default_entrada=False)


class Migration(migrations.Migration):

    dependencies = [
        ('inventario', '0112_apiconsumidor_interop'),
    ]

    operations = [
        migrations.AddField(
            model_name='ubicacionalmacen',
            name='es_default_entrada',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'Si está marcada, las llegadas/transferencias sin inspección visual '
                    'asignan stock aquí al aprobar (una sola por almacén).'
                ),
                verbose_name='Ubicación default de entrada',
            ),
        ),
        migrations.AddConstraint(
            model_name='ubicacionalmacen',
            constraint=models.UniqueConstraint(
                condition=models.Q(es_default_entrada=True),
                fields=('almacen',),
                name='uniq_ubicacion_default_entrada_por_almacen',
            ),
        ),
        migrations.RunPython(seed_defaults, unseed_defaults),
    ]
