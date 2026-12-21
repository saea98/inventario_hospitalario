"""Pruebas de la carpeta del inventario físico (anexos 3, 4, 5, 6, 8, 9 y 11)."""
import datetime as dt
from decimal import Decimal
from io import BytesIO

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from .conteo_campana_models import FotoSistemaConteo
from .models import Lote, OrdenSuministro
from . import servicio_carpeta_conteo as sc
from .tests_supervision_conteo import SupervisionBase


class CriteriosTests(SimpleTestCase):
    def test_partida(self):
        self.assertEqual(sc.normalizar_partida('25301'), '25301')
        self.assertEqual(sc.normalizar_partida('2541'), '25401')
        for malo in ('N/A', '000', None, '', 'GSR-09-02-2026-09178220-U013'):
            self.assertIsNone(sc.normalizar_partida(malo), malo)

    def test_partida_por_categoria(self):
        self.assertEqual(sc.partida_por_categoria('MEDICAMENTO'), '25301')
        self.assertEqual(sc.partida_por_categoria('MATERIAL DE CURACIÓN'), '25401')
        self.assertEqual(sc.partida_por_categoria('MATERIALES, ACCESORIOS Y SUMINISTROS DE LABORATÓRIO'), '25501')
        self.assertEqual(sc.partida_por_categoria(
            'REFACCIONES Y ACCESORIOS MENORES DE EQUIPO E INSTRUMENTAL MÈDICO Y DE LABORATORIO'), '29501')
        self.assertIsNone(sc.partida_por_categoria('DIETOLOGÍA'))

    def test_fuente_de_orden(self):
        self.assertEqual(sc.fuente_de_orden('IMB-09-02-2026-09275489-U013'), 'U013')
        self.assertEqual(sc.fuente_de_orden('ZIMB-09-02-2025-09074044-U0013'), 'U013')
        self.assertEqual(sc.fuente_de_orden('IMB-09-02-2026-09260322-E001'), 'E001')
        self.assertIsNone(sc.fuente_de_orden('FRESNO-IMSS BIENESTAR'))
        self.assertIsNone(sc.fuente_de_orden('SIN GUION'))

    def test_sumar_meses(self):
        self.assertEqual(sc.sumar_meses(dt.date(2027, 1, 31), 1), dt.date(2027, 2, 28))
        self.assertEqual(sc.sumar_meses(dt.date(2027, 1, 14), 12), dt.date(2028, 1, 14))


class CarpetaBase(SupervisionBase):
    def setUp(self):
        super().setUp()
        self.orden = OrdenSuministro.objects.create(
            numero_orden='IMB-09-02-2026-09275489-U0013', partida_presupuestal='N/A', fecha_orden=dt.date(2026, 2, 1))
        Lote.objects.filter(pk=self.lote.pk).update(partida='2531', orden_suministro=self.orden, precio_unitario=10)

    def carpeta(self, fecha=None):
        return sc.armar_carpeta(self.campana, self.almacen, fecha)

    def una_fila(self, carpeta=None):
        carpeta = carpeta or self.carpeta()
        self.assertEqual(len(carpeta.filas), 1, carpeta.filas)
        return carpeta.filas[0]


class CarpetaTests(CarpetaBase):
    def test_antes_de_contar_solo_cifra_inicial(self):
        f = self.una_fila()
        self.assertEqual((f.partida, f.fuente, f.inicial, f.precio), ('25301', 'U013', 100, Decimal('10.00')))
        self.assertEqual(f.conteos, [None, None, None])
        self.assertIsNone(f.existencia)
        self.assertTrue(f.pendiente)

    def test_resultado_con_faltante(self):
        self.contar([92, 90, 90])
        f = self.una_fila()
        self.assertEqual((f.conteos, f.existencia, f.diferencia), ([92, 90, 90], 90, -10))
        self.assertEqual((f.importe_existencia, f.importe_menos, f.importe_mas),
                         (Decimal('900.00'), Decimal('-100.00'), Decimal('0')))
        [g] = self.carpeta().diferencias_por_partida()
        self.assertEqual((g['partida'], g['fuente'], g['importe'], g['menos'], g['mas']),
                         ('25301', 'U013', Decimal('900.00'), Decimal('-100.00'), Decimal('0')))

    def test_conteo_por_vuelta_solo_cuando_todas_las_ubicaciones_la_terminan(self):
        lote2 = Lote.objects.create(
            numero_lote='L2', producto=self.producto, institucion=self.inst, almacen=self.almacen,
            cantidad_inicial=50, cantidad_disponible=50, precio_unitario=Decimal('0.01'), valor_total=1,
            fecha_recepcion=dt.date.today(), partida='2531', orden_suministro=self.orden)
        FotoSistemaConteo.objects.create(campana=self.campana, ubicacion=self.ubi['B'], lote=lote2, cantidad=50)
        self.contar([100, 100, 100])
        f = self.una_fila()
        self.assertEqual(f.inicial, 150)
        self.assertEqual(f.conteos, [None, None, None])  # falta contar B
        # L2 no tiene precio real: toma el promedio de la clave (10), así que el ponderado queda en 10.
        self.assertEqual(f.precio, Decimal('10.00'))
        self.assertTrue(f.precio_estimado)
        self.contar([50, 50, 40], ubicacion=self.ubi['B'], lote='L2')
        f = self.una_fila()
        self.assertEqual((f.conteos, f.existencia, f.diferencia), ([150, 150, 140], 140, -10))

    def test_lote_nuevo_hereda_partida_y_fuente_de_la_clave(self):
        self.contar([100, 100, 100])
        self.contar([7, 7, 7], ubicacion=self.ubi['B'], lote='NUEVO')
        f = self.una_fila()
        self.assertEqual((f.inicial, f.existencia, f.importe_mas), (100, 107, Decimal('70.00')))

    def test_recursos_propios(self):
        self.assertEqual(len(self.carpeta().filas_imss()), 1)
        with override_settings(CONTEO_FUENTES_RECURSOS_PROPIOS=['U013']):
            c = self.carpeta()
            self.assertEqual((len(c.filas_imss()), len(c.filas_propias())), (0, 1))

    def test_caducos_y_proximos(self):
        hoy = dt.date(2027, 1, 14)
        Lote.objects.filter(pk=self.lote.pk).update(fecha_caducidad=dt.date(2026, 12, 31))
        self.assertEqual(len(self.carpeta(hoy).caducos()), 1)
        lote = self.carpeta(hoy).caducos()[0]
        self.assertTrue(lote.pendiente)  # sin contar: se reporta la cifra del sistema
        self.assertEqual((lote.cantidad, lote.importe), (100, Decimal('1000.00')))
        Lote.objects.filter(pk=self.lote.pk).update(fecha_caducidad=dt.date(2027, 5, 1))
        c = self.carpeta(hoy)
        self.assertEqual((len(c.caducos()), len(c.proximos(6)), len(c.proximos(3))), (0, 1, 0))
        self.contar([80, 80, 80])
        self.assertEqual(self.carpeta(hoy).proximos(6)[0].cantidad, 80)

    def test_sin_partida_usa_categoria(self):
        Lote.objects.filter(pk=self.lote.pk).update(partida=None)
        self.producto.categoria.nombre = 'MATERIAL DE CURACIÓN'
        self.producto.categoria.save()
        self.assertEqual(self.una_fila().partida, '25401')

    def test_concentrado(self):
        self.contar([90, 90, 90])
        [a] = sc.concentrado(self.campana)
        partidas = dict(a['partidas'])
        self.assertEqual(list(partidas)[:2], ['25101', '25301'])
        self.assertEqual(partidas['25301'], {'piezas': 90, 'monto': Decimal('900.00')})
        self.assertEqual(a['clues'], self.inst.clue)


class CarpetaVistasTests(CarpetaBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.usuario)
        self.url = reverse('conteo2027_carpeta', args=[self.campana.pk, self.almacen.pk])

    def libro(self, respuesta):
        self.assertEqual(respuesta.status_code, 200)
        return load_workbook(BytesIO(respuesta.content))

    def valores(self, ws):
        return list(ws.iter_rows(values_only=True))

    def test_pantalla(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'Carpeta de inventario')
        self.assertContains(r, 'U013')

    def test_libro_completo(self):
        self.contar([90, 90, 90])
        wb = self.libro(self.client.get(self.url, {'anexo': 'todos'}))
        self.assertEqual(wb.sheetnames, ['ANEXO 3 LISTADO GENERAL', 'ANEXO 4 IMSS-BIENESTAR',
                                         'ANEXO 5 RECURSOS PROPIOS', 'ANEXO 6 DIFERENCIAS',
                                         'ANEXO 8 CADUCOS', 'ANEXO 9 PROX A CADUCAR'])
        filas = self.valores(wb['ANEXO 4 IMSS-BIENESTAR'])
        renglon = next(f for f in filas if f[2] == self.producto.clave_cnis)
        self.assertEqual(renglon[:15], (1, 'U013', self.producto.clave_cnis, 'Prueba', 'PIEZA', 100, 10, 90, 90, 90,
                                        90, 900, -10, -100, 0))
        self.assertTrue(any(f[0] and str(f[0]).startswith('PARTIDA: 25301') for f in filas))
        total = next(f for f in filas if f[4] == 'TOTAL')
        self.assertEqual((total[5], total[10], total[11]), (100, 90, 900))

    def test_un_anexo(self):
        wb = self.libro(self.client.get(self.url, {'anexo': '3'}))
        self.assertEqual(wb.sheetnames, ['ANEXO 3 LISTADO GENERAL'])

    def test_concentrado(self):
        self.contar([90, 90, 90])
        wb = self.libro(self.client.get(reverse('conteo2027_concentrado', args=[self.campana.pk])))
        filas = self.valores(wb.active)
        self.assertIn((1, None, self.inst.clue, self.almacen.nombre, '25301', 90, 900), filas)
