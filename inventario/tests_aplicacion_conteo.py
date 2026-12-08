"""Pruebas del cierre, simulación, aplicación y reversa del conteo físico (fase 5)."""
import datetime as dt
from io import BytesIO

from django.db import IntegrityError, InternalError, transaction
from django.urls import reverse
from openpyxl import load_workbook

from .conteo_campana_models import AplicacionConteo, CampanaAlmacen, CampanaConteo
from .models import Lote, LoteUbicacion, MovimientoInventario
from .pedidos_models import LoteAsignado
from . import servicio_aplicacion_conteo as sa
from . import servicio_conteo_campana as sc
from . import servicio_supervision_conteo as ss
from .servicio_congelamiento import descongelar
from .tests_supervision_conteo import SupervisionBase


class AplicacionBase(SupervisionBase):
    def cerrar(self):
        return sa.cerrar_conteo(self.campana, self.almacen, self.usuario)

    def aplicar(self, **kw):
        return sa.aplicar(self.campana, self.almacen, self.usuario, **kw)

    def lu(self, ubicacion='A', lote=None):
        return LoteUbicacion.objects.get(lote=lote or self.lote, ubicacion=self.ubi[ubicacion])


class CierreTests(AplicacionBase):
    def test_no_cierra_con_vueltas_en_curso(self):
        self.tomar(self.ana)
        with self.assertRaisesRegex(sc.ConteoInvalido, '1 vuelta\\(s\\) en curso: A \\(vuelta 1, ana\\)'):
            self.cerrar()

    def test_cerrado_la_app_no_acepta_nada(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 10)
        self.terminar(self.ana, 1)
        self.cerrar()
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya se cerró'):
            self.tomar(self.beto)
        self.assertEqual(sc.campanas_para_usuario(self.beto), [])
        with self.assertRaisesRegex(sc.ConteoInvalido, 'está cerrado'):
            ss.reabrir_vuelta(self.campana, self.ubi['A'], 1, self.usuario, 'x')

    def test_reabrir(self):
        self.cerrar()
        sa.reabrir_conteo(self.campana, self.almacen, self.usuario)
        self.assertEqual(self.tomar(self.ana).vuelta, 1)


class SimulacionTests(AplicacionBase):
    def test_simulacion_solo_ubicaciones_completas(self):
        self.contar([90, 90, 90])
        self.contar([7, 7], ubicacion=self.ubi['B'], lote='L1')  # B solo tiene 2 vueltas
        plan = sa.simular(self.campana, self.almacen)
        self.assertEqual([(c.ubicacion_codigo, c.anterior, c.nueva) for c in plan.cambios], [('A', 100, 90)])
        self.assertEqual(plan.ubicaciones_pendientes, ['B'])
        self.assertEqual(plan.resumen()['piezas_menos'], 10)

    def test_simular_no_escribe(self):
        self.contar([0, 0, 0])
        sa.simular(self.campana, self.almacen)
        self.assertEqual(self.lu().cantidad, 100)
        self.assertFalse(MovimientoInventario.objects.filter(documento_referencia__startswith='CONTEO').exists())


class AplicarTests(AplicacionBase):
    def test_requiere_cierre_y_confirmar_pendientes(self):
        self.contar([90, 90, 90])
        with self.assertRaisesRegex(sc.ConteoInvalido, 'Primero cierra'):
            self.aplicar()
        self.tomar(self.ana, self.ubi['B'])
        self.terminar(self.ana, 1, self.ubi['B'])
        self.cerrar()
        with self.assertRaisesRegex(sc.ConteoInvalido, '1 ubicación\\(es\\) sin sus vueltas completas'):
            self.aplicar()
        ap = self.aplicar(incluir_pendientes=True)
        self.assertTrue(ap.incluyo_pendientes)

    def test_ajusta_registra_movimiento_y_sincroniza_lote(self):
        self.contar([90, 90, 92])  # se usa la última vuelta
        self.cerrar()
        ap = self.aplicar()
        self.assertEqual(self.lu().cantidad, 92)
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad_disponible, 92)
        mov = MovimientoInventario.objects.get(documento_referencia=f'CONTEO:{ap.pk}')
        self.assertEqual((mov.tipo_movimiento, mov.cantidad, mov.cantidad_anterior, mov.cantidad_nueva),
                         ('AJUSTE_NEGATIVO', 8, 100, 92))
        self.campana.refresh_from_db()
        self.assertEqual(self.campana.estado, CampanaConteo.APLICADA)

    def test_no_encontrado_queda_en_cero(self):
        self.contar([0, 0, 0])
        self.cerrar()
        self.aplicar()
        self.assertEqual(self.lu().cantidad, 0)

    def test_lote_existente_en_otra_ubicacion_y_lote_nuevo(self):
        self.contar([100, 100, 100])
        cad = dt.date(2028, 4, 30)
        for n, u in enumerate((self.ana, self.beto, self.caro), start=1):
            self.tomar(u, self.ubi['B'])
            self.capturar(u, n, 30, ubicacion=self.ubi['B'], lote='0L1')  # mismo lote, otra ubicación
            self.capturar(u, n, 12, ubicacion=self.ubi['B'], lote='NUEVO-9', fecha_caducidad=cad)
            self.terminar(u, n, self.ubi['B'])
        self.cerrar()
        plan = sa.simular(self.campana, self.almacen)
        self.assertEqual(sorted(c.accion for c in plan.cambios), ['Agregar a la ubicación', 'Crear lote'])
        self.aplicar()
        self.assertEqual(self.lu('B').cantidad, 30)
        nuevo = Lote.objects.get(numero_lote='NUEVO-9')
        self.assertEqual((nuevo.almacen_id, nuevo.fecha_caducidad, nuevo.cantidad_disponible), (self.almacen.pk, cad, 12))
        self.assertEqual(self.lu('B', nuevo).cantidad, 12)
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad_disponible, 130)

    def test_mueve_reservas_al_lote_en_otra_ubicacion(self):
        self.reservar(self.lu_a, 80)
        LoteUbicacion.objects.create(lote=self.lote, ubicacion=self.ubi['B'], cantidad=0)
        self.contar([60, 60, 60])
        self.contar([40, 40, 40], ubicacion=self.ubi['B'])
        self.cerrar()
        ap = self.aplicar()
        self.assertEqual(LoteAsignado.objects.get(lote_ubicacion=self.lu('B')).cantidad_asignada, 20)
        self.assertEqual(ap.resumen['reservas_movidas'][0]['cantidad'], 20)
        self.assertEqual(ap.resumen['reservas_sin_cubrir'], [])

    def test_reserva_sin_cubrir_se_reporta(self):
        self.reservar(self.lu_a, 80)
        self.contar([50, 50, 50])
        self.cerrar()
        ap = self.aplicar()
        self.assertEqual(ap.resumen['reservas_sin_cubrir'][0]['cantidad'], 30)

    def test_no_aplica_dos_veces_ni_sin_congelar(self):
        self.contar([90, 90, 90])
        self.cerrar()
        self.aplicar()
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya está aplicado'):
            self.aplicar()
        descongelar(self.almacen, self.usuario, 'fin')
        with self.assertRaisesRegex(sc.ConteoInvalido, 'congelado'):
            self.aplicar()

    def test_el_congelamiento_sigue_bloqueando_fuera_de_la_aplicacion(self):
        self.contar([90, 90, 90])
        self.cerrar()
        self.aplicar()
        with self.assertRaises((InternalError, IntegrityError, Exception)):
            with transaction.atomic():
                LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=1)
        self.assertEqual(self.lu().cantidad, 90)


class RevertirTests(AplicacionBase):
    def test_revierte_todo(self):
        self.contar([90, 90, 90])
        for n, u in enumerate((self.ana, self.beto, self.caro), start=1):
            self.tomar(u, self.ubi['B'])
            self.capturar(u, n, 12, ubicacion=self.ubi['B'], lote='NUEVO-9')
            self.terminar(u, n, self.ubi['B'])
        self.cerrar()
        ap = self.aplicar()
        sa.revertir(ap, self.usuario, 'Se aplicó antes de tiempo')
        self.assertEqual(self.lu().cantidad, 100)
        self.assertFalse(Lote.objects.filter(numero_lote='NUEVO-9').exists())
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad_disponible, 100)
        ap.refresh_from_db()
        self.assertFalse(ap.activa)
        self.campana.refresh_from_db()
        self.assertEqual(self.campana.estado, CampanaConteo.EN_CONTEO)
        # Se puede volver a aplicar.
        self.assertEqual(self.aplicar().resumen['cambios'], 2)

    def test_no_revierte_con_almacen_liberado(self):
        self.contar([90, 90, 90])
        self.cerrar()
        ap = self.aplicar()
        descongelar(self.almacen, self.usuario, 'fin')
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya se liberó'):
            sa.revertir(ap, self.usuario, 'x')

    def test_reabrir_requiere_revertir(self):
        self.cerrar()
        self.aplicar(incluir_pendientes=True)  # A no se contó: queda sin cambio
        with self.assertRaisesRegex(sc.ConteoInvalido, 'revierte'):
            sa.reabrir_conteo(self.campana, self.almacen, self.usuario)


class VistaAplicacionTests(AplicacionBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.usuario)
        self.url = reverse('conteo2027_aplicacion', args=[self.campana.pk, self.almacen.pk])

    def test_flujo_web(self):
        self.contar([90, 90, 90])
        self.assertContains(self.client.get(self.url), 'preliminar')
        r = self.client.get(self.url, {'formato': 'excel'})
        ws = load_workbook(BytesIO(r.content))['Cambios']
        self.assertEqual([c.value for c in ws[2]][:8], ['A', self.producto.clave_cnis, 'Prueba', 'L1', 'Ajustar', 100, 90, -10])

        self.client.post(self.url, {'accion': 'cerrar'})
        self.assertTrue(CampanaAlmacen.objects.get().cerrado)
        r = self.client.post(self.url, {'accion': 'aplicar', 'confirmacion': 'no'}, follow=True)
        self.assertContains(r, 'Escribe APLICAR')
        r = self.client.post(self.url, {'accion': 'aplicar', 'confirmacion': 'aplicar'}, follow=True)
        self.assertContains(r, 'Conteo aplicado')
        self.assertEqual(self.lu().cantidad, 90)
        ap = AplicacionConteo.objects.get()
        r = self.client.post(self.url, {'accion': 'revertir', 'aplicacion_id': ap.pk, 'motivo': 'prueba'}, follow=True)
        self.assertContains(r, 'revertida')
        self.assertEqual(self.lu().cantidad, 100)

    def test_contador_no_aplica(self):
        self.cerrar()
        self.client.force_login(self.ana)
        self.client.post(self.url, {'accion': 'aplicar', 'confirmacion': 'APLICAR'})
        self.assertFalse(AplicacionConteo.objects.exists())


class ReversaExactaTests(AplicacionBase):
    def test_regresa_reservas_divididas_y_total_descuadrado(self):
        asig = self.reservar(self.lu_a, 80)
        LoteUbicacion.objects.create(lote=self.lote, ubicacion=self.ubi['B'], cantidad=0)
        Lote.objects.filter(pk=self.lote.pk).update(cantidad_disponible=97)  # venía descuadrado
        self.contar([60, 60, 60])
        self.contar([40, 40, 40], ubicacion=self.ubi['B'])
        self.cerrar()
        ap = self.aplicar()
        self.assertEqual(LoteAsignado.objects.filter(surtido=False).count(), 2)  # la reserva se dividió
        sa.revertir(ap, self.usuario, 'prueba')
        asig_actual = LoteAsignado.objects.get(surtido=False)
        self.assertEqual((asig_actual.pk, asig_actual.lote_ubicacion_id, asig_actual.cantidad_asignada),
                         (asig.pk, self.lu_a.pk, 80))
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad_disponible, 97)
        self.assertEqual((self.lu().cantidad, self.lu('B').cantidad), (100, 0))
