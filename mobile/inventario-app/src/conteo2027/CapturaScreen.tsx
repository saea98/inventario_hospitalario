// Captura de una clave + lote en la ubicación: código de la caja (cámara o
// teclado), clave, lote, caducidad y cantidad.
import { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useEffect, useMemo, useState } from 'react';
import { ActivityIndicator, Alert, Pressable, ScrollView, Text, TextInput, View } from 'react-native';

import {
  CodigoInterpretado,
  conteoApi,
  fechaDesdeTexto,
  fechaLegible,
  LoteConocido,
  normalizarLote,
  nuevoIdCliente,
  Producto,
  textoDesdeFecha,
  VerificacionLote,
} from '../api/conteo2027';
import { useAuth } from '../context/AuthContext';
import { RootStackParamList } from '../navigation/types';
import { useColaCapturas } from './ColaCapturas';
import { COLOR, estilos } from './estilos';
import { LectorCodigo } from './LectorCodigo';

type Props = NativeStackScreenProps<RootStackParamList, 'Conteo2027Captura'>;

// Con más lotes que esto, la lista se recorta y el campo de lote sirve de filtro.
const LOTES_A_LA_VISTA = 12;

const entero = (t: string) => {
  const n = parseInt(t.replace(/\D/g, ''), 10);
  return Number.isFinite(n) ? n : 0;
};

export function CapturaScreen({ route, navigation }: Props) {
  const { campanaId, almacenId, ubicacionId, ubicacionCodigo, vuelta } = route.params;
  const { token } = useAuth();
  const { agregar } = useColaCapturas();

  const [codigo, setCodigo] = useState('');
  const [codigoSinAsociar, setCodigoSinAsociar] = useState('');
  const [interpretado, setInterpretado] = useState<CodigoInterpretado | null>(null);
  const [buscando, setBuscando] = useState(false);
  const [camara, setCamara] = useState(false);
  const [ultimoLeido, setUltimoLeido] = useState('');

  const [textoProducto, setTextoProducto] = useState('');
  const [productos, setProductos] = useState<Producto[]>([]);
  const [producto, setProducto] = useState<Producto | null>(null);

  const [lotes, setLotes] = useState<LoteConocido[]>([]);
  const [lote, setLote] = useState('');
  const [caducidad, setCaducidad] = useState('');
  const [fabricacion, setFabricacion] = useState<string | null>(null);
  // Resultado de verificar el lote tecleado, con el texto al que corresponde.
  const [verificacion, setVerificacion] = useState<{ texto: string; r: VerificacionLote } | null>(null);

  const [cajas, setCajas] = useState('');
  const [porCaja, setPorCaja] = useState('');
  const [sueltas, setSueltas] = useState('');
  const [guardadas, setGuardadas] = useState(0);

  useEffect(() => {
    navigation.setOptions({ title: `${ubicacionCodigo} · Vuelta ${vuelta}` });
  }, [navigation, ubicacionCodigo, vuelta]);

  // Búsqueda de clave por texto (CNIS o descripción).
  useEffect(() => {
    if (!token || producto || textoProducto.trim().length < 3) {
      setProductos([]);
      return;
    }
    const t = setTimeout(() => {
      conteoApi.productos(token, textoProducto.trim()).then(setProductos).catch(() => setProductos([]));
    }, 350);
    return () => clearTimeout(t);
  }, [token, textoProducto, producto]);

  // Lotes registrados de la clave elegida (sin cantidades).
  useEffect(() => {
    if (!token || !producto) {
      setLotes([]);
      return;
    }
    conteoApi.lotes(token, producto.id, almacenId).then(setLotes).catch(() => setLotes([]));
  }, [token, producto, almacenId]);

  // Lote de la lista que corresponde a lo tecleado (mismo lote aunque cambien ceros o espacios).
  const loteDeLista = useMemo(() => {
    const norm = normalizarLote(lote);
    return norm === 'S/L' ? null : lotes.find((l) => normalizarLote(l.numero_lote) === norm) ?? null;
  }, [lote, lotes]);

  // Lotes a la vista: los que contienen lo tecleado; sin texto, los primeros.
  const lotesVisibles = useMemo(() => {
    const norm = lote.trim() ? normalizarLote(lote) : '';
    const filtrados = norm ? lotes.filter((l) => normalizarLote(l.numero_lote).includes(norm)) : lotes;
    return filtrados.slice(0, LOTES_A_LA_VISTA);
  }, [lote, lotes]);

  // Lote tecleado que no está en la lista: se pregunta al servidor si existe (la lista puede estar recortada).
  useEffect(() => {
    const texto = lote.trim();
    if (!token || !producto || !texto || loteDeLista) {
      setVerificacion(null);
      return;
    }
    const t = setTimeout(() => {
      conteoApi
        .verificarLote(token, producto.id, texto, almacenId)
        .then((r) => setVerificacion({ texto, r }))
        .catch(() => setVerificacion(null));
    }, 500);
    return () => clearTimeout(t);
  }, [token, producto, lote, loteDeLista, almacenId]);

  const verificacionActual = verificacion && verificacion.texto === lote.trim() ? verificacion.r : null;
  const loteNuevo = Boolean(verificacionActual && !verificacionActual.existe);

  const caducidadIso = fechaDesdeTexto(caducidad);
  const total = entero(cajas) * entero(porCaja) + entero(sueltas);
  const detalle = useMemo(() => {
    const partes = [];
    if (entero(cajas) && entero(porCaja)) partes.push(`${entero(cajas)} cajas × ${entero(porCaja)}`);
    if (entero(sueltas)) partes.push(`${entero(sueltas)} sueltas`);
    return partes.join(' + ');
  }, [cajas, porCaja, sueltas]);

  const elegirProducto = (p: Producto) => {
    setProducto(p);
    setTextoProducto('');
    setProductos([]);
  };

  const elegirLote = (l: LoteConocido) => {
    setLote(l.numero_lote);
    if (l.fecha_caducidad) setCaducidad(textoDesdeFecha(l.fecha_caducidad));
  };

  const interpretar = async (leido?: string) => {
    const texto = (leido ?? codigo).trim();
    if (!token || !texto) return;
    setBuscando(true);
    try {
      const r = await conteoApi.interpretar(token, texto, almacenId);
      setInterpretado(r);
      setUltimoLeido(texto);
      if (r.tipo === 'producto' && r.productos[0]) {
        elegirProducto(r.productos[0]);
      } else if (r.tipo === 'lote' && r.lotes.length === 1) {
        elegirProducto(r.lotes[0].producto);
        elegirLote(r.lotes[0]);
      } else if (r.tipo === 'fechas') {
        if (r.fecha_caducidad) setCaducidad(textoDesdeFecha(r.fecha_caducidad));
        setFabricacion(r.fecha_fabricacion);
      } else if (r.tipo === 'desconocido') {
        setCodigoSinAsociar(texto);
      }
      setCodigo('');
    } catch (e) {
      Alert.alert('Error', (e as Error).message);
    } finally {
      setBuscando(false);
    }
  };

  const limpiar = () => {
    setProducto(null);
    setLote('');
    setCaducidad('');
    setFabricacion(null);
    setCajas('');
    setPorCaja('');
    setSueltas('');
    setInterpretado(null);
    setUltimoLeido('');
    setCodigoSinAsociar('');
    setVerificacion(null);
  };

  // Si el lote no está en la lista ni se verificó todavía, se pregunta antes de guardar.
  // Sin red no se bloquea: la captura entra a la cola y el supervisor lo verá en Diferencias.
  const esLoteNuevo = async (): Promise<boolean> => {
    const texto = lote.trim();
    if (!token || !producto || !texto || loteDeLista) return false;
    if (verificacionActual) return !verificacionActual.existe;
    try {
      const r = await conteoApi.verificarLote(token, producto.id, texto, almacenId);
      setVerificacion({ texto, r });
      return !r.existe;
    } catch {
      return false;
    }
  };

  const guardar = async () => {
    if (!producto) return Alert.alert('Falta la clave', 'Elige la clave CNIS del producto.');
    if (caducidad && !caducidadIso) return Alert.alert('Caducidad inválida', 'Escríbela como DD/MM/AAAA.');
    if (total <= 0) return Alert.alert('Falta la cantidad', 'Captura cajas × piezas por caja y/o piezas sueltas.');
    if (await esLoteNuevo()) {
      return Alert.alert(
        'Lote nuevo',
        `El lote ${lote.trim()} no existe en el sistema para ${producto.clave_cnis}. ` +
          'Revisa la etiqueta: si es correcto, se dará de alta al aplicar el conteo.',
        [
          { text: 'Corregir', style: 'cancel' },
          { text: 'Es correcto, guardar', onPress: registrar },
        ],
      );
    }
    registrar();
  };

  const registrar = () => {
    if (!producto) return;
    const loteFinal = lote.trim() || 'S/L';
    const id = nuevoIdCliente();
    agregar({
      campanaId,
      almacenId,
      ubicacionId,
      etiqueta: `${producto.clave_cnis} lote ${loteFinal}: ${total} pzas`,
      body: {
        id_cliente: id,
        vuelta,
        cantidad: total,
        producto_id: producto.id,
        numero_lote: loteFinal,
        fecha_caducidad: caducidadIso,
        fecha_fabricacion: fabricacion,
        detalle,
        codigo_leido: codigoSinAsociar,
        asociar_codigo: Boolean(codigoSinAsociar),
      },
    });
    setGuardadas((n) => n + 1);
    limpiar();
  };

  return (
    <ScrollView style={estilos.container} keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 48 }}>
      {guardadas ? (
        <View style={estilos.aviso}>
          <Text style={estilos.avisoTexto}>
            {guardadas} captura(s) guardada(s) en esta pantalla. Regresa para ver el total de la ubicación.
          </Text>
        </View>
      ) : null}

      <Text style={estilos.label}>Código de la caja (opcional)</Text>
      <View style={estilos.filaHorizontal}>
        <TextInput
          style={[estilos.input, { flex: 1 }]}
          placeholder="Código de barras, lote o clave"
          autoCapitalize="characters"
          autoCorrect={false}
          value={codigo}
          onChangeText={setCodigo}
          onSubmitEditing={() => interpretar()}
          returnKeyType="search"
        />
        <Pressable style={[estilos.boton, { marginTop: 0, paddingHorizontal: 16 }]} onPress={() => interpretar()}>
          {buscando ? <ActivityIndicator color="#fff" /> : <Text style={estilos.botonTexto}>Leer</Text>}
        </Pressable>
      </View>
      <Pressable style={estilos.botonSecundario} disabled={buscando} onPress={() => setCamara(true)}>
        <Text style={estilos.botonTextoSecundario}>Escanear con la cámara</Text>
      </Pressable>
      <LectorCodigo
        visible={camara}
        titulo="Código de la caja"
        ayuda="Lee el código del lote, el de fechas o el de producto; uno a la vez."
        onCerrar={() => setCamara(false)}
        onLeido={(c) => {
          setCamara(false);
          interpretar(c);
        }}
      />
      {interpretado ? (
        <Text style={[estilos.sub, { marginTop: 6 }]}>
          Leído: {ultimoLeido}
          {interpretado.mensaje ? ` · ${interpretado.mensaje}` : ''}
        </Text>
      ) : null}
      {codigoSinAsociar && producto ? (
        <Text style={[estilos.sub, { marginTop: 6 }]}>
          El código {codigoSinAsociar} quedará asociado a {producto.clave_cnis} al guardar.
        </Text>
      ) : null}
      {interpretado?.tipo === 'lote' && interpretado.lotes.length > 1 && !producto ? (
        <View style={{ marginTop: 8 }}>
          <Text style={estilos.sub}>Ese lote existe en varias claves. Elige la correcta:</Text>
          {interpretado.lotes.map((l, i) => (
            <Pressable
              key={i}
              style={estilos.fila}
              onPress={() => {
                elegirProducto(l.producto);
                elegirLote(l);
              }}
            >
              <Text style={estilos.filaTitulo}>{l.producto.clave_cnis}</Text>
              <Text style={estilos.filaSub} numberOfLines={2}>
                {l.producto.descripcion}
              </Text>
            </Pressable>
          ))}
        </View>
      ) : null}

      <Text style={estilos.label}>Clave CNIS</Text>
      {producto ? (
        <Pressable style={[estilos.fila, estilos.filaElegida]} onPress={() => setProducto(null)}>
          <Text style={estilos.filaTitulo}>{producto.clave_cnis}</Text>
          <Text style={estilos.filaSub} numberOfLines={3}>
            {producto.descripcion}
          </Text>
          <Text style={[estilos.filaSub, { color: COLOR }]}>Tocar para cambiar</Text>
        </Pressable>
      ) : (
        <>
          <TextInput
            style={estilos.input}
            placeholder="Clave o descripción (mín. 3 letras)"
            autoCorrect={false}
            value={textoProducto}
            onChangeText={setTextoProducto}
          />
          {productos.map((p) => (
            <Pressable key={p.id} style={[estilos.fila, { marginTop: 6 }]} onPress={() => elegirProducto(p)}>
              <Text style={estilos.filaTitulo}>{p.clave_cnis}</Text>
              <Text style={estilos.filaSub} numberOfLines={2}>
                {p.descripcion}
              </Text>
            </Pressable>
          ))}
          {codigoSinAsociar ? (
            <Text style={[estilos.sub, { marginTop: 6 }]}>
              El código {codigoSinAsociar} quedará asociado a la clave que elijas.
            </Text>
          ) : null}
        </>
      )}

      {producto ? (
        <>
          <Text style={estilos.label}>Lote</Text>
          {lotesVisibles.length ? (
            <View style={{ flexDirection: 'row', flexWrap: 'wrap' }}>
              {lotesVisibles.map((l) => (
                <Pressable
                  key={l.numero_lote}
                  style={[estilos.chip, lote === l.numero_lote && estilos.chipActivo]}
                  onPress={() => elegirLote(l)}
                >
                  <Text style={[estilos.chipTexto, lote === l.numero_lote && estilos.chipTextoActivo]}>
                    {l.numero_lote}
                    {l.en_este_almacen ? '' : ' *'}
                  </Text>
                </Pressable>
              ))}
            </View>
          ) : null}
          <TextInput
            style={estilos.input}
            placeholder="Número de lote (vacío = sin lote)"
            autoCapitalize="characters"
            autoCorrect={false}
            value={lote}
            onChangeText={setLote}
          />
          {lotes.length > LOTES_A_LA_VISTA && !lote.trim() ? (
            <Text style={estilos.sub}>
              Se muestran {LOTES_A_LA_VISTA} de {lotes.length} lotes: escribe parte del lote para filtrar.
            </Text>
          ) : null}
          {lotesVisibles.some((l) => !l.en_este_almacen) ? (
            <Text style={estilos.sub}>* Lote registrado en otro almacén.</Text>
          ) : null}
          {loteDeLista || verificacionActual?.existe ? (
            <Text style={[estilos.sub, { marginTop: 4, color: COLOR }]}>
              ✓ Lote registrado
              {(loteDeLista ?? verificacionActual?.lote)?.en_este_almacen === false ? ' en otro almacén' : ''}
            </Text>
          ) : null}
          {loteNuevo && verificacionActual ? (
            <View style={[estilos.error, { marginTop: 8, marginBottom: 0 }]}>
              <Text style={estilos.errorTexto}>
                Este lote no existe en el sistema para esta clave. Revisa la etiqueta; si es correcto, se dará de alta
                al aplicar el conteo.
              </Text>
              {verificacionActual.parecidos.length ? (
                <>
                  <Text style={[estilos.errorTexto, { marginTop: 6, fontWeight: '600' }]}>¿Quisiste decir?</Text>
                  <View style={{ flexDirection: 'row', flexWrap: 'wrap' }}>
                    {verificacionActual.parecidos.map((l) => (
                      <Pressable key={l.numero_lote} style={estilos.chip} onPress={() => elegirLote(l)}>
                        <Text style={estilos.chipTexto}>
                          {l.numero_lote}
                          {l.en_este_almacen ? '' : ' *'}
                        </Text>
                      </Pressable>
                    ))}
                  </View>
                </>
              ) : null}
            </View>
          ) : null}

          <Text style={estilos.label}>Caducidad (DD/MM/AAAA)</Text>
          <TextInput
            style={estilos.input}
            placeholder="04/09/2027"
            keyboardType="numbers-and-punctuation"
            value={caducidad}
            onChangeText={setCaducidad}
          />
          {caducidad ? (
            <Text style={[estilos.sub, { marginTop: 4, color: caducidadIso ? COLOR : '#b91c1c' }]}>
              {caducidadIso ? fechaLegible(caducidadIso) : 'Fecha inválida'}
            </Text>
          ) : null}

          <Text style={estilos.label}>Cantidad</Text>
          <View style={estilos.filaHorizontal}>
            <TextInput
              style={[estilos.input, { flex: 1 }]}
              placeholder="Cajas"
              keyboardType="number-pad"
              value={cajas}
              onChangeText={setCajas}
            />
            <TextInput
              style={[estilos.input, { flex: 1 }]}
              placeholder="Pzas por caja"
              keyboardType="number-pad"
              value={porCaja}
              onChangeText={setPorCaja}
            />
          </View>
          <TextInput
            style={[estilos.input, { marginTop: 8 }]}
            placeholder="Piezas sueltas"
            keyboardType="number-pad"
            value={sueltas}
            onChangeText={setSueltas}
          />
          <Text style={estilos.total}>{total.toLocaleString('es-MX')} pzas</Text>
          {detalle ? <Text style={[estilos.sub, { textAlign: 'center' }]}>{detalle}</Text> : null}

          <Pressable style={[estilos.boton, total <= 0 && estilos.deshabilitado]} onPress={guardar}>
            <Text style={estilos.botonTexto}>Guardar</Text>
          </Pressable>
        </>
      ) : null}
    </ScrollView>
  );
}
