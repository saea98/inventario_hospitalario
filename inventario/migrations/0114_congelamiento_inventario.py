"""
Congelamiento de inventario por almacén.

Crea la tabla de congelamientos y un trigger en inventario_loteubicacion que
rechaza cualquier cambio de existencia física en ubicaciones de un almacén con
congelamiento activo. La aplicación del conteo puede saltarlo dentro de su
transacción con:  SET LOCAL inventario.permitir_congelado = 'on'
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

SQL_TRIGGER = r"""
CREATE OR REPLACE FUNCTION inventario_bloquear_inventario_congelado() RETURNS trigger AS $$
DECLARE
    nombre_almacen text;
BEGIN
    IF current_setting('inventario.permitir_congelado', true) = 'on' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;

    -- Solo importan los cambios de existencia física.
    IF TG_OP = 'INSERT' AND NEW.cantidad = 0 THEN
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' AND OLD.cantidad = 0 THEN
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' AND NEW.cantidad = OLD.cantidad
          AND NEW.ubicacion_id = OLD.ubicacion_id AND NEW.lote_id = OLD.lote_id THEN
        RETURN NEW;
    END IF;

    SELECT a.nombre INTO nombre_almacen
    FROM inventario_ubicacionalmacen u
    JOIN inventario_congelamientoinventario c ON c.almacen_id = u.almacen_id AND c.activo
    JOIN inventario_almacen a ON a.id = u.almacen_id
    WHERE u.id IN (
        CASE WHEN TG_OP <> 'DELETE' THEN NEW.ubicacion_id END,
        CASE WHEN TG_OP <> 'INSERT' THEN OLD.ubicacion_id END
    )
    LIMIT 1;

    IF nombre_almacen IS NOT NULL THEN
        -- El aviso llega a la aplicación aunque la vista atrape el error.
        RAISE NOTICE 'INVENTARIO_CONGELADO|%', nombre_almacen;
        RAISE EXCEPTION 'INVENTARIO_CONGELADO: el almacén % está congelado por conteo físico; no se pueden mover existencias.', nombre_almacen
            USING ERRCODE = 'P0001';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_bloquear_inventario_congelado ON inventario_loteubicacion;
CREATE TRIGGER trg_bloquear_inventario_congelado
    BEFORE INSERT OR UPDATE OR DELETE ON inventario_loteubicacion
    FOR EACH ROW EXECUTE FUNCTION inventario_bloquear_inventario_congelado();
"""

SQL_QUITAR_TRIGGER = """
DROP TRIGGER IF EXISTS trg_bloquear_inventario_congelado ON inventario_loteubicacion;
DROP FUNCTION IF EXISTS inventario_bloquear_inventario_congelado();
"""

ROLES = ('Administrador', 'Supervisión')


def crear_menu(apps, schema_editor):
    MenuItemRol = apps.get_model('inventario', 'MenuItemRol')
    Group = apps.get_model('auth', 'Group')
    padre = MenuItemRol.objects.filter(menu_item='gestión_de_inventario').first()
    item, _ = MenuItemRol.objects.update_or_create(
        menu_item='congelamiento_inventario',
        defaults={
            'nombre_mostrado': 'Congelamiento de inventario',
            'icono': 'fas fa-snowflake',
            'url_name': 'congelamiento_inventario',
            'orden': 111,
            'activo': True,
            'es_submenu': False,
            'menu_padre': padre,
        },
    )
    item.roles_permitidos.set(Group.objects.filter(name__in=ROLES))


def quitar_menu(apps, schema_editor):
    apps.get_model('inventario', 'MenuItemRol').objects.filter(menu_item='congelamiento_inventario').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('inventario', '0113_ubicacionalmacen_es_default_entrada'),
    ]

    operations = [
        migrations.CreateModel(
            name='CongelamientoInventario',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('activo', models.BooleanField(db_index=True, default=True)),
                ('motivo', models.CharField(max_length=255, verbose_name='Motivo')),
                ('fin_previsto', models.DateField(blank=True, help_text='Informativo: fecha esperada de aplicación del conteo.', null=True, verbose_name='Fin previsto')),
                ('fecha_inicio', models.DateTimeField(auto_now_add=True)),
                ('fecha_fin', models.DateTimeField(blank=True, null=True)),
                ('motivo_fin', models.CharField(blank=True, default='', max_length=255)),
                ('almacen', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='congelamientos', to='inventario.almacen', verbose_name='Almacén')),
                ('usuario_fin', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Descongeló')),
                ('usuario_inicio', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Congeló')),
            ],
            options={
                'verbose_name': 'Congelamiento de inventario',
                'verbose_name_plural': 'Congelamientos de inventario',
                'ordering': ['-fecha_inicio'],
                'permissions': [('gestionar_congelamiento', 'Puede congelar y descongelar el inventario de un almacén')],
            },
        ),
        migrations.AddConstraint(
            model_name='congelamientoinventario',
            constraint=models.UniqueConstraint(condition=models.Q(activo=True), fields=('almacen',), name='uniq_congelamiento_activo_por_almacen'),
        ),
        migrations.RunSQL(SQL_TRIGGER, SQL_QUITAR_TRIGGER),
        migrations.RunPython(crear_menu, quitar_menu),
    ]
