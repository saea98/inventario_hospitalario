"""Conteo 2027, fase 5: cierre del conteo por almacén y aplicación a existencias con reversa."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('inventario', '0116_bitacora_conteo_supervision'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='campanaconteo',
            options={
                'ordering': ['-fecha_creacion'],
                'permissions': [
                    ('gestionar_campana_conteo', 'Puede crear, iniciar y cerrar campañas de conteo'),
                    ('aplicar_campana_conteo', 'Puede aplicar y revertir el conteo a las existencias'),
                ],
                'verbose_name': 'Campaña de conteo',
                'verbose_name_plural': 'Campañas de conteo',
            },
        ),
        migrations.AddField(
            model_name='campanaalmacen',
            name='fecha_cierre',
            field=models.DateTimeField(
                blank=True, null=True, help_text='Fin del conteo en este almacén: la app ya no acepta capturas.'),
        ),
        migrations.AddField(
            model_name='campanaalmacen',
            name='cerrado_por',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+',
                to=settings.AUTH_USER_MODEL),
        ),
        migrations.CreateModel(
            name='AplicacionConteo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('fecha', models.DateTimeField(auto_now_add=True)),
                ('incluyo_pendientes', models.BooleanField(
                    default=False,
                    help_text='Se aplicó aunque había ubicaciones sin sus vueltas completas (quedaron sin cambio).')),
                ('resumen', models.JSONField(blank=True, default=dict)),
                ('respaldo', models.JSONField(
                    blank=True, default=dict,
                    help_text='Reservas, reservado por ubicación y total de los lotes antes de aplicar, para revertir exacto.')),
                ('fecha_reversa', models.DateTimeField(blank=True, null=True)),
                ('motivo_reversa', models.CharField(blank=True, default='', max_length=255)),
                ('almacen', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='+', to='inventario.almacen')),
                ('campana', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='aplicaciones',
                    to='inventario.campanaconteo')),
                ('revertida_por', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+',
                    to=settings.AUTH_USER_MODEL)),
                ('usuario', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Aplicación de conteo',
                'verbose_name_plural': 'Aplicaciones de conteo',
                'ordering': ['-fecha'],
            },
        ),
        migrations.CreateModel(
            name='AplicacionConteoDetalle',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('clave_cnis', models.CharField(max_length=50)),
                ('numero_lote', models.CharField(max_length=100)),
                ('cantidad_anterior', models.IntegerField()),
                ('cantidad_nueva', models.IntegerField()),
                ('lote_creado', models.BooleanField(default=False)),
                ('lote_ubicacion_creada', models.BooleanField(default=False)),
                ('aplicacion', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name='detalles',
                    to='inventario.aplicacionconteo')),
                ('lote', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='inventario.lote')),
                ('lote_ubicacion', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
                    to='inventario.loteubicacion')),
                ('ubicacion', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='+', to='inventario.ubicacionalmacen')),
            ],
            options={
                'verbose_name': 'Detalle de aplicación',
                'verbose_name_plural': 'Detalles de aplicación',
            },
        ),
    ]
