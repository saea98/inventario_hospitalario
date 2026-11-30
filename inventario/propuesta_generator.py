"""
Lógica de negocio para generar propuestas de pedido automáticamente.

Este módulo contiene las funciones necesarias para:
1. Verificar disponibilidad de inventario considerando ubicaciones.
2. Seleccionar lotes óptimos (considerando caducidad y ubicaciones).
3. Generar una propuesta de surtimiento con información de ubicaciones.
"""

from datetime import date, timedelta
from django.db import transaction
from django.db.models import IntegerField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .pedidos_models import (
    SolicitudPedido,
    PropuestaPedido,
    ItemPropuesta,
    LoteAsignado,
    ProductoNoDisponibleAlmacen
)
from .models import Lote, LoteUbicacion, Almacen

# Vigencia: a partir de la generación de propuestas desde el despliegue de este cambio.
# Indicación: Dr. Jesús Ortiz, 27/11/2026 — reducir margen mínimo de caducidad de 60 a 20 días.
DIAS_MINIMOS_CADUCIDAD_PROPUESTA = 20


class PropuestaGenerator:
    """
    Clase que encapsula la lógica para generar una propuesta de pedido.
    Ahora considera las ubicaciones de cada lote.
    """
    
    def __init__(self, solicitud_id, usuario):
        """
        Inicializa el generador con la solicitud y el usuario que genera.
        """
        self.solicitud = SolicitudPedido.objects.get(id=solicitud_id)
        self.usuario = usuario
        self.propuesta = None

    @transaction.atomic
    def generate(self):
        """
        Genera la propuesta de pedido completa.
        """
        if self.solicitud.estado != 'VALIDADA':
            raise ValueError("La solicitud debe estar en estado VALIDADA para generar una propuesta.")

        # Crear la propuesta principal
        # total_solicitado incluye todos los items (incluso con cantidad_aprobada=0) para el registro
        self.propuesta = PropuestaPedido.objects.create(
            solicitud=self.solicitud,
            usuario_generacion=self.usuario,
            total_solicitado=sum(item.cantidad_aprobada for item in self.solicitud.items.all())
        )

        # Solo se generan ítems de propuesta y se reserva inventario para claves con cantidad_aprobada > 0.
        # Si cantidad_aprobada es 0: el ítem queda registrado en la solicitud (se sabe que el usuario lo solicitó),
        # pero no se crea línea en la propuesta ni se reserva cantidad alguna.
        for item_solicitud in self.solicitud.items.filter(cantidad_aprobada__gt=0):
            self._generate_item_propuesta(item_solicitud)

        # Actualizar totales de la propuesta
        self.propuesta.total_disponible = sum(item.cantidad_disponible for item in self.propuesta.items.all())
        self.propuesta.total_propuesto = sum(item.cantidad_propuesta for item in self.propuesta.items.all())
        self.propuesta.save()

        # Enviar notificación por Telegram si hay productos no disponibles en el almacén destino
        self._enviar_notificacion_productos_no_disponibles()

        return self.propuesta
    
    def _enviar_notificacion_productos_no_disponibles(self):
        """
        Envía notificación por Telegram cuando hay productos disponibles en otros almacenes
        pero no en el almacén destino.
        """
        productos_no_disponibles = ProductoNoDisponibleAlmacen.objects.filter(
            propuesta=self.propuesta,
            notificado_telegram=False
        ).select_related('producto', 'almacen_destino')
        
        if not productos_no_disponibles.exists():
            return
        
        try:
            from .servicios_notificaciones import ServicioNotificaciones
            import json
            
            servicio = ServicioNotificaciones()
            
            # Construir mensaje
            mensaje = f"⚠️ *Productos No Disponibles en Almacén Destino*\n\n"
            mensaje += f"📋 *Propuesta:* {self.propuesta.solicitud.folio}\n"
            mensaje += f"🏥 *Institución:* {self.propuesta.solicitud.institucion_solicitante.denominacion}\n"
            mensaje += f"📦 *Almacén Destino:* {self.propuesta.solicitud.almacen_destino.nombre}\n"
            mensaje += f"📅 *Fecha:* {timezone.now().strftime('%d/%m/%Y %H:%M')}\n\n"
            mensaje += f"*Productos requeridos no disponibles en almacén destino:*\n\n"
            
            for registro in productos_no_disponibles:
                almacenes_info = json.loads(registro.almacenes_con_disponibilidad) if registro.almacenes_con_disponibilidad else []
                almacenes_texto = ", ".join([f"{a['almacen_nombre']} ({a['cantidad']})" for a in almacenes_info[:3]])
                if len(almacenes_info) > 3:
                    almacenes_texto += f" y {len(almacenes_info) - 3} más"
                
                mensaje += f"• *{registro.producto.clave_cnis}*\n"
                mensaje += f"  Descripción: {registro.producto.descripcion[:50]}...\n"
                mensaje += f"  Requerido: {registro.cantidad_requerida} unidades\n"
                mensaje += f"  Disponible en destino: {registro.cantidad_disponible_destino} unidades\n"
                mensaje += f"  Disponible en otros almacenes: {registro.cantidad_disponible_otros} unidades\n"
                mensaje += f"  Almacenes: {almacenes_texto}\n\n"
            
            mensaje += f"💡 *Acción requerida:* Solicitar traslado de estos productos al almacén destino.\n"
            mensaje += f"📊 Ver reporte completo en el sistema."
            
            # Enviar notificación
            resultado = servicio.enviar_telegram(
                mensaje=mensaje,
                evento='productos_no_disponibles_almacen',
                usuario=self.usuario
            )
            
            # Marcar como notificado si se envió exitosamente
            if resultado.get('exitoso'):
                productos_no_disponibles.update(notificado_telegram=True)
                
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error al enviar notificación Telegram de productos no disponibles: {str(e)}")

    def _generate_item_propuesta(self, item_solicitud):
        """
        Genera un item de la propuesta, buscando lotes disponibles con sus ubicaciones.
        Considera la cantidad reservada en otros lotes.
        Regla de asignación por clave (producto): 1) caducidad (primero a vencer),
        2) lote (numero_lote), 3) ubicación (código de ubicación).

        Disponibilidad neta: misma regla que editar propuesta / selects AJAX — reserva real =
        suma de LoteAsignado.cantidad_asignada con surtido=False (no el campo cantidad_reservada).
        """
        cantidad_requerida = item_solicitud.cantidad_aprobada
        producto = item_solicitud.producto
        
        # Crear el item de la propuesta
        item_propuesta = ItemPropuesta.objects.create(
            propuesta=self.propuesta,
            item_solicitud=item_solicitud,
            producto=producto,
            cantidad_solicitada=cantidad_requerida
        )

        # Buscar lotes disponibles con vida útil mínima (DIAS_MINIMOS_CADUCIDAD_PROPUESTA)
        import logging
        logger = logging.getLogger(__name__)
        
        fecha_minima = date.today() + timedelta(days=DIAS_MINIMOS_CADUCIDAD_PROPUESTA)
        # Regla de asignación: 1) caducidad, 2) lote, 3) ubicación por clave (por producto)
        # Reserva real a nivel lote = suma LoteAsignado (surtido=False), igual que pedidos_views / reportes.
        lotes_disponibles = list(
            Lote.objects.filter(
                producto=producto,
                fecha_caducidad__gte=fecha_minima,
                estado=1  # Solo lotes disponibles
            )
            .annotate(
                reserva_real_lote=Coalesce(
                    Sum(
                        'ubicaciones_detalle__asignaciones_propuesta__cantidad_asignada',
                        filter=Q(
                            ubicaciones_detalle__asignaciones_propuesta__surtido=False
                        ),
                    ),
                    Value(0),
                    output_field=IntegerField(),
                )
            )
            .select_related('producto')
            .order_by(
                'fecha_caducidad',  # 1) Primero los que caducan antes
                'numero_lote',  # 2) Luego por número de lote
            )
        )

        # Calcular cantidad total disponible (considerando reservas reales)
        cantidad_total_disponible = sum(
            max(0, lote.cantidad_disponible - (getattr(lote, 'reserva_real_lote', 0) or 0))
            for lote in lotes_disponibles
        )

        logger.warning(
            f"[GENERAR_PROPUESTA] Clave: {producto.clave_cnis} | Requerido: {cantidad_requerida} | "
            f"Fecha minima: {fecha_minima} | Lotes encontrados: {len(lotes_disponibles)} | "
            f"Total disponible: {cantidad_total_disponible}"
        )
        for lote in lotes_disponibles:
            res = getattr(lote, 'reserva_real_lote', 0) or 0
            disp = lote.cantidad_disponible - res
            logger.warning(
                f"  - Lote {lote.numero_lote}: Disponible={lote.cantidad_disponible}, "
                f"Reservado(suma LoteAsignado)={res}, Neto={disp}, Caducidad={lote.fecha_caducidad}"
            )

        item_propuesta.cantidad_disponible = cantidad_total_disponible

        # Asignar lotes
        cantidad_asignada_total = 0
        for lote in lotes_disponibles:
            if cantidad_asignada_total >= cantidad_requerida:
                break

            # Calcular cantidad real disponible (sin reservas) a nivel de lote
            reserva_lote = getattr(lote, 'reserva_real_lote', 0) or 0
            cantidad_real_disponible_lote = max(0, lote.cantidad_disponible - reserva_lote)
            
            if cantidad_real_disponible_lote <= 0:
                continue

            # Calcular cuánto necesitamos aún
            cantidad_faltante = cantidad_requerida - cantidad_asignada_total
            
            # No podemos asignar más de lo disponible en el lote
            cantidad_maxima_a_asignar = min(
                cantidad_real_disponible_lote,
                cantidad_faltante
            )

            if cantidad_maxima_a_asignar <= 0:
                continue

            # Distribuir la reserva entre las ubicaciones del lote (todos los almacenes/subalmacenes)
            # 3) Dentro del lote: por ubicación (código de ubicación)
            ubicaciones_disponibles = list(
                lote.ubicaciones_detalle.filter(cantidad__gt=0)
                .annotate(
                    reservado_real=Coalesce(
                        Sum(
                            'asignaciones_propuesta__cantidad_asignada',
                            filter=Q(asignaciones_propuesta__surtido=False),
                        ),
                        Value(0),
                        output_field=IntegerField(),
                    )
                )
                .select_related('ubicacion')
                .order_by('ubicacion__codigo')
            )

            # Calcular la cantidad total disponible en todas las ubicaciones del lote
            cantidad_total_disponible_ubicaciones = sum(
                max(0, lu.cantidad - (getattr(lu, 'reservado_real', 0) or 0))
                for lu in ubicaciones_disponibles
            )
            
            # No podemos asignar más de lo disponible en las ubicaciones
            cantidad_maxima_por_ubicaciones = min(
                cantidad_total_disponible_ubicaciones,
                cantidad_maxima_a_asignar
            )
            
            if cantidad_maxima_por_ubicaciones <= 0:
                logger.warning(f"  - Lote {lote.numero_lote}: No hay suficiente disponible en ubicaciones (lote: {cantidad_real_disponible_lote}, ubicaciones: {cantidad_total_disponible_ubicaciones})")
                continue
            
            cantidad_pendiente_reservar = cantidad_maxima_por_ubicaciones
            ubicaciones_asignadas = []  # Para crear LoteAsignado después
            cantidad_total_reservada_en_iteracion = 0  # Para validar que no excedamos
            
            # Distribuir la reserva entre ubicaciones
            for lote_ubicacion in ubicaciones_disponibles:
                if cantidad_pendiente_reservar <= 0:
                    break
                
                # Calcular cuánto podemos reservar de esta ubicación
                # Reserva real = suma LoteAsignado (surtido=False), igual que en selects de propuesta
                res_u = getattr(lote_ubicacion, 'reservado_real', 0) or 0
                cantidad_disponible_ubicacion = max(0, lote_ubicacion.cantidad - res_u)
                
                if cantidad_disponible_ubicacion <= 0:
                    continue
                
                cantidad_a_reservar_ubicacion = min(
                    cantidad_disponible_ubicacion,
                    cantidad_pendiente_reservar
                )
                
                # Validación adicional: asegurar que no excedamos la cantidad disponible del lote
                if cantidad_total_reservada_en_iteracion + cantidad_a_reservar_ubicacion > cantidad_real_disponible_lote:
                    cantidad_a_reservar_ubicacion = max(0, cantidad_real_disponible_lote - cantidad_total_reservada_en_iteracion)
                
                if cantidad_a_reservar_ubicacion > 0:
                    # Reservar en la ubicación
                    lote_ubicacion.cantidad_reservada += cantidad_a_reservar_ubicacion
                    lote_ubicacion.save(update_fields=['cantidad_reservada'])
                    
                    # También actualizar la reserva a nivel de lote
                    lote.cantidad_reservada += cantidad_a_reservar_ubicacion
                    lote.save(update_fields=['cantidad_reservada'])
                    
                    # Guardar para crear LoteAsignado después
                    ubicaciones_asignadas.append({
                        'lote_ubicacion': lote_ubicacion,
                        'cantidad': cantidad_a_reservar_ubicacion
                    })
                    
                    cantidad_pendiente_reservar -= cantidad_a_reservar_ubicacion
                    cantidad_total_reservada_en_iteracion += cantidad_a_reservar_ubicacion
                    cantidad_asignada_total += cantidad_a_reservar_ubicacion
                    
                    logger.warning(f"  - Lote {lote.numero_lote} Ubicación {lote_ubicacion.ubicacion.codigo}: Reservando {cantidad_a_reservar_ubicacion} (Disponible ubicación: {cantidad_disponible_ubicacion}, Disponible lote: {cantidad_real_disponible_lote})")
                else:
                    break
            
            # Validación final: verificar que no hayamos excedido la cantidad disponible del lote
            if cantidad_total_reservada_en_iteracion > cantidad_real_disponible_lote:
                logger.error(f"  - ERROR: Se reservó {cantidad_total_reservada_en_iteracion} pero solo había {cantidad_real_disponible_lote} disponible en lote {lote.numero_lote}")
                # Revertir las reservas si excedimos
                for asignacion in ubicaciones_asignadas:
                    lote_ubicacion = asignacion['lote_ubicacion']
                    cantidad = asignacion['cantidad']
                    lote_ubicacion.cantidad_reservada = max(0, lote_ubicacion.cantidad_reservada - cantidad)
                    lote_ubicacion.save(update_fields=['cantidad_reservada'])
                    lote.cantidad_reservada = max(0, lote.cantidad_reservada - cantidad)
                lote.save(update_fields=['cantidad_reservada'])
                ubicaciones_asignadas = []
                continue
            
            # Si se pudo reservar todo (o parte), crear los registros LoteAsignado
            if ubicaciones_asignadas:
                for asignacion in ubicaciones_asignadas:
                    LoteAsignado.objects.create(
                        item_propuesta=item_propuesta,
                        lote_ubicacion=asignacion['lote_ubicacion'],
                        cantidad_asignada=asignacion['cantidad']
                    )
                logger.warning(f"  - Lote {lote.numero_lote}: Total reservado en esta iteración: {cantidad_total_reservada_en_iteracion} de {cantidad_real_disponible_lote} disponible")
            else:
                # Si no se pudo reservar nada, continuar con el siguiente lote
                logger.warning(f"  - No se pudo reservar ninguna cantidad del lote {lote.numero_lote}")
                continue

        # Actualizar estado y cantidad propuesta
        item_propuesta.cantidad_propuesta = cantidad_asignada_total
        
        if cantidad_asignada_total == 0:
            item_propuesta.estado = 'NO_DISPONIBLE'
            # El texto anterior culpaba siempre a caducidad; la causa suele ser existencia neta 0
            # (p. ej. cantidad reservada en propuestas ≥ cantidad en lote/ubicación).
            n_lotes_activos = Lote.objects.filter(producto=producto, estado=1).count()
            n_lotes_caducidad_ok = Lote.objects.filter(
                producto=producto, estado=1, fecha_caducidad__gte=fecha_minima
            ).count()
            if n_lotes_activos == 0:
                item_propuesta.observaciones = (
                    "No hay lotes en estado disponible para este producto."
                )
            elif n_lotes_caducidad_ok == 0:
                item_propuesta.observaciones = (
                    "No hay lotes que cumplan la regla mínima de caducidad "
                    f"(fecha de caducidad al menos {DIAS_MINIMOS_CADUCIDAD_PROPUESTA} días "
                    "posterior a la fecha actual)."
                )
            elif cantidad_total_disponible == 0:
                item_propuesta.observaciones = (
                    "No hay existencia neta disponible para asignar: el inventario visible "
                    "puede estar totalmente reservado en otras propuestas pendientes de surtir, "
                    "o las cantidades por ubicación no dejan saldo utilizable."
                )
            else:
                item_propuesta.observaciones = (
                    "Hay existencia a nivel lote, pero no se pudo reservar por ubicación "
                    "(revisar distribución en ubicaciones o reservas por ubicación)."
                )
        elif cantidad_asignada_total < cantidad_requerida:
            item_propuesta.estado = 'PARCIAL'
            item_propuesta.observaciones = f"Solo se encontraron {cantidad_asignada_total} de {cantidad_requerida} unidades."
        else:
            item_propuesta.estado = 'DISPONIBLE'
        
        item_propuesta.save()
