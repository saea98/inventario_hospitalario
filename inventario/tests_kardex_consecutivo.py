import datetime as dt
from io import BytesIO

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .kardex_consecutivo import construir_kardex_consecutivo
from .models import (
    Almacen, CategoriaProducto, Institucion, Lote, LoteUbicacion, MovimientoInventario,
    Producto, TipoInstitucion, UbicacionAlmacen,
)


class KardexConsecutivoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_superuser('prueba', 'p@example.com', 'x')
        tipo = TipoInstitucion.objects.first() or TipoInstitucion.objects.create(
            tipo=TipoInstitucion._meta.get_field('tipo').choices[0][0]
        )
        inst = Institucion.objects.create(clue='DFTEST00001', denominacion='Prueba', tipo_institucion=tipo)
        almacen = Almacen.objects.create(institucion=inst, nombre='Vallejo', codigo='ALM-T')
        cat = CategoriaProducto.objects.create(nombre='Cat prueba')
        producto = Producto.objects.create(clave_cnis='010.000.9999.00', descripcion='Prueba', categoria=cat)
        hoy = dt.date.today()
        cls.lote = Lote.objects.create(
            numero_lote='L1', producto=producto, institucion=inst, almacen=almacen,
            cantidad_inicial=100, cantidad_disponible=70, precio_unitario=1, valor_total=70,
            fecha_recepcion=hoy, fecha_caducidad=hoy + dt.timedelta(days=365),
        )
        for codigo, cantidad in (('A', 50), ('B', 20)):
            ubicacion = UbicacionAlmacen.objects.create(almacen=almacen, codigo=codigo, descripcion=codigo)
            LoteUbicacion.objects.create(lote=cls.lote, ubicacion=ubicacion, cantidad=cantidad)

        def movimiento(tipo_mov, cantidad, antes, despues, **extra):
            return MovimientoInventario.objects.create(
                lote=cls.lote, tipo_movimiento=tipo_mov, cantidad=cantidad,
                cantidad_anterior=antes, cantidad_nueva=despues,
                motivo=extra.pop('motivo', 'Prueba'), usuario=cls.usuario, **extra,
            )

        movimiento('ENTRADA', 100, 0, 100)
        movimiento('SALIDA', 40, 100, 60, folio='=1+1')
        movimiento('AJUSTE_POSITIVO', 5, 60, 65)
        movimiento('SALIDA', 99, 65, 0, anulado=True)
        movimiento('AJUSTE_DATOS_LOTE', 1, 65, 65)

    def test_existencia_sigue_regla_de_reportes(self):
        kardex = construir_kardex_consecutivo(self.lote)
        self.assertEqual([f['existencia'] for f in kardex['filas']], [105, 65, 70])
        self.assertEqual(kardex['saldo_inicial'], 5)
        self.assertEqual(kardex['diferencia'], 5)
        self.assertEqual(kardex['ubicacion'], 'A (50) / B (20)')
        self.assertEqual(kardex['etiqueta_clave'], 'CLAVE CNIS')

    def test_pantalla_excel_y_boton_en_lista(self):
        self.client.force_login(self.usuario)
        pantalla = self.client.get(reverse('kardex_consecutivo_lote', args=[self.lote.id]))
        self.assertContains(pantalla, 'diferencia +5')

        excel = self.client.get(reverse('kardex_consecutivo_excel', args=[self.lote.id]))
        self.assertEqual(excel.status_code, 200)
        ws = openpyxl.load_workbook(BytesIO(excel.content)).active
        self.assertEqual(ws['B1'].value, '010.000.9999.00')
        self.assertEqual((ws['C4'].value, ws['D5'].value, ws['E6'].value), (100, 40, 70))
        self.assertEqual(ws['J5'].data_type, 's')
        self.assertIn('diferencia +5', ws['A24'].value)

        lista = self.client.get(reverse('lista_lotes'))
        self.assertContains(lista, reverse('kardex_consecutivo_lote', args=[self.lote.id]))

    def test_no_redirige_a_sitios_externos(self):
        self.client.force_login(self.usuario)
        url = reverse('kardex_consecutivo_lote', args=[self.lote.id])
        respuesta = self.client.get(url, {'next': 'https://example.org/'})
        self.assertNotContains(respuesta, 'example.org')

    def test_ajuste_registrado_dos_veces_se_cuenta_una(self):
        for motivo in ('Ajuste de inventario por almacén.',
                       'Ajuste de cantidad en ubicación A (Edición de ubicaciones)'):
            MovimientoInventario.objects.create(
                lote=self.lote, tipo_movimiento='AJUSTE_POSITIVO', cantidad=10,
                cantidad_anterior=65, cantidad_nueva=75, motivo=motivo, usuario=self.usuario,
            )
        kardex = construir_kardex_consecutivo(self.lote)
        self.assertEqual(kardex['repetidos'], 1)
        self.assertEqual(len(kardex['filas']), 4)
        self.assertIn('se cuenta 1', kardex['filas'][-1]['unidad_medica'])
        self.assertEqual(kardex['filas'][-1]['existencia'], 70)
        self.assertEqual(MovimientoInventario.objects.filter(cantidad=10).count(), 2)
