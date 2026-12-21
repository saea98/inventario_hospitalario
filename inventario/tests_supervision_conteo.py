"""Pruebas de la supervisión del conteo físico por campaña (fase 4)."""
from io import BytesIO

from django.urls import reverse
from openpyxl import load_workbook

from .conteo_campana_models import BitacoraConteo, CapturaConteo, LineaConteo, UbicacionVuelta
from .models import LoteUbicacion, User
from . import servicio_conteo_campana as sc
from . import servicio_supervision_conteo as ss
from .tests_conteo_campana import ConteoBase


class SupervisionBase(ConteoBase):
    def contar(self, cantidades, ubicacion=None, lote='L1'):
        """Cuenta la ubicación con ana, beto y caro (una vuelta cada quien)."""
        for n, (u, cant) in enumerate(zip((self.ana, self.beto, self.caro), cantidades), start=1):
            self.tomar(u, ubicacion)
            if cant:
                self.capturar(u, n, cant, ubicacion=ubicacion, lote=lote)
            self.terminar(u, n, ubicacion)

    def fila(self, **filtro):
        filas = [f for f in ss.diferencias(self.campana, self.almacen)
                 if all(getattr(f, k) == v for k, v in filtro.items())]
        self.assertEqual(len(filas), 1, filas)
        return filas[0]


class DiferenciasTests(SupervisionBase):
    def test_pendiente_mientras_faltan_vueltas(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 100)
        self.terminar(self.ana, 1)
        f = self.fila(ubicacion_id=self.ubi['A'].pk)
        self.assertEqual(f.estado, ss.PENDIENTE)
        self.assertEqual(f.conteos, [100, None, None])
        self.assertIsNone(f.diferencia)

    def test_coincide(self):
        self.contar([100, 100, 100])
        f = self.fila()
        self.assertEqual((f.estado, f.sistema, f.diferencia), (ss.COINCIDE, 100, 0))

    def test_vueltas_distintas(self):
        self.contar([100, 98, 100])
        self.assertEqual(self.fila().estado, ss.DIFIERE_VUELTAS)

    def test_distinto_al_sistema_y_faltante(self):
        self.contar([90, 90, 90])
        f = self.fila()
        self.assertEqual((f.estado, f.diferencia, f.tipo), (ss.DIFIERE_SISTEMA, -10, 'Faltante'))

    def test_vuelta_terminada_sin_captura_cuenta_cero(self):
        self.contar([0, 0, 0])
        f = self.fila()
        self.assertEqual((f.conteos, f.tipo), ([0, 0, 0], 'No encontrado'))

    def test_lote_nuevo_y_lote_con_ceros(self):
        self.contar([5, 5, 5], ubicacion=self.ubi['B'], lote='NUEVO')
        f = self.fila(ubicacion_id=self.ubi['B'].pk)
        self.assertEqual((f.sistema, f.final, f.tipo), (None, 5, 'No estaba en el sistema'))
        # El lote tecleado con ceros a la izquierda empata con el del sistema.
        self.contar([100, 100, 100], lote='0L1')
        self.assertEqual(self.fila(ubicacion_id=self.ubi['A'].pk).estado, ss.COINCIDE)

    def test_resumen_almacen(self):
        self.contar([100, 100, 100])
        self.tomar(self.ana, self.ubi['B'])
        r = ss.resumen_almacen(self.campana, self.almacen)
        self.assertEqual(r['ubicaciones_foto'], 1)
        self.assertEqual(r['completas_foto'], 1)
        self.assertEqual(r['porcentaje'], 100.0)
        self.assertEqual(r['en_curso'], 1)
        self.assertEqual(r['contadas_fuera_foto'], 1)
        self.assertEqual(r['cerradas_por_vuelta'], {1: 1, 2: 1, 3: 1})


class LotesAlmacenTests(SupervisionBase):
    def por_lote(self, numero='L1'):
        filas = [f for f in ss.lotes_almacen(self.campana, self.almacen) if f.numero_lote == numero]
        self.assertEqual(len(filas), 1, filas)
        return filas[0]

    def test_no_encontrado_en_ninguna_ubicacion(self):
        self.contar([0, 0, 0])
        f = self.por_lote()
        self.assertEqual((f.estado, f.sistema, f.contado, f.diferencia), (ss.LOTE_NO_ENCONTRADO, 100, 0, -100))
        self.assertEqual(f.ubicaciones_sistema, ['A'])

    def test_no_encontrado_aunque_falten_vueltas(self):
        self.tomar(self.ana)
        self.terminar(self.ana, 1)
        self.assertEqual(self.por_lote().estado, ss.LOTE_NO_ENCONTRADO)

    def test_encontrado_en_otra_ubicacion(self):
        self.contar([0, 0, 0])
        self.contar([100, 100, 100], ubicacion=self.ubi['B'])
        f = self.por_lote()
        self.assertEqual((f.estado, f.contado, f.diferencia), (ss.LOTE_REUBICADO, 100, 0))
        self.assertEqual(f.ubicaciones_encontrado, ['B'])

    def test_en_conteo_faltante_y_nuevo(self):
        self.contar([60, 60, 60])
        self.tomar(self.ana, self.ubi['B'])
        self.capturar(self.ana, 1, 30, ubicacion=self.ubi['B'])
        self.terminar(self.ana, 1, self.ubi['B'])
        self.assertEqual(self.por_lote().estado, ss.LOTE_EN_CONTEO)
        for u, n in ((self.beto, 2), (self.caro, 3)):
            self.tomar(u, self.ubi['B'])
            self.capturar(u, n, 30, ubicacion=self.ubi['B'])
            self.terminar(u, n, self.ubi['B'])
        f = self.por_lote()
        self.assertEqual((f.estado, f.contado, f.diferencia), (ss.LOTE_FALTANTE, 90, -10))
        self.contar([5, 5, 5], ubicacion=self.ubi['C'], lote='NUEVO')
        self.assertEqual(self.por_lote('NUEVO').estado, ss.LOTE_NUEVO)

    def test_coincide(self):
        self.contar([100, 100, 100], lote='0L1')
        self.assertEqual(self.por_lote().estado, ss.LOTE_COINCIDE)


class AccionesTests(SupervisionBase):
    def test_reabrir_ultima_vuelta(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 50)
        self.terminar(self.ana, 1)
        ss.reabrir_vuelta(self.campana, self.ubi['A'], 1, self.usuario, 'Faltó una caja')
        uv = UbicacionVuelta.objects.get()
        self.assertFalse(uv.cerrada)
        # La misma persona la retoma y sigue capturando.
        self.assertEqual(self.tomar(self.ana).pk, uv.pk)
        self.capturar(self.ana, 1, 50)
        self.assertEqual(LineaConteo.objects.get().cantidad_1, 100)
        self.assertEqual(BitacoraConteo.objects.get().accion, BitacoraConteo.REABRIR)

    def test_solo_la_ultima_vuelta(self):
        self.contar([100, 100])
        with self.assertRaisesRegex(sc.ConteoInvalido, 'última vuelta \\(la 2\\)'):
            ss.reabrir_vuelta(self.campana, self.ubi['A'], 1, self.usuario, 'x')
        with self.assertRaisesRegex(sc.ConteoInvalido, 'última vuelta'):
            ss.liberar_vuelta(self.campana, self.ubi['A'], 1, self.usuario, 'x')

    def test_liberar_anula_y_otra_persona_recuenta(self):
        self.contar([100, 70])
        n = ss.liberar_vuelta(self.campana, self.ubi['A'], 2, self.usuario, 'Conteo dudoso')
        self.assertEqual(n, 1)
        self.assertFalse(UbicacionVuelta.objects.filter(vuelta=2).exists())
        self.assertIsNone(LineaConteo.objects.get().cantidad_2)
        self.assertTrue(CapturaConteo.objects.get(vuelta=2).anulada)
        # beto ya no tiene vuelta; caro toma la 2 y cuenta de nuevo.
        self.assertEqual(self.tomar(self.caro).vuelta, 2)
        self.capturar(self.caro, 2, 100)
        self.assertEqual(LineaConteo.objects.get().cantidad_2, 100)
        self.assertIn('beto', BitacoraConteo.objects.get().detalle)

    def test_liberar_vuelta_en_curso(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 10)
        ss.liberar_vuelta(self.campana, self.ubi['A'], 1, self.usuario, 'Se fue sin terminar')
        self.assertEqual(self.tomar(self.beto).vuelta, 1)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'no está asignada'):
            self.capturar(self.ana, 1, 5)

    def test_requiere_motivo_y_permiso(self):
        self.tomar(self.ana)
        self.terminar(self.ana, 1)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'motivo'):
            ss.reabrir_vuelta(self.campana, self.ubi['A'], 1, self.usuario, '  ')
        with self.assertRaises(PermissionError):
            ss.reabrir_vuelta(self.campana, self.ubi['A'], 1, self.beto, 'x')

    def test_no_toca_existencias(self):
        self.contar([1, 2, 3])
        ss.liberar_vuelta(self.campana, self.ubi['A'], 3, self.usuario, 'x')
        self.assertEqual(LoteUbicacion.objects.get().cantidad, 100)


class VistasTests(SupervisionBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.usuario)

    def test_pantallas(self):
        self.contar([100, 98, 100])
        for nombre, kw in (
            ('conteo2027_supervision', {}),
            ('conteo2027_almacen', {'campana_id': self.campana.pk, 'almacen_id': self.almacen.pk}),
            ('conteo2027_seguimiento', {'campana_id': self.campana.pk, 'almacen_id': self.almacen.pk}),
            ('conteo2027_diferencias', {'campana_id': self.campana.pk, 'almacen_id': self.almacen.pk}),
            ('conteo2027_lotes', {'campana_id': self.campana.pk, 'almacen_id': self.almacen.pk}),
            ('conteo2027_ubicacion', {'campana_id': self.campana.pk, 'ubicacion_id': self.ubi['A'].pk}),
        ):
            r = self.client.get(reverse(nombre, kwargs=kw))
            self.assertEqual(r.status_code, 200, nombre)
        r = self.client.get(reverse('conteo2027_almacen', args=[self.campana.pk, self.almacen.pk]))
        self.assertContains(r, 'Dashboard')
        self.assertContains(r, 'Seguimiento detallado')
        r = self.client.get(reverse('conteo2027_seguimiento', args=[self.campana.pk, self.almacen.pk]),
                            {'clave': 'x-no-existe'})
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('conteo2027_diferencias', args=[self.campana.pk, self.almacen.pk]))
        self.assertContains(r, 'Vueltas distintas')

    def test_excel(self):
        self.contar([90, 90, 90])
        r = self.client.get(reverse('conteo2027_diferencias', args=[self.campana.pk, self.almacen.pk]),
                            {'formato': 'excel'})
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content))['Diferencias']
        self.assertEqual(ws['A2'].value, 'A')
        self.assertEqual([c.value for c in ws[2]][6:12], [100, 90, 90, 90, -10, 'Faltante'])

    def test_lotes_no_encontrados(self):
        self.contar([0, 0, 0])
        url = reverse('conteo2027_lotes', args=[self.campana.pk, self.almacen.pk])
        r = self.client.get(url)
        self.assertContains(r, 'no se han encontrado en ninguna ubicación')
        self.assertContains(r, 'al aplicar, estos lotes quedarán en 0')
        r = self.client.get(reverse('conteo2027_almacen', args=[self.campana.pk, self.almacen.pk]))
        self.assertContains(r, 'Ver lotes no encontrados')
        r = self.client.get(url, {'formato': 'excel'})
        ws = load_workbook(BytesIO(r.content))['Por lote']
        self.assertEqual([c.value for c in ws[2]][4:10], [100, 0, -100, 'No encontrado', 'A', None])

    def test_liberar_desde_la_web(self):
        self.tomar(self.ana)
        self.terminar(self.ana, 1)
        url = reverse('conteo2027_ubicacion', args=[self.campana.pk, self.ubi['A'].pk])
        r = self.client.post(url, {'accion': 'liberar', 'vuelta': 1, 'motivo': 'Recontar'}, follow=True)
        self.assertContains(r, 'liberada')
        self.assertFalse(UbicacionVuelta.objects.exists())

    def test_contador_no_entra(self):
        self.client.force_login(self.ana)
        r = self.client.get(reverse('conteo2027_supervision'))
        self.assertEqual(r.status_code, 302)
        r = self.client.post(reverse('conteo2027_ubicacion', args=[self.campana.pk, self.ubi['A'].pk]),
                             {'accion': 'liberar', 'vuelta': 1, 'motivo': 'x'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(BitacoraConteo.objects.count(), 0)


class SinPermisoUsuario(SupervisionBase):
    def test_puede_supervisar(self):
        self.assertTrue(ss.puede_supervisar(self.usuario))
        self.assertFalse(ss.puede_supervisar(self.ana))
        sup = User.objects.create_user('sup', 's@example.com', 'x')
        from django.contrib.auth.models import Group
        sup.groups.add(Group.objects.get_or_create(name='Supervisión')[0])
        self.assertTrue(ss.puede_supervisar(sup))
