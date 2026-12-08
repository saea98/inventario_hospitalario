"""Conteo 2027, fase 4: bitácora de supervisión y entrada de menú."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

ROLES = ('Administrador', 'Supervisión')


def crear_menu(apps, schema_editor):
    MenuItemRol = apps.get_model('inventario', 'MenuItemRol')
    Group = apps.get_model('auth', 'Group')
    padre = MenuItemRol.objects.filter(menu_item='gestión_de_inventario').first()
    item, _ = MenuItemRol.objects.update_or_create(
        menu_item='conteo2027_supervision',
        defaults={
            'nombre_mostrado': 'Supervisión de conteo físico',
            'icono': 'fas fa-clipboard-check',
            'url_name': 'conteo2027_supervision',
            'orden': 112,
            'activo': True,
            'es_submenu': False,
            'menu_padre': padre,
        },
    )
    item.roles_permitidos.set(Group.objects.filter(name__in=ROLES))


def quitar_menu(apps, schema_editor):
    apps.get_model('inventario', 'MenuItemRol').objects.filter(menu_item='conteo2027_supervision').delete()


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('inventario', '0115_conteo_campana'),
    ]

    operations = [
        migrations.CreateModel(
            name='BitacoraConteo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('vuelta', models.PositiveSmallIntegerField()),
                ('accion', models.CharField(
                    choices=[('REABRIR', 'Reabrir vuelta'), ('LIBERAR', 'Liberar vuelta para recontar')],
                    max_length=20)),
                ('motivo', models.CharField(max_length=255)),
                ('detalle', models.CharField(blank=True, default='', max_length=255)),
                ('fecha', models.DateTimeField(auto_now_add=True)),
                ('campana', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name='bitacora',
                    to='inventario.campanaconteo')),
                ('ubicacion', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='+',
                    to='inventario.ubicacionalmacen')),
                ('usuario', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Bitácora de conteo',
                'verbose_name_plural': 'Bitácora de conteo',
                'ordering': ['-fecha'],
            },
        ),
        migrations.RunPython(crear_menu, quitar_menu),
    ]
