"""
Congelamiento de inventario por almacén (conteo físico).

Mientras un almacén está congelado no puede cambiar la existencia física de sus
ubicaciones (LoteUbicacion.cantidad): ni entradas, ni surtidos, ni ajustes, ni
ediciones de ubicación. El candado vive en la base de datos (trigger de la
migración 0114) para cubrir todas las pantallas, la API móvil y los scripts.
Las reservas de pedidos sí se permiten: no mueven piezas.
"""
from django.conf import settings
from django.db import models


class CongelamientoInventario(models.Model):
    almacen = models.ForeignKey(
        'inventario.Almacen', on_delete=models.PROTECT, related_name='congelamientos',
        verbose_name='Almacén',
    )
    activo = models.BooleanField(default=True, db_index=True)
    motivo = models.CharField(max_length=255, verbose_name='Motivo')
    fin_previsto = models.DateField(
        null=True, blank=True, verbose_name='Fin previsto',
        help_text='Informativo: fecha esperada de aplicación del conteo.',
    )
    fecha_inicio = models.DateTimeField(auto_now_add=True)
    usuario_inicio = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
        verbose_name='Congeló',
    )
    fecha_fin = models.DateTimeField(null=True, blank=True)
    usuario_fin = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
        null=True, blank=True, verbose_name='Descongeló',
    )
    motivo_fin = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        verbose_name = 'Congelamiento de inventario'
        verbose_name_plural = 'Congelamientos de inventario'
        ordering = ['-fecha_inicio']
        constraints = [
            models.UniqueConstraint(
                fields=['almacen'], condition=models.Q(activo=True),
                name='uniq_congelamiento_activo_por_almacen',
            ),
        ]
        permissions = [
            ('gestionar_congelamiento', 'Puede congelar y descongelar el inventario de un almacén'),
        ]

    def __str__(self):
        estado = 'congelado' if self.activo else 'liberado'
        return f'{self.almacen} ({estado} desde {self.fecha_inicio:%d/%m/%Y %H:%M})'
