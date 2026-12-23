from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
#from django.contrib.auth.models import User, Group
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin, GroupAdmin as BaseGroupAdmin
from .models import (
    Alcaldia, TipoInstitucion, Institucion, CategoriaProducto, 
    Producto, Proveedor, FuenteFinanciamiento, OrdenSuministro,
    Lote, MovimientoInventario, AlertaCaducidad, CargaInventario, 
    EstadoInsumo, Almacen, UbicacionAlmacen,
    TipoRed, TipoEntrega, Folio, CitaProveedor, EstadoCita,
    OrdenTraslado, ItemTraslado, ConteoFisico, ItemConteoFisico,
    ConfiguracionNotificaciones, LogNotificaciones
)


@admin.register(Alcaldia)
class AlcaldiaAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'codigo']
    search_fields = ['nombre', 'codigo']
    ordering = ['nombre']


@admin.register(TipoInstitucion)
class TipoInstitucionAdmin(admin.ModelAdmin):
    list_display = ['get_tipo_display', 'descripcion']
    list_filter = ['tipo']


@admin.register(Institucion)
class InstitucionAdmin(admin.ModelAdmin):
    list_display = ['clue', 'ib_clue', 'denominacion', 'alcaldia', 'tipo_institucion', 'activo']
    list_filter = ['alcaldia', 'tipo_institucion', 'activo']
    search_fields = ['clue', 'ib_clue', 'denominacion']
    ordering = ['denominacion']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(Almacen)
class AlmacenAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre', 'institucion', 'activo']
    list_filter = ['activo', 'institucion']
    search_fields = ['codigo', 'nombre', 'institucion__denominacion']
    ordering = ['codigo']


@admin.register(UbicacionAlmacen)
class UbicacionAlmacenAdmin(admin.ModelAdmin):
    list_display = [
        'codigo', 'almacen', 'descripcion', 'nivel', 'pasillo',
        'rack', 'seccion', 'estado', 'activo', 'es_default_entrada',
    ]
    list_filter = ['activo', 'es_default_entrada', 'estado', 'almacen', 'nivel', 'pasillo']
    search_fields = ['codigo', 'descripcion', 'almacen__nombre']
    ordering = ['almacen', 'codigo']
    
    fieldsets = (
        ('Información Principal', {
            'fields': ('almacen', 'codigo', 'descripcion', 'activo', 'es_default_entrada')
        }),
        ('Detalles de Ubicación', {
            'fields': ('nivel', 'pasillo', 'rack', 'seccion', 'estado'),
            'classes': ('collapse',)
        }),
    )


@admin.register(CategoriaProducto)
class CategoriaProductoAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'codigo', 'descripcion']
    search_fields = ['nombre', 'codigo']
    ordering = ['nombre']


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ['clave_cnis', 'descripcion', 'categoria', 'unidad_medida', 'iva', 'es_insumo_cpm', 'activo']
    list_filter = ['categoria', 'unidad_medida', 'es_insumo_cpm', 'activo']
    search_fields = ['clave_cnis', 'descripcion']
    ordering = ['clave_cnis']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(Proveedor)
class ProveedorAdmin(admin.ModelAdmin):
    list_display = ['rfc', 'razon_social', 'telefono', 'email', 'activo']
    list_filter = ['activo']
    search_fields = ['rfc', 'razon_social']
    ordering = ['razon_social']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(FuenteFinanciamiento)
class FuenteFinanciamientoAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'codigo', 'descripcion']
    search_fields = ['nombre', 'codigo']
    ordering = ['nombre']


@admin.register(OrdenSuministro)
class OrdenSuministroAdmin(admin.ModelAdmin):
    list_display = ['numero_orden', 'proveedor', 'fuente_financiamiento', 'fecha_orden', 'activo']
    list_filter = ['fuente_financiamiento', 'activo', 'fecha_orden']
    search_fields = ['numero_orden', 'proveedor__razon_social']
    ordering = ['-fecha_orden']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(Lote)
class LoteAdmin(admin.ModelAdmin):
    list_display = [
        'numero_lote', 'producto', 'institucion', 'cantidad_disponible', 
        'fecha_caducidad', 'estado', 'dias_para_caducidad'
    ]
    list_filter = ['estado', 'institucion', 'producto__categoria', 'fecha_caducidad']
    search_fields = ['numero_lote', 'producto__clave_cnis', 'institucion__denominacion']
    ordering = ['fecha_caducidad', '-fecha_recepcion']
    readonly_fields = [
        'uuid', 'valor_total', 'fecha_creacion', 'fecha_actualizacion',
        'dias_para_caducidad', 'esta_proximo_a_caducar', 'esta_caducado'
    ]
    
    def dias_para_caducidad(self, obj):
        return obj.dias_para_caducidad
    dias_para_caducidad.short_description = 'Días para caducidad'


@admin.register(MovimientoInventario)
class MovimientoInventarioAdmin(admin.ModelAdmin):
    list_display = [
        'lote', 'tipo_movimiento', 'cantidad', 'cantidad_anterior', 
        'cantidad_nueva', 'fecha_movimiento', 'usuario'
    ]
    list_filter = ['tipo_movimiento', 'fecha_movimiento', 'lote__institucion']
    search_fields = ['lote__numero_lote', 'motivo', 'documento_referencia']
    ordering = ['-fecha_movimiento']
    readonly_fields = ['fecha_movimiento']


@admin.register(AlertaCaducidad)
class AlertaCaducidadAdmin(admin.ModelAdmin):
    list_display = ['lote', 'tipo_alerta', 'fecha_alerta', 'vista', 'fecha_vista']
    list_filter = ['tipo_alerta', 'vista', 'fecha_alerta']
    search_fields = ['lote__numero_lote', 'lote__producto__clave_cnis']
    ordering = ['-fecha_alerta']
    readonly_fields = ['fecha_alerta']


@admin.register(CargaInventario)
class CargaInventarioAdmin(admin.ModelAdmin):
    list_display = [
        'nombre_archivo', 'estado', 'total_registros', 'registros_exitosos', 
        'registros_con_error', 'fecha_carga', 'usuario'
    ]
    list_filter = ['estado', 'fecha_carga']
    search_fields = ['nombre_archivo']
    ordering = ['-fecha_carga']
    readonly_fields = ['fecha_carga', 'fecha_procesamiento']


@admin.register(EstadoInsumo)
class EstadoInsumoAdmin(admin.ModelAdmin):
    list_display = ('id_estado', 'descripcion')


# ============================================================
# REGISTRAR USER PERSONALIZADO Y GROUP
# ============================================================
# NO usar importaciones de django.contrib.auth.models para User
# En su lugar, importar el User personalizado de tu app
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin, GroupAdmin as BaseGroupAdmin
from django.contrib.auth.models import Group
from .models import User  # Importa TU User personalizado

# Desregistrar Group si ya está registrado (evita duplicados)
try:
    admin.site.unregister(Group)
except admin.sites.NotRegistered:
    pass

# Registrar TU User personalizado
@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    list_display = ['username', 'email', 'first_name', 'last_name', 'clue', 'is_active', 'is_staff']
    list_filter = ['is_active', 'is_staff', 'is_superuser', 'groups']
    search_fields = ['username', 'email', 'first_name', 'last_name', 'clue']
    
    # Agrega el campo 'clue' a los fieldsets
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Información Adicional', {'fields': ('clue', 'almacen')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ('Información Adicional', {'fields': ('clue', 'almacen')}),
    )

# Registrar Group de Django (para permisos)
@admin.register(Group)
class GroupAdmin(BaseGroupAdmin):
    pass


# Registrar SolicitudInventario que falta en tu admin actual
from .models import SolicitudInventario, MenuItemRol

@admin.register(SolicitudInventario)
class SolicitudInventarioAdmin(admin.ModelAdmin):
    list_display = ['fecha_generacion', 'clues', 'clave_cnis', 'descripcion', 'inventario_disponible']
    list_filter = ['fecha_generacion', 'clues']
    search_fields = ['clues', 'clave_cnis', 'descripcion']
    ordering = ['-fecha_generacion']

# ============================================================
# NUEVOS MODELOS PARA SISTEMA MEJORADO
# ============================================================

@admin.register(TipoRed)
class TipoRedAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre', 'descripcion', 'activo']
    list_filter = ['activo']
    search_fields = ['codigo', 'nombre']
    ordering = ['nombre']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(TipoEntrega)
class TipoEntregaAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre', 'prefijo_folio', 'descripcion', 'activo']
    list_filter = ['activo']
    search_fields = ['codigo', 'nombre']
    ordering = ['nombre']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(Folio)
class FolioAdmin(admin.ModelAdmin):
    list_display = ['tipo_entrega', 'numero_consecutivo']
    search_fields = ['tipo_entrega__nombre']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(CitaProveedor)
class CitaProveedorAdmin(admin.ModelAdmin):
    list_display = ['proveedor', 'fecha_cita', 'almacen', 'estado', 'usuario_creacion']
    list_filter = ['estado', 'fecha_cita', 'almacen']
    search_fields = ['proveedor__razon_social', 'observaciones']
    ordering = ['-fecha_cita']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']


@admin.register(OrdenTraslado)
class OrdenTrasladoAdmin(admin.ModelAdmin):
    list_display = ['folio', 'almacen_origen', 'almacen_destino', 'estado', 'fecha_salida']
    list_filter = ['estado', 'fecha_creacion', 'almacen_origen', 'almacen_destino']
    search_fields = ['folio', 'vehiculo_placa', 'chofer_nombre']
    ordering = ['-fecha_creacion']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']
    
    fieldsets = (
        ('Informacion Principal', {
            'fields': ('folio', 'almacen_origen', 'almacen_destino', 'estado')
        }),
        ('Logistica', {
            'fields': ('vehiculo_placa', 'chofer_nombre', 'chofer_cedula', 'ruta')
        }),
        ('Fechas', {
            'fields': ('fecha_salida', 'fecha_llegada_estimada', 'fecha_llegada_real')
        }),
        ('Auditoria', {
            'fields': ('usuario_creacion', 'fecha_creacion', 'fecha_actualizacion'),
            'classes': ('collapse',)
        }),
    )


class ItemTrasladoInline(admin.TabularInline):
    model = ItemTraslado
    extra = 1
    fields = ['lote', 'cantidad', 'cantidad_recibida', 'estado']


@admin.register(ConteoFisico)
class ConteoFisicoAdmin(admin.ModelAdmin):
    list_display = ['folio', 'almacen', 'estado', 'fecha_inicio', 'fecha_fin']
    list_filter = ['estado', 'fecha_inicio', 'almacen']
    search_fields = ['folio', 'almacen__nombre']
    ordering = ['-fecha_inicio']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']
    
    fieldsets = (
        ('Informacion Principal', {
            'fields': ('folio', 'almacen', 'estado')
        }),
        ('Fechas', {
            'fields': ('fecha_inicio', 'fecha_fin')
        }),
        ('Observaciones', {
            'fields': ('observaciones',)
        }),
        ('Auditoria', {
            'fields': ('usuario_creacion', 'fecha_creacion', 'fecha_actualizacion'),
            'classes': ('collapse',)
        }),
    )


@admin.register(ItemConteoFisico)
class ItemConteoFisicoAdmin(admin.ModelAdmin):
    list_display = ['conteo', 'lote', 'cantidad_teorica', 'cantidad_fisica', 'estado_diferencia']
    list_filter = ['estado_diferencia', 'conteo__almacen']
    search_fields = ['lote__numero_lote', 'conteo__folio']
    ordering = ['-conteo__fecha_inicio']
    readonly_fields = ['fecha_creacion']



@admin.register(EstadoCita)
class EstadoCitaAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre', 'color', 'activo', 'orden']
    list_filter = ['activo', 'color']
    search_fields = ['codigo', 'nombre']
    ordering = ['orden', 'nombre']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']
    
    fieldsets = (
        ('Información Principal', {
            'fields': ('codigo', 'nombre', 'descripcion')
        }),
        ('Configuración', {
            'fields': ('color', 'activo', 'orden')
        }),
        ('Auditoría', {
            'fields': ('fecha_creacion', 'fecha_actualizacion'),
            'classes': ('collapse',)
        }),
    )



# ============================================================================
# CONFIGURACIÓN DE NOTIFICACIONES
# ============================================================================

@admin.register(ConfiguracionNotificaciones)
class ConfiguracionNotificacionesAdmin(admin.ModelAdmin):
    list_display = [
        'email_habilitado', 'telegram_habilitado', 
        'email_remitente', 'fecha_actualizacion'
    ]
    list_filter = ['email_habilitado', 'telegram_habilitado']
    readonly_fields = ['fecha_creacion', 'fecha_actualizacion']
    
    fieldsets = (
        ('Configuración de Email', {
            'fields': (
                'email_habilitado', 'email_remitente', 
                'email_destinatarios', 'notificar_cita_creada',
                'notificar_cita_autorizada', 'notificar_cita_cancelada',
                'notificar_traslado_creado', 'notificar_traslado_completado',
                'notificar_conteo_iniciado', 'notificar_conteo_completado'
            ),
            'description': 'Configurar notificaciones por correo electrónico'
        }),
        ('Configuración de Telegram', {
            'fields': (
                'telegram_habilitado', 'telegram_token', 'telegram_chat_id'
            ),
            'description': 'Configurar notificaciones por Telegram'
        }),
        ('Auditoría', {
            'fields': ('usuario_creacion', 'fecha_creacion', 'fecha_actualizacion'),
            'classes': ('collapse',)
        }),
    )
    
    def has_add_permission(self, request):
        """Solo permitir una configuración"""
        return not ConfiguracionNotificaciones.objects.exists()
    
    def has_delete_permission(self, request, obj=None):
        """No permitir eliminar la configuración"""
        return False


@admin.register(LogNotificaciones)
class LogNotificacionesAdmin(admin.ModelAdmin):
    list_display = [
        'evento', 'tipo', 'estado', 'destinatarios', 'fecha_envio'
    ]
    list_filter = ['tipo', 'estado', 'evento', 'fecha_envio']
    search_fields = ['asunto', 'evento', 'destinatarios']
    readonly_fields = [
        'tipo', 'evento', 'asunto', 'mensaje', 'destinatarios',
        'respuesta', 'fecha_envio', 'fecha_entrega', 'usuario_relacionado'
    ]
    ordering = ['-fecha_envio']
    
    fieldsets = (
        ('Información de Notificación', {
            'fields': ('tipo', 'evento', 'asunto', 'mensaje')
        }),
        ('Destinatarios y Estado', {
            'fields': ('destinatarios', 'estado', 'usuario_relacionado')
        }),
        ('Respuesta del Servidor', {
            'fields': ('respuesta',),
            'classes': ('collapse',)
        }),
        ('Fechas', {
            'fields': ('fecha_envio', 'fecha_entrega'),
            'classes': ('collapse',)
        }),
    )
    
    def has_add_permission(self, request):
        """No permitir agregar logs manualmente"""
        return False
    
    def has_delete_permission(self, request, obj=None):
        """No permitir eliminar logs"""
        return False



# Registrar MenuItemRol para administrar el menu por roles
@admin.register(MenuItemRol)
class MenuItemRolAdmin(admin.ModelAdmin):
    list_display = ['nombre_mostrado', 'menu_item', 'orden', 'activo', 'roles_count']
    list_filter = ['activo', 'roles_permitidos', 'es_submenu']
    search_fields = ['nombre_mostrado', 'menu_item', 'url_name']
    filter_horizontal = ['roles_permitidos']
    ordering = ['orden', 'nombre_mostrado']
    
    fieldsets = (
        ('Informacion Principal', {
            'fields': ('menu_item', 'nombre_mostrado', 'icono', 'url_name')
        }),
        ('Configuracion', {
            'fields': ('orden', 'activo', 'es_submenu', 'menu_padre')
        }),
        ('Control de Acceso', {
            'fields': ('roles_permitidos',),
            'description': 'Selecciona los roles que pueden ver esta opcion de menu'
        }),
    )
    
    def roles_count(self, obj):
        """Muestra el numero de roles permitidos"""
        count = obj.roles_permitidos.count()
        return f"{count} rol{'es' if count != 1 else ''}"
    roles_count.short_description = 'Roles Permitidos'


# ============================================================================
# ADMINISTRACIÓN DE PEDIDOS Y ERRORES
# ============================================================================

# Importar el admin de pedidos
from .pedidos_admin import LogErrorPedidoAdmin

# API de interoperabilidad (consumidores externos)
from .interop_admin import ApiConsumidorAdmin  # noqa: F401


from .congelamiento_models import CongelamientoInventario  # noqa: E402


@admin.register(CongelamientoInventario)
class CongelamientoInventarioAdmin(admin.ModelAdmin):
    """Solo consulta: congelar y liberar se hace desde la pantalla de Congelamiento de inventario."""
    list_display = ('almacen', 'activo', 'fecha_inicio', 'usuario_inicio', 'motivo', 'fin_previsto', 'fecha_fin', 'usuario_fin')
    list_filter = ('activo', 'almacen')
    readonly_fields = [f.name for f in CongelamientoInventario._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ---------------------------------------------------------------- Conteo físico por campaña (fase 1: admin mínimo)
from .conteo_campana_models import (  # noqa: E402
    AplicacionConteo, AplicacionConteoDetalle, BitacoraConteo, CampanaAlmacen, CampanaConteo, CapturaConteo,
    CodigoBarrasProducto, LineaConteo, UbicacionVuelta,
)


class CampanaAlmacenInlineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        for form in self.forms:
            if not form.cleaned_data or not form.cleaned_data.get('DELETE'):
                continue
            instancia = form.instance
            if instancia.pk and instancia.fecha_inicio:
                raise ValidationError(
                    f'No se puede quitar «{instancia.almacen.nombre}» de la campaña: '
                    'el almacén ya fue iniciado. El almacén no se borra; solo se saca de la campaña '
                    'mientras no se haya iniciado.'
                )


class CampanaAlmacenInline(admin.TabularInline):
    model = CampanaAlmacen
    formset = CampanaAlmacenInlineFormSet
    extra = 1
    fields = ('almacen', 'fecha_inicio', 'iniciado_por')
    readonly_fields = ('fecha_inicio', 'iniciado_por')
    verbose_name = 'Almacén de la campaña'
    verbose_name_plural = (
        'Almacenes de la campaña. Para sacar uno, marca Eliminar en ese renglón y guarda. '
        'Eso no borra el almacén.'
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if (
            db_field.name == 'almacen'
            and formfield is not None
            and hasattr(formfield.widget, 'can_delete_related')
        ):
            # El icono de borrar del selector apunta al catálogo del almacén, no a la campaña.
            formfield.widget.can_delete_related = False
            formfield.widget.can_change_related = False
        return formfield


@admin.register(CampanaConteo)
class CampanaConteoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'estado', 'vueltas', 'usuarios_distintos', 'creada_por', 'fecha_creacion')
    list_filter = ('estado',)
    readonly_fields = ('estado', 'creada_por', 'fecha_creacion', 'fecha_cierre', 'cerrada_por')
    inlines = [CampanaAlmacenInline]
    actions = ['iniciar_almacenes']

    def save_model(self, request, obj, form, change):
        if not change:
            obj.creada_por = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='Iniciar almacenes pendientes (toma la foto del sistema; el almacén debe estar congelado)')
    def iniciar_almacenes(self, request, queryset):
        from .servicio_conteo_campana import ConteoInvalido, iniciar_almacen
        for campana in queryset:
            for ca in campana.almacenes.filter(fecha_inicio__isnull=True).select_related('almacen'):
                try:
                    n = iniciar_almacen(campana, ca.almacen, request.user)
                    self.message_user(request, f'{campana} / {ca.almacen.nombre}: iniciado, {n} claves en la foto.')
                except ConteoInvalido as exc:
                    self.message_user(request, f'{campana} / {ca.almacen.nombre}: {exc}', level='error')


@admin.register(UbicacionVuelta)
class UbicacionVueltaAdmin(admin.ModelAdmin):
    list_display = ('campana', 'ubicacion', 'vuelta', 'usuario', 'fecha_inicio', 'fecha_cierre')
    list_filter = ('campana', 'vuelta', 'ubicacion__almacen')
    search_fields = ('ubicacion__codigo', 'usuario__username')

    def has_add_permission(self, request):
        return False


@admin.register(LineaConteo)
class LineaConteoAdmin(admin.ModelAdmin):
    list_display = ('campana', 'ubicacion', 'producto', 'numero_lote', 'fecha_caducidad',
                    'cantidad_1', 'cantidad_2', 'cantidad_3', 'lote')
    list_filter = ('campana', 'ubicacion__almacen')
    search_fields = ('ubicacion__codigo', 'producto__clave_cnis', 'numero_lote')
    readonly_fields = [f.name for f in LineaConteo._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(CapturaConteo)
class CapturaConteoAdmin(admin.ModelAdmin):
    list_display = ('linea', 'vuelta', 'cantidad', 'detalle', 'usuario', 'fecha', 'anulada')
    list_filter = ('vuelta', 'anulada', 'linea__campana')
    search_fields = ('linea__ubicacion__codigo', 'linea__producto__clave_cnis', 'linea__numero_lote', 'usuario__username')
    readonly_fields = [f.name for f in CapturaConteo._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class AplicacionConteoDetalleInline(admin.TabularInline):
    model = AplicacionConteoDetalle
    extra = 0
    can_delete = False
    fields = ('ubicacion', 'clave_cnis', 'numero_lote', 'cantidad_anterior', 'cantidad_nueva',
              'lote_creado', 'lote_ubicacion_creada')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(AplicacionConteo)
class AplicacionConteoAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'campana', 'almacen', 'usuario', 'incluyo_pendientes', 'fecha_reversa', 'revertida_por')
    list_filter = ('campana', 'almacen')
    readonly_fields = [f.name for f in AplicacionConteo._meta.fields]
    inlines = [AplicacionConteoDetalleInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BitacoraConteo)
class BitacoraConteoAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'campana', 'ubicacion', 'vuelta', 'accion', 'usuario', 'motivo', 'detalle')
    list_filter = ('campana', 'accion', 'ubicacion__almacen')
    search_fields = ('ubicacion__codigo', 'usuario__username', 'motivo')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CodigoBarrasProducto)
class CodigoBarrasProductoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'producto', 'registrado_por', 'fecha', 'usos')
    search_fields = ('codigo', 'producto__clave_cnis', 'producto__descripcion')
    raw_id_fields = ('producto',)
    readonly_fields = ('registrado_por', 'fecha', 'usos')

    def save_model(self, request, obj, form, change):
        if not change:
            obj.registrado_por = request.user
        super().save_model(request, obj, form, change)
