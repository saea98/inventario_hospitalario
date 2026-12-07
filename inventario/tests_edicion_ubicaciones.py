"""
Pruebas de la edición de ubicaciones de un lote (servicio_ubicaciones + vista).

Casos que motivaron el cambio (respaldo de producción 07/12/2026):
- Reubicar un lote (ubicación A → 0, ubicación nueva B con las piezas) dejaba las
  reservas de pedidos apuntando a A, que quedaba vacía.
- "Eliminar" una ubicación borraba sus LoteAsignado, incluidas reservas activas e
  historial de surtido.
"""
import datetime as dt

from django.test import TestCase
from django.urls import reverse

from .models import (
    Almacen, CategoriaProducto, Institucion, Lote, LoteUbicacion, MovimientoInventario,
    Producto, TipoInstitucion, UbicacionAlmacen, User,
)
from .pedidos_models import (
    ItemPropuesta, ItemSolicitud, LoteAsignado, PropuestaPedido, SolicitudPedido,
)
from .servicio_ubicaciones import EdicionInvalida, aplicar_edicion_ubicaciones


class EdicionUbicacionesBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_superuser('prueba', 'p@example.com', 'x')
        tipo = TipoInstitucion.objects.first() or TipoInstitucion.objects.create(
            tipo=TipoInstitucion._meta.get_field('tipo').choices[0][0]
        )
        cls.inst = Institucion.objects.create(clue='DFTEST00001', denominacion='Prueba', tipo_institucion=tipo)
        cls.almacen = Almacen.objects.create(institucion=cls.inst, nombre='Central', codigo='ALM-T')
        cls.ubi = {
            c: UbicacionAlmacen.objects.create(almacen=cls.almacen, codigo=c, descripcion=c)
            for c in ('A', 'B', 'C')
        }
        cat = CategoriaProducto.objects.create(nombre='Cat prueba')
        cls.producto = Producto.objects.create(clave_cnis='010.000.9999.00', descripcion='Prueba', categoria=cat)

    def setUp(self):
        hoy = dt.date.today()
        self.lote = Lote.objects.create(
            numero_lote='L1', producto=self.producto, institucion=self.inst, almacen=self.almacen,
            cantidad_inicial=100, cantidad_disponible=100, precio_unitario=1, valor_total=100,
            fecha_recepcion=hoy, fecha_caducidad=hoy + dt.timedelta(days=365),
        )
        self.lu_a = LoteUbicacion.objects.create(lote=self.lote, ubicacion=self.ubi['A'], cantidad=100)

    def reservar(self, lu, cantidad, surtido=False):
        """Crea una solicitud validada con su propuesta y una asignación sobre `lu`."""
        sol = SolicitudPedido.objects.create(
            institucion_solicitante=self.inst, almacen_destino=self.almacen,
            usuario_solicitante=self.usuario, fecha_entrega_programada=dt.date.today(),
            estado='VALIDADA', observaciones_solicitud='IB-1',
        )
        item_sol = ItemSolicitud.objects.create(
            solicitud=sol, producto=self.producto, cantidad_solicitada=cantidad, cantidad_aprobada=cantidad,
        )
        prop = PropuestaPedido.objects.create(solicitud=sol, usuario_generacion=self.usuario, estado='REVISADA')
        item = ItemPropuesta.objects.create(
            propuesta=prop, item_solicitud=item_sol, producto=self.producto,
            cantidad_solicitada=cantidad, cantidad_propuesta=cantidad,
        )
        la = LoteAsignado.objects.create(item_propuesta=item, lote_ubicacion=lu, cantidad_asignada=cantidad, surtido=surtido)
        if not surtido:
            LoteUbicacion.objects.filter(pk=lu.pk).update(cantidad_reservada=lu.cantidad_reservada + cantidad)
        return la

    def activas(self, lu):
        return sum(
            LoteAsignado.objects.filter(lote_ubicacion=lu, surtido=False).values_list('cantidad_asignada', flat=True)
        )


class ReubicacionTests(EdicionUbicacionesBase):
    def test_reubicar_mueve_la_reserva_a_la_ubicacion_nueva(self):
        """A=100 con 30 reservadas → A=0 y nueva B=100: la reserva pasa a B."""
        la = self.reservar(self.lu_a, 30)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 0}, [(self.ubi['B'].pk, 100)], [], self.usuario)

        lu_b = LoteUbicacion.objects.get(lote=self.lote, ubicacion=self.ubi['B'])
        la.refresh_from_db()
        self.assertEqual(la.lote_ubicacion_id, lu_b.pk)
        self.assertEqual(self.activas(self.lu_a), 0)
        self.assertEqual(self.activas(lu_b), 30)
        self.assertEqual([(m.cantidad, m.origen, m.destino) for m in r.reservas_movidas], [(30, 'A', 'B')])
        self.assertEqual(r.reservas_sin_cubrir, [])
        # Campo denormalizado acompaña al movimiento.
        self.lu_a.refresh_from_db()
        lu_b.refresh_from_db()
        self.assertEqual((self.lu_a.cantidad_reservada, lu_b.cantidad_reservada), (0, 30))
        # El lote sigue cuadrando con sus ubicaciones.
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad_disponible, 100)

    def test_reserva_se_reparte_si_no_cabe_en_una_sola_ubicacion(self):
        """A=100 con 80 reservadas → A=0, B=50, C=50: la reserva se divide 50/30."""
        la = self.reservar(self.lu_a, 80)
        r = aplicar_edicion_ubicaciones(
            self.lote.pk, {self.lu_a.pk: 0}, [(self.ubi['B'].pk, 50), (self.ubi['C'].pk, 50)], [], self.usuario,
        )
        self.assertEqual(self.activas(self.lu_a), 0)
        total_movido = sum(m.cantidad for m in r.reservas_movidas)
        self.assertEqual(total_movido, 80)
        filas = LoteAsignado.objects.filter(item_propuesta=la.item_propuesta).order_by('-cantidad_asignada')
        self.assertEqual(sorted(f.cantidad_asignada for f in filas), [30, 50])
        self.assertTrue(all(f.fecha_asignacion == la.fecha_asignacion for f in filas))

    def test_lo_que_no_cabe_se_queda_y_se_reporta(self):
        """A=100 con 30 reservadas → A=0 sin otra ubicación: se permite, se avisa y no se pierde la reserva."""
        la = self.reservar(self.lu_a, 30)
        LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=100)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 0}, [], [], self.usuario)
        la.refresh_from_db()
        self.assertEqual(la.lote_ubicacion_id, self.lu_a.pk)
        self.assertEqual([(s.cantidad, s.ubicacion) for s in r.reservas_sin_cubrir], [(30, 'A')])
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 0)

    def test_no_toca_reservas_si_hay_piezas_suficientes(self):
        self.reservar(self.lu_a, 30)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 40}, [], [], self.usuario)
        self.assertEqual(r.reservas_movidas, [])
        self.assertEqual(self.activas(self.lu_a), 30)

    def test_registra_movimientos_como_antes(self):
        aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 0}, [(self.ubi['B'].pk, 100)], [], self.usuario)
        motivos = list(MovimientoInventario.objects.filter(lote=self.lote).values_list('tipo_movimiento', 'cantidad', 'motivo'))
        self.assertIn(('AJUSTE_NEGATIVO', 100, 'Ajuste de cantidad en ubicación A (Edición de ubicaciones)'), motivos)
        self.assertIn(('AJUSTE_POSITIVO', 100, 'Nueva ubicación B agregada (Edición de ubicaciones)'), motivos)


class EliminarTests(EdicionUbicacionesBase):
    def test_eliminar_con_reserva_activa_mueve_la_reserva_y_luego_borra(self):
        """La reserva se mueve a B; A queda sin asignaciones y puede borrarse."""
        la = self.reservar(self.lu_a, 30)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {}, [(self.ubi['B'].pk, 100)], [self.lu_a.pk], self.usuario)
        la.refresh_from_db()
        self.assertEqual(la.lote_ubicacion.ubicacion.codigo, 'B')
        self.assertFalse(LoteUbicacion.objects.filter(pk=self.lu_a.pk).exists())
        self.assertEqual(r.eliminadas, ['A'])

    def test_eliminar_con_reserva_que_no_cabe_la_deja_en_cero(self):
        """Sin otra ubicación con piezas, la reserva no puede moverse: A queda en 0 y no se borra."""
        la = self.reservar(self.lu_a, 30)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {}, [], [self.lu_a.pk], self.usuario)
        self.assertTrue(LoteUbicacion.objects.filter(pk=self.lu_a.pk, cantidad=0).exists())
        self.assertEqual(r.conservadas_en_cero, ['A'])
        self.assertEqual([s.cantidad for s in r.reservas_sin_cubrir], [30])
        self.assertTrue(LoteAsignado.objects.filter(pk=la.pk, lote_ubicacion=self.lu_a).exists())

    def test_eliminar_con_historial_surtido_no_borra_el_historial(self):
        la = self.reservar(self.lu_a, 10, surtido=True)
        r = aplicar_edicion_ubicaciones(self.lote.pk, {}, [], [self.lu_a.pk], self.usuario)
        self.assertTrue(LoteAsignado.objects.filter(pk=la.pk, lote_ubicacion=self.lu_a).exists())
        self.assertEqual(r.conservadas_en_cero, ['A'])
        self.assertEqual(r.eliminadas, [])

    def test_eliminar_sin_asignaciones_borra_la_fila(self):
        r = aplicar_edicion_ubicaciones(self.lote.pk, {}, [], [self.lu_a.pk], self.usuario)
        self.assertFalse(LoteUbicacion.objects.filter(pk=self.lu_a.pk).exists())
        self.assertEqual(r.eliminadas, ['A'])
        self.assertTrue(MovimientoInventario.objects.filter(
            lote=self.lote, tipo_movimiento='AJUSTE_NEGATIVO', cantidad=100,
            motivo='Ubicación A eliminada (Edición de ubicaciones)',
        ).exists())


class TodoONadaTests(EdicionUbicacionesBase):
    def test_suma_mayor_al_lote_no_guarda_nada(self):
        with self.assertRaises(EdicionInvalida):
            aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 90}, [(self.ubi['B'].pk, 20)], [], self.usuario)
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 100)
        self.assertFalse(LoteUbicacion.objects.filter(lote=self.lote, ubicacion=self.ubi['B']).exists())

    def test_error_a_la_mitad_no_deja_cambios_parciales(self):
        """Ubicación nueva inexistente: la reducción de A ya aplicada debe revertirse."""
        with self.assertRaises(EdicionInvalida):
            aplicar_edicion_ubicaciones(self.lote.pk, {self.lu_a.pk: 50}, [(999999, 10)], [], self.usuario)
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 100)
        self.assertFalse(MovimientoInventario.objects.filter(lote=self.lote).exists())


class VistaTests(EdicionUbicacionesBase):
    def test_post_reubica_y_muestra_aviso(self):
        self.reservar(self.lu_a, 30)
        self.client.force_login(self.usuario)
        url = reverse('editar_ubicaciones_lote', args=[self.lote.pk])
        resp = self.client.post(url, {
            f'ubicacion_{self.lu_a.pk}_cantidad': '0',
            'nueva_ubicacion_0': str(self.ubi['B'].pk),
            'nueva_cantidad_0': '100',
        }, follow=True)
        textos = [str(m) for m in resp.context['messages']] if resp.context else []
        self.assertTrue(any('movida' in t and 'de A a B' in t for t in textos), textos)
        lu_b = LoteUbicacion.objects.get(lote=self.lote, ubicacion=self.ubi['B'])
        self.assertEqual(self.activas(lu_b), 30)

    def test_get_muestra_columna_de_reservado(self):
        self.reservar(self.lu_a, 30)
        self.client.force_login(self.usuario)
        resp = self.client.get(reverse('editar_ubicaciones_lote', args=[self.lote.pk]))
        self.assertContains(resp, 'Reservado (pedidos)')
        self.assertEqual(resp.context['ubicaciones_actuales'][0].reservado_activo, 30)


class ReporteUbicacionesVaciasTests(EdicionUbicacionesBase):
    def test_ubicacion_que_queda_en_cero_con_asignaciones_aparece_vacia(self):
        """A conserva su fila en 0 (tiene historial de surtido): el reporte la debe listar como vacía."""
        self.reservar(self.lu_a, 10, surtido=True)
        aplicar_edicion_ubicaciones(self.lote.pk, {}, [(self.ubi['B'].pk, 100)], [self.lu_a.pk], self.usuario)
        self.assertTrue(LoteUbicacion.objects.filter(pk=self.lu_a.pk, cantidad=0).exists())

        self.client.force_login(self.usuario)
        resp = self.client.get(reverse('reporte_ubicaciones_vacias'))
        codigos = {u['codigo'] for u in resp.context['page_obj']}
        self.assertIn('A', codigos)
        self.assertNotIn('B', codigos)
