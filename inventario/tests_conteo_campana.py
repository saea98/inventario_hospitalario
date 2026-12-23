"""Pruebas del conteo físico por campaña (fase 1: servidor y API móvil)."""
import datetime as dt
import uuid

from django.contrib.auth.models import Group
from django.test import TestCase

from .conteo_campana_models import (
    CampanaConteo, CapturaConteo, CodigoBarrasProducto, FotoSistemaConteo, LineaConteo, normalizar_lote,
)
from .models import Lote, LoteUbicacion, Producto, User
from . import servicio_conteo_campana as sc
from .servicio_congelamiento import congelar
from .tests_edicion_ubicaciones import EdicionUbicacionesBase


def uid():
    return uuid.uuid4().hex


class ConteoBase(EdicionUbicacionesBase):
    def setUp(self):
        super().setUp()
        grupo, _ = Group.objects.get_or_create(name='Conteo')
        self.ana = User.objects.create_user('ana', 'a@example.com', 'x', almacen=self.almacen)
        self.beto = User.objects.create_user('beto', 'b@example.com', 'x', almacen=self.almacen)
        self.caro = User.objects.create_user('caro', 'c@example.com', 'x', almacen=self.almacen)
        for u in (self.ana, self.beto, self.caro):
            u.groups.add(grupo)
        self.campana = CampanaConteo.objects.create(nombre='Inicial 2027', creada_por=self.usuario)
        congelar(self.almacen, self.usuario, 'Conteo 2027')
        sc.iniciar_almacen(self.campana, self.almacen, self.usuario)
        self.campana.refresh_from_db()

    def capturar(self, usuario, vuelta, cantidad, ubicacion=None, lote='L1', **extra):
        return sc.registrar_captura(
            campana_id=self.campana.pk, almacen_id=self.almacen.pk,
            ubicacion_id=(ubicacion or self.ubi['A']).pk, vuelta=vuelta, usuario=usuario,
            cantidad=cantidad, id_cliente=extra.pop('id_cliente', uid()),
            clave_cnis=self.producto.clave_cnis, numero_lote=lote, **extra)

    def tomar(self, usuario, ubicacion=None):
        return sc.tomar_ubicacion(self.campana.pk, self.almacen.pk, (ubicacion or self.ubi['A']).pk, usuario)

    def terminar(self, usuario, vuelta, ubicacion=None):
        return sc.terminar_vuelta(campana_id=self.campana.pk, almacen_id=self.almacen.pk,
                                  ubicacion_id=(ubicacion or self.ubi['A']).pk, vuelta=vuelta, usuario=usuario)


class InicioTests(ConteoBase):
    def test_iniciar_toma_foto_y_pone_en_conteo(self):
        self.assertEqual(self.campana.estado, CampanaConteo.EN_CONTEO)
        foto = FotoSistemaConteo.objects.get(campana=self.campana)
        self.assertEqual((foto.ubicacion_id, foto.lote_id, foto.cantidad), (self.ubi['A'].pk, self.lote.pk, 100))

    def test_no_inicia_sin_congelar(self):
        from .models import Almacen
        otro = Almacen.objects.create(institucion=self.inst, nombre='Vallejo', codigo='ALM-V')
        with self.assertRaisesRegex(sc.ConteoInvalido, 'Congela primero'):
            sc.iniciar_almacen(self.campana, otro, self.usuario)

    def test_no_inicia_dos_veces(self):
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya está iniciado'):
            sc.iniciar_almacen(self.campana, self.almacen, self.usuario)


class VueltasTests(ConteoBase):
    def test_tres_vueltas_con_personas_distintas(self):
        for n, u in enumerate((self.ana, self.beto, self.caro), start=1):
            uv = self.tomar(u)
            self.assertEqual(uv.vuelta, n)
            self.capturar(u, n, 90 + n)
            self.terminar(u, n)
        linea = LineaConteo.objects.get()
        self.assertEqual((linea.cantidad_1, linea.cantidad_2, linea.cantidad_3), (91, 92, 93))
        self.assertEqual(linea.lote_id, self.lote.pk)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya tiene sus 3 vueltas'):
            self.tomar(User.objects.create_user('dani', 'd@example.com', 'x', almacen=self.almacen))

    def test_la_misma_persona_no_cuenta_dos_vueltas(self):
        self.tomar(self.ana)
        self.terminar(self.ana, 1)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'la debe hacer otra persona'):
            self.tomar(self.ana)

    def test_ubicacion_ocupada_por_otro(self):
        self.tomar(self.ana)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'en conteo \\(vuelta 1\\) por ana'):
            self.tomar(self.beto)
        # Quien la tiene la puede retomar (por ejemplo, tras cerrar la app).
        self.assertEqual(self.tomar(self.ana).vuelta, 1)

    def test_no_se_captura_en_vuelta_ajena_o_terminada(self):
        self.tomar(self.ana)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'no está asignada'):
            self.capturar(self.beto, 1, 5)
        self.terminar(self.ana, 1)
        with self.assertRaisesRegex(sc.ConteoInvalido, 'ya se terminó'):
            self.capturar(self.ana, 1, 5)


class CapturaTests(ConteoBase):
    def test_capturas_se_suman_y_se_anulan(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 60, detalle='2 cajas × 30')
        r = self.capturar(self.ana, 1, 7)
        self.assertEqual(r.total_linea_vuelta, 67)
        c = CapturaConteo.objects.get(cantidad=7)
        total = sc.anular_captura(campana_id=self.campana.pk, almacen_id=self.almacen.pk, captura_id=c.pk, usuario=self.ana)
        self.assertEqual(total, 60)
        self.assertEqual(LineaConteo.objects.get().cantidad_1, 60)

    def test_reintento_con_el_mismo_id_no_duplica(self):
        self.tomar(self.ana)
        clave = uid()
        self.capturar(self.ana, 1, 10, id_cliente=clave)
        r = self.capturar(self.ana, 1, 10, id_cliente=clave)
        self.assertTrue(r.repetida)
        self.assertEqual(CapturaConteo.objects.count(), 1)
        self.assertEqual(LineaConteo.objects.get().cantidad_1, 10)

    def test_lote_con_ceros_a_la_izquierda_es_el_mismo(self):
        self.lote.numero_lote = '438'
        self.lote.save()
        self.tomar(self.ana)
        r = self.capturar(self.ana, 1, 5, lote='000438')
        self.assertTrue(r.lote_conocido)
        self.assertEqual(LineaConteo.objects.get().lote_id, self.lote.pk)
        self.capturar(self.ana, 1, 5, lote='438')
        self.assertEqual(LineaConteo.objects.count(), 1)

    def test_lote_que_el_sistema_no_tiene_crea_linea_nueva(self):
        self.tomar(self.ana)
        r = self.capturar(self.ana, 1, 12, lote='NUEVO-9', fecha_caducidad=dt.date(2028, 6, 30))
        self.assertFalse(r.lote_conocido)
        linea = LineaConteo.objects.get()
        self.assertIsNone(linea.lote_id)
        self.assertEqual(linea.fecha_caducidad, dt.date(2028, 6, 30))

    def test_conteo_ciego_solo_ve_su_vuelta(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 40)
        self.terminar(self.ana, 1)
        self.tomar(self.beto)
        self.assertEqual(sc.lineas_de_mi_vuelta(self.campana.pk, self.almacen.pk, self.ubi['A'].pk, 2, self.beto), [])
        self.capturar(self.beto, 2, 41)
        filas = sc.lineas_de_mi_vuelta(self.campana.pk, self.almacen.pk, self.ubi['A'].pk, 2, self.beto)
        self.assertEqual([f['total'] for f in filas], [41])
        self.assertNotIn('cantidad_sistema', filas[0])

    def test_capturar_no_toca_existencias(self):
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 3)
        self.lu_a.refresh_from_db()
        self.assertEqual(self.lu_a.cantidad, 100)

    def test_usuario_sin_acceso_al_almacen(self):
        from .models import Almacen
        otro = Almacen.objects.create(institucion=self.inst, nombre='Otro', codigo='ALM-O')
        ajeno = User.objects.create_user('ajeno', 'z@example.com', 'x', almacen=otro)
        with self.assertRaises(PermissionError):
            self.tomar(ajeno)


class VerificarLoteTests(ConteoBase):
    def verificar(self, numero):
        return sc.verificar_lote(self.producto.pk, numero, self.almacen.pk)

    def test_lote_existente_con_ceros_y_sin_lote(self):
        r = self.verificar('0L1')
        self.assertTrue(r['existe'])
        self.assertEqual(r['lote']['numero_lote'], 'L1')
        self.assertTrue(r['lote']['en_este_almacen'])
        self.assertTrue(self.verificar('')['existe'])

    def test_lote_nuevo_con_parecidos(self):
        self.lote.numero_lote = 'AB-12345'
        self.lote.save()
        for tecleado in ('AB12345', 'A812345', 'AB 1234S', 'ABI2345', 'AB123456'):
            r = self.verificar(tecleado)
            self.assertFalse(r['existe'], tecleado)
            self.assertEqual([p['numero_lote'] for p in r['parecidos']], ['AB-12345'], tecleado)
        r = self.verificar('ZZ999')
        self.assertEqual((r['existe'], r['parecidos']), (False, []))


class UnidadTests(ConteoBase):
    def test_unidad_en_busqueda_y_en_mi_vuelta(self):
        self.producto.unidad_medida = ' Caja '
        self.producto.save()
        self.assertEqual(sc.buscar_productos(self.producto.clave_cnis)[0]['unidad_medida'], 'CAJA')
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 3)
        lineas = sc.lineas_de_mi_vuelta(self.campana.pk, self.almacen.pk, self.ubi['A'].pk, 1, self.ana)
        self.assertEqual((lineas[0]['unidad_medida'], lineas[0]['total']), ('CAJA', 3))


class CodigosTests(ConteoBase):
    def test_codigo_conocido_da_la_clave(self):
        CodigoBarrasProducto.objects.create(codigo='7501075725605', producto=self.producto, registrado_por=self.usuario)
        r = sc.interpretar_codigo('7501075725605', self.almacen.pk)
        self.assertEqual((r.tipo, r.productos[0]['clave_cnis']), ('producto', self.producto.clave_cnis))

    def test_fechas_de_etiqueta_imss(self):
        r = sc.interpretar_codigo('20250904202709040133', self.almacen.pk)
        self.assertEqual((r.tipo, r.fecha_fabricacion, r.fecha_caducidad),
                         ('fechas', dt.date(2025, 9, 4), dt.date(2027, 9, 4)))

    def test_numero_de_lote_sin_ceros(self):
        self.lote.numero_lote = '438'
        self.lote.save()
        r = sc.interpretar_codigo('000438', self.almacen.pk)
        self.assertEqual(r.tipo, 'lote')
        self.assertEqual(r.lotes[0]['numero_lote'], '438')
        self.assertTrue(r.lotes[0]['en_este_almacen'])

    def test_desconocido_se_asocia_al_capturar(self):
        self.assertEqual(sc.interpretar_codigo('17501128115152', self.almacen.pk).tipo, 'desconocido')
        self.tomar(self.ana)
        self.capturar(self.ana, 1, 100, codigo_leido='17501128115152', asociar_codigo=True)
        self.assertEqual(sc.interpretar_codigo('17501128115152', self.almacen.pk).tipo, 'producto')

    def test_normalizar_lote(self):
        self.assertEqual([normalizar_lote(x) for x in ('000438', ' ab 12 ', '', '000')], ['438', 'AB12', 'S/L', '0'])


class UbicacionesTests(ConteoBase):
    def test_busqueda_manual_y_avance(self):
        self.tomar(self.ana)
        filas = sc.buscar_ubicaciones(self.campana.pk, self.almacen.pk, self.beto, 'a')
        fila = next(f for f in filas if f['codigo'] == 'A')
        self.assertTrue(fila['coincidencia_exacta'])
        self.assertEqual((fila['en_curso_vuelta'], fila['en_curso_usuario']), (1, 'ana'))


class AlcanceAlmacenMovilTests(ConteoBase):
    def setUp(self):
        super().setUp()
        from .models import Almacen, UbicacionAlmacen
        self.otro = Almacen.objects.create(institucion=self.inst, nombre='Vallejo', codigo='ALM-V2')
        UbicacionAlmacen.objects.create(almacen=self.otro, codigo='V01', descripcion='V01')
        congelar(self.otro, self.usuario, 'Conteo Vallejo')
        self.campana_otro = CampanaConteo.objects.create(nombre='Vallejo', creada_por=self.usuario)
        sc.iniciar_almacen(self.campana_otro, self.otro, self.usuario)
        self.ana.is_staff = True
        self.ana.is_superuser = True
        self.ana.save(update_fields=['is_staff', 'is_superuser'])

    def test_usuario_movil_solo_ve_campanas_de_su_almacen(self):
        campanas = sc.campanas_para_usuario(self.ana)
        self.assertEqual(
            [(c.nombre, [a.pk for a in alms]) for c, alms in campanas],
            [('Inicial 2027', [self.almacen.pk])],
        )

    def test_usuario_movil_no_abre_ubicaciones_de_otro_almacen(self):
        filas = sc.buscar_ubicaciones(self.campana.pk, self.almacen.pk, self.ana, 'A')
        self.assertEqual([f['codigo'] for f in filas], ['A'])
        with self.assertRaises(PermissionError):
            sc.buscar_ubicaciones(self.campana_otro.pk, self.otro.pk, self.ana, 'V')


class ApiTests(ConteoBase):
    """Llama a los endpoints de mobile_api/routers/conteo2027_router.py directamente (sin servidor HTTP)."""

    def setUp(self):
        super().setUp()
        from mobile_api.routers import conteo2027_router as api
        self.api = api
        self.c, self.a, self.u = self.campana.pk, self.almacen.pk, self.ubi['A'].pk

    def test_flujo_completo_por_api(self):
        from fastapi import HTTPException
        api = self.api
        self.assertEqual(api.campanas(user=self.ana)[0]['almacenes'][0]['id'], self.a)
        self.assertEqual(api.ubicaciones(self.c, self.a, q='A', user=self.ana)[0]['codigo'], 'A')
        self.assertEqual(api.tomar(self.c, self.a, self.u, user=self.ana)['vuelta'], 1)
        cuerpo = api.CapturaRequest(id_cliente=uid(), vuelta=1, cantidad=25, clave_cnis=self.producto.clave_cnis,
                                    numero_lote='L1', detalle='1 caja × 25')
        self.assertEqual(api.capturar(self.c, self.a, self.u, cuerpo, user=self.ana)['total_linea_vuelta'], 25)
        self.assertEqual(api.lineas(self.c, self.a, self.u, 1, user=self.ana)[0]['total'], 25)
        self.assertTrue(api.terminar(self.c, self.a, self.u, 1, user=self.ana)['terminada'])
        with self.assertRaises(HTTPException) as ctx:
            api.tomar(self.c, self.a, self.u, user=self.ana)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn('otra persona', ctx.exception.detail)

    def test_usuario_sin_rol_de_conteo(self):
        from fastapi import HTTPException
        sin_rol = User.objects.create_user('visitante', 'v@example.com', 'x', almacen=self.almacen)
        with self.assertRaises(HTTPException) as ctx:
            self.api.campanas(user=sin_rol)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_busquedas_de_catalogo(self):
        api = self.api
        self.assertEqual(api.productos(q='9999', user=self.ana)[0]['clave_cnis'], self.producto.clave_cnis)
        self.assertEqual(api.lotes(self.producto.pk, almacen_id=self.a, user=self.ana)[0],
                         {'numero_lote': 'L1', 'fecha_caducidad': self.lote.fecha_caducidad.isoformat(),
                          'en_este_almacen': True})
        r = api.interpretar(codigo='20250904202709040133', almacen_id=self.a, user=self.ana)
        self.assertEqual(r['fecha_caducidad'], '2027-09-04')

    def test_api_rechaza_otro_almacen(self):
        from fastapi import HTTPException
        from .models import Almacen
        otro = Almacen.objects.create(institucion=self.inst, nombre='Vallejo API', codigo='ALM-VA')
        with self.assertRaises(HTTPException) as ctx:
            self.api.ubicaciones(self.c, otro.pk, q='A', user=self.ana)
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(HTTPException) as ctx:
            self.api.lotes(self.producto.pk, almacen_id=otro.pk, user=self.ana)
        self.assertEqual(ctx.exception.status_code, 403)
