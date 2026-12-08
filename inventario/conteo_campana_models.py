"""
Conteo físico por campaña (conteo inicial 2027 y siguientes).

Una campaña cuenta uno o varios almacenes congelados, ubicación por ubicación,
con la llave CNIS + lote + ubicación y 3 vueltas ciegas hechas por personas
distintas. Nada de esto toca existencias: la aplicación de la tercera vuelta es
un paso aparte, que ordena un supervisor o administrador.

Ver docs/PLAN_CONTEO_2027.md.
"""
import re

from django.conf import settings
from django.db import models


def normalizar_lote(numero) -> str:
    """Compara lotes sin espacios, sin mayúsculas/minúsculas y sin ceros a la izquierda ('000438' = '438')."""
    texto = re.sub(r'\s+', '', str(numero or '')).upper()
    if not texto:
        return 'S/L'
    sin_ceros = texto.lstrip('0')
    return sin_ceros or '0'


class CampanaConteo(models.Model):
    PREPARACION = 'PREPARACION'
    EN_CONTEO = 'EN_CONTEO'
    CERRADA = 'CERRADA'
    APLICADA = 'APLICADA'
    CANCELADA = 'CANCELADA'
    ESTADOS = [
        (PREPARACION, 'En preparación'),
        (EN_CONTEO, 'En conteo'),
        (CERRADA, 'Cerrada (sin aplicar)'),
        (APLICADA, 'Aplicada'),
        (CANCELADA, 'Cancelada'),
    ]

    nombre = models.CharField(max_length=120, unique=True)
    descripcion = models.TextField(blank=True, default='')
    estado = models.CharField(max_length=20, choices=ESTADOS, default=PREPARACION, db_index=True)
    vueltas = models.PositiveSmallIntegerField(default=3)
    usuarios_distintos = models.BooleanField(
        default=True, help_text='Cada vuelta de una ubicación la debe contar una persona distinta.',
    )
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_cierre = models.DateTimeField(null=True, blank=True)
    cerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True,
    )

    class Meta:
        verbose_name = 'Campaña de conteo'
        verbose_name_plural = 'Campañas de conteo'
        ordering = ['-fecha_creacion']
        permissions = [
            ('gestionar_campana_conteo', 'Puede crear, iniciar y cerrar campañas de conteo'),
            ('aplicar_campana_conteo', 'Puede aplicar y revertir el conteo a las existencias'),
        ]

    def __str__(self):
        return self.nombre


class CampanaAlmacen(models.Model):
    """Almacén incluido en la campaña. Al iniciarse se toma la foto del sistema."""
    campana = models.ForeignKey(CampanaConteo, on_delete=models.CASCADE, related_name='almacenes')
    almacen = models.ForeignKey('inventario.Almacen', on_delete=models.PROTECT, related_name='+')
    fecha_inicio = models.DateTimeField(null=True, blank=True, help_text='Momento de la foto del sistema.')
    iniciado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True,
    )
    fecha_cierre = models.DateTimeField(
        null=True, blank=True, help_text='Fin del conteo en este almacén: la app ya no acepta capturas.',
    )
    cerrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True,
    )

    class Meta:
        verbose_name = 'Almacén de la campaña'
        verbose_name_plural = 'Almacenes de la campaña'
        unique_together = [('campana', 'almacen')]

    def __str__(self):
        return f'{self.campana} / {self.almacen}'

    @property
    def iniciado(self):
        return self.fecha_inicio is not None

    @property
    def cerrado(self):
        return self.fecha_cierre is not None


class FotoSistemaConteo(models.Model):
    """Existencia del sistema por CNIS + lote + ubicación al iniciar el almacén. No la ve quien cuenta."""
    campana = models.ForeignKey(CampanaConteo, on_delete=models.CASCADE, related_name='foto')
    ubicacion = models.ForeignKey('inventario.UbicacionAlmacen', on_delete=models.PROTECT, related_name='+')
    lote = models.ForeignKey('inventario.Lote', on_delete=models.PROTECT, related_name='+')
    lote_ubicacion = models.ForeignKey(
        'inventario.LoteUbicacion', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    cantidad = models.IntegerField()

    class Meta:
        verbose_name = 'Foto del sistema'
        verbose_name_plural = 'Foto del sistema'
        unique_together = [('campana', 'ubicacion', 'lote')]


class UbicacionVuelta(models.Model):
    """Quién cuenta cada vuelta de una ubicación y si ya la terminó."""
    campana = models.ForeignKey(CampanaConteo, on_delete=models.CASCADE, related_name='ubicaciones_vuelta')
    ubicacion = models.ForeignKey('inventario.UbicacionAlmacen', on_delete=models.PROTECT, related_name='+')
    vuelta = models.PositiveSmallIntegerField()
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    fecha_inicio = models.DateTimeField(auto_now_add=True)
    fecha_cierre = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Vuelta de ubicación'
        verbose_name_plural = 'Vueltas de ubicación'
        unique_together = [('campana', 'ubicacion', 'vuelta')]
        ordering = ['campana', 'ubicacion', 'vuelta']

    @property
    def cerrada(self):
        return self.fecha_cierre is not None


class LineaConteo(models.Model):
    """Una clave CNIS + lote encontrada en una ubicación, con el total de cada vuelta."""
    campana = models.ForeignKey(CampanaConteo, on_delete=models.CASCADE, related_name='lineas')
    ubicacion = models.ForeignKey('inventario.UbicacionAlmacen', on_delete=models.PROTECT, related_name='+')
    producto = models.ForeignKey('inventario.Producto', on_delete=models.PROTECT, related_name='+')
    numero_lote = models.CharField(max_length=100)
    numero_lote_normalizado = models.CharField(max_length=100, db_index=True)
    lote = models.ForeignKey(
        'inventario.Lote', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Lote existente; vacío si se encontró algo que el sistema no tenía registrado.',
    )
    fecha_caducidad = models.DateField(null=True, blank=True)
    fecha_fabricacion = models.DateField(null=True, blank=True)
    cantidad_1 = models.IntegerField(null=True, blank=True)
    cantidad_2 = models.IntegerField(null=True, blank=True)
    cantidad_3 = models.IntegerField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Línea de conteo'
        verbose_name_plural = 'Líneas de conteo'
        unique_together = [('campana', 'ubicacion', 'producto', 'numero_lote_normalizado')]

    def cantidad_vuelta(self, vuelta):
        return getattr(self, f'cantidad_{vuelta}')


class CapturaConteo(models.Model):
    """Cada registro hecho desde la app. El total de la vuelta es la suma de las no anuladas."""
    linea = models.ForeignKey(LineaConteo, on_delete=models.CASCADE, related_name='capturas')
    vuelta = models.PositiveSmallIntegerField()
    cantidad = models.PositiveIntegerField()
    detalle = models.CharField(max_length=120, blank=True, default='', help_text='Ej. 3 cajas × 210 + 15 sueltas')
    codigo_leido = models.CharField(max_length=120, blank=True, default='')
    id_cliente = models.CharField(
        max_length=64, unique=True, help_text='Identificador que manda la app para no duplicar en reintentos.',
    )
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    fecha = models.DateTimeField(auto_now_add=True)
    anulada = models.BooleanField(default=False)
    fecha_anulacion = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Captura de conteo'
        verbose_name_plural = 'Capturas de conteo'
        ordering = ['fecha']


class CodigoBarrasProducto(models.Model):
    """Códigos leídos en cajas asociados a una clave CNIS (se llena durante el conteo)."""
    codigo = models.CharField(max_length=120, unique=True)
    producto = models.ForeignKey('inventario.Producto', on_delete=models.CASCADE, related_name='codigos_barras')
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    fecha = models.DateTimeField(auto_now_add=True)
    usos = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = 'Código de barras de producto'
        verbose_name_plural = 'Códigos de barras de producto'

    def __str__(self):
        return f'{self.codigo} → {self.producto.clave_cnis}'


class BitacoraConteo(models.Model):
    """Acciones de supervisión sobre el conteo (reabrir o liberar una vuelta)."""
    REABRIR = 'REABRIR'
    LIBERAR = 'LIBERAR'
    ACCIONES = [
        (REABRIR, 'Reabrir vuelta'),
        (LIBERAR, 'Liberar vuelta para recontar'),
    ]

    campana = models.ForeignKey(CampanaConteo, on_delete=models.CASCADE, related_name='bitacora')
    ubicacion = models.ForeignKey('inventario.UbicacionAlmacen', on_delete=models.PROTECT, related_name='+')
    vuelta = models.PositiveSmallIntegerField()
    accion = models.CharField(max_length=20, choices=ACCIONES)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    motivo = models.CharField(max_length=255)
    detalle = models.CharField(max_length=255, blank=True, default='')
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Bitácora de conteo'
        verbose_name_plural = 'Bitácora de conteo'
        ordering = ['-fecha']


class AplicacionConteo(models.Model):
    """Aplicación de la última vuelta de un almacén a las existencias, con lo necesario para revertirla."""
    campana = models.ForeignKey(CampanaConteo, on_delete=models.PROTECT, related_name='aplicaciones')
    almacen = models.ForeignKey('inventario.Almacen', on_delete=models.PROTECT, related_name='+')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    fecha = models.DateTimeField(auto_now_add=True)
    incluyo_pendientes = models.BooleanField(
        default=False, help_text='Se aplicó aunque había ubicaciones sin sus vueltas completas (quedaron sin cambio).',
    )
    resumen = models.JSONField(default=dict, blank=True)
    respaldo = models.JSONField(
        default=dict, blank=True,
        help_text='Reservas, reservado por ubicación y total de los lotes antes de aplicar, para revertir exacto.',
    )
    fecha_reversa = models.DateTimeField(null=True, blank=True)
    revertida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True,
    )
    motivo_reversa = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        verbose_name = 'Aplicación de conteo'
        verbose_name_plural = 'Aplicaciones de conteo'
        ordering = ['-fecha']

    def __str__(self):
        return f'{self.campana} / {self.almacen} ({self.fecha:%d/%m/%Y %H:%M})'

    @property
    def activa(self):
        return self.fecha_reversa is None


class AplicacionConteoDetalle(models.Model):
    """Un cambio de existencia hecho por la aplicación: lo que había y lo que quedó."""
    aplicacion = models.ForeignKey(AplicacionConteo, on_delete=models.CASCADE, related_name='detalles')
    ubicacion = models.ForeignKey('inventario.UbicacionAlmacen', on_delete=models.PROTECT, related_name='+')
    lote = models.ForeignKey('inventario.Lote', on_delete=models.SET_NULL, null=True, related_name='+')
    lote_ubicacion = models.ForeignKey(
        'inventario.LoteUbicacion', on_delete=models.SET_NULL, null=True, related_name='+',
    )
    clave_cnis = models.CharField(max_length=50)
    numero_lote = models.CharField(max_length=100)
    cantidad_anterior = models.IntegerField()
    cantidad_nueva = models.IntegerField()
    lote_creado = models.BooleanField(default=False)
    lote_ubicacion_creada = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Detalle de aplicación'
        verbose_name_plural = 'Detalles de aplicación'
