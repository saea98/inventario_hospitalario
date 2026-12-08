"""Pruebas del congelamiento de inventario por almacén (conteo físico)."""
import datetime as dt

from django.contrib.auth.models import Group
from django.db import DatabaseError, transaction
from django.test import TestCase
from django.urls import reverse

from .models import Almacen, CongelamientoInventario, LoteUbicacion, MovimientoInventario, UbicacionAlmacen, User
from .servicio_congelamiento import (
    almacen_en_error, congelar, descongelar, permitir_movimientos_en_congelamiento,
)
from .servicio_ubicaciones import aplicar_edicion_ubicaciones
from .tests_edicion_ubicaciones import EdicionUbicacionesBase


class CandadoBaseDeDatosTests(EdicionUbicacionesBase):
    def congelar(self, almacen=None):
        return congelar(almacen or self.almacen, self.usuario, 'Conteo físico inicial 2027')

    def assertRechazado(self, funcion):
        with self.assertRaises(DatabaseError) as ctx:
            with transaction.atomic():
                funcion()
        self.assertEqual(almacen_en_error(ctx.exception), 'Central')

    def test_bloquea_cambio_de_cantidad(self):
        self.congelar()
        self.assertRechazado(lambda: LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=90))
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 100)

    def test_bloquea_edicion_de_ubicaciones_completa(self):
        self.congelar()
        self.assertRechazado(lambda: aplicar_edicion_ubicaciones(
            self.lote.pk, {self.lu_a.pk: 0}, [(self.ubi['B'].pk, 100)], [], self.usuario))
        self.assertFalse(LoteUbicacion.objects.filter(lote=self.lote, ubicacion=self.ubi['B']).exists())
        self.assertFalse(MovimientoInventario.objects.filter(lote=self.lote).exists())

    def test_bloquea_alta_con_piezas_y_borrado_con_piezas(self):
        self.congelar()
        self.assertRechazado(lambda: LoteUbicacion.objects.create(lote=self.lote, ubicacion=self.ubi['B'], cantidad=5))
        self.assertRechazado(lambda: self.lu_a.delete())

    def test_permite_lo_que_no_mueve_piezas(self):
        self.congelar()
        # Reservas: solo cambia el campo de reservado.
        self.reservar(self.lu_a, 30)
        # Alta y borrado de una fila en 0.
        lu_b = LoteUbicacion.objects.create(lote=self.lote, ubicacion=self.ubi['B'], cantidad=0)
        lu_b.delete()

    def test_otro_almacen_sigue_operando(self):
        otro = Almacen.objects.create(institucion=self.inst, nombre='Vallejo', codigo='ALM-V')
        self.congelar(otro)
        LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=90)
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 90)

    def test_liberar_vuelve_a_permitir(self):
        self.congelar()
        descongelar(self.almacen, self.usuario, 'Conteo aplicado')
        LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=90)
        c = CongelamientoInventario.objects.get()
        self.assertFalse(c.activo)
        self.assertEqual(c.motivo_fin, 'Conteo aplicado')

    def test_aplicacion_del_conteo_puede_saltar_el_candado(self):
        self.congelar()
        with permitir_movimientos_en_congelamiento():
            LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=77)
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 77)
        # Fuera del bloque vuelve a estar cerrado.
        self.assertRechazado(lambda: LoteUbicacion.objects.filter(pk=self.lu_a.pk).update(cantidad=70))

    def test_un_solo_congelamiento_activo_por_almacen(self):
        self.congelar()
        with self.assertRaises(ValueError):
            self.congelar()
        with self.assertRaises(ValueError):
            congelar(self.almacen, self.usuario, '   ')


class PantallasTests(EdicionUbicacionesBase):
    def test_edicion_en_almacen_congelado_avisa_y_no_guarda(self):
        congelar(self.almacen, self.usuario, 'Conteo 2027')
        self.client.force_login(self.usuario)
        url = reverse('editar_ubicaciones_lote', args=[self.lote.pk])
        resp = self.client.post(url, {
            f'ubicacion_{self.lu_a.pk}_cantidad': '0',
            'nueva_ubicacion_0': str(self.ubi['B'].pk),
            'nueva_cantidad_0': '100',
        }, HTTP_REFERER='http://testserver' + url, follow=True)
        self.assertEqual(resp.redirect_chain, [('http://testserver' + url, 302)])
        textos = [str(m) for m in resp.context['messages']]
        self.assertEqual(len(textos), 1, textos)
        self.assertIn('congelado por conteo físico', textos[0])
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 100)
        self.assertFalse(LoteUbicacion.objects.filter(lote=self.lote, ubicacion=self.ubi['B']).exists())

    def test_peticion_ajax_recibe_423(self):
        congelar(self.almacen, self.usuario, 'Conteo 2027')
        self.client.force_login(self.usuario)
        resp = self.client.post(
            reverse('editar_ubicaciones_lote', args=[self.lote.pk]),
            {f'ubicacion_{self.lu_a.pk}_cantidad': '50'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 423)
        self.assertTrue(resp.json()['congelado'])

    def test_aviso_en_todas_las_paginas(self):
        congelar(self.almacen, self.usuario, 'Conteo 2027', dt.date(2027, 1, 7))
        self.client.force_login(self.usuario)
        resp = self.client.get(reverse('editar_ubicaciones_lote', args=[self.lote.pk]))
        self.assertContains(resp, 'Inventario congelado por conteo físico')
        self.assertContains(resp, 'hasta 07/01/2027')

    def test_supervisor_congela_y_libera_desde_la_pantalla(self):
        sup = User.objects.create_user('supervisor', 's@example.com', 'x')
        sup.groups.add(Group.objects.get_or_create(name='Supervisión')[0])
        self.client.force_login(sup)
        url = reverse('congelamiento_inventario')
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {'almacen_id': self.almacen.pk, 'accion': 'congelar', 'motivo': 'Conteo 2027',
                               'fin_previsto': '2027-01-07'})
        c = CongelamientoInventario.objects.get(activo=True)
        self.assertEqual((c.usuario_inicio, c.fin_previsto), (sup, dt.date(2027, 1, 7)))
        self.client.post(url, {'almacen_id': self.almacen.pk, 'accion': 'descongelar', 'motivo': 'Listo'})
        self.assertFalse(CongelamientoInventario.objects.filter(activo=True).exists())

    def test_usuario_sin_rol_no_puede_congelar(self):
        otro = User.objects.create_user('almacenista', 'a@example.com', 'x')
        self.client.force_login(otro)
        resp = self.client.post(reverse('congelamiento_inventario'),
                                {'almacen_id': self.almacen.pk, 'accion': 'congelar', 'motivo': 'x'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(CongelamientoInventario.objects.exists())


class ApiMovilTests(TestCase):
    def test_rechazo_del_candado_se_responde_con_423(self):
        from mobile_api.routers.conteos_router import _http_error
        exc = DatabaseError('INVENTARIO_CONGELADO: el almacén Central está congelado por conteo físico; ...')
        http = _http_error(exc)
        self.assertEqual(http.status_code, 423)
        self.assertIn('«Central»', http.detail)
