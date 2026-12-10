// Lo que llevo capturado en mi vuelta de esta ubicación. Conteo ciego: no se
// muestra la existencia del sistema ni lo que contaron otras vueltas.
import { useFocusEffect } from '@react-navigation/native';
import { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Alert, FlatList, Pressable, Text, View } from 'react-native';

import { conteoApi, fechaLegible, LineaVuelta, unidadDe } from '../api/conteo2027';
import { useAuth } from '../context/AuthContext';
import { RootStackParamList } from '../navigation/types';
import { useColaCapturas } from './ColaCapturas';
import { COLOR, estilos } from './estilos';

type Props = NativeStackScreenProps<RootStackParamList, 'Conteo2027Vuelta'>;

export function VueltaScreen({ route, navigation }: Props) {
  const { campanaId, almacenId, ubicacionId, ubicacionCodigo, vuelta } = route.params;
  const { token } = useAuth();
  const { pendientes, enviados, descartar, reintentar } = useColaCapturas();
  const [lineas, setLineas] = useState<LineaVuelta[] | null>(null);
  const [abierta, setAbierta] = useState<number | null>(null);
  const [ocupado, setOcupado] = useState(false);

  const misPendientes = pendientes.filter(
    (p) => p.ubicacionId === ubicacionId && p.campanaId === campanaId && p.body.vuelta === vuelta,
  );

  const cargar = useCallback(() => {
    if (!token) return;
    conteoApi
      .lineas(token, campanaId, almacenId, ubicacionId, vuelta)
      .then(setLineas)
      .catch((e: Error) => {
        Alert.alert('Error', e.message);
        setLineas([]);
      });
  }, [token, campanaId, almacenId, ubicacionId, vuelta]);

  useFocusEffect(cargar);
  useEffect(cargar, [enviados]);

  useEffect(() => {
    navigation.setOptions({ title: `${ubicacionCodigo} · Vuelta ${vuelta}` });
  }, [navigation, ubicacionCodigo, vuelta]);

  const anular = (capturaId: number, texto: string) => {
    Alert.alert('Anular captura', `¿Anular ${texto}?`, [
      { text: 'No' },
      {
        text: 'Anular',
        style: 'destructive',
        onPress: async () => {
          if (!token) return;
          try {
            await conteoApi.anular(token, campanaId, almacenId, capturaId);
            cargar();
          } catch (e) {
            Alert.alert('Error', (e as Error).message);
          }
        },
      },
    ]);
  };

  const terminar = () => {
    if (misPendientes.length) {
      Alert.alert('Hay capturas sin enviar', 'Espera a que se envíen (o revisa las que tienen error) antes de terminar.');
      return;
    }
    const total = (lineas || []).reduce((s, l) => s + l.total, 0);
    Alert.alert(
      `Terminar vuelta ${vuelta}`,
      `${ubicacionCodigo}: ${(lineas || []).length} claves, ${total.toLocaleString('es-MX')} unidades en total.\n\n` +
        'Lo que no capturaste cuenta como no encontrado. Después ya no podrás modificar esta vuelta.',
      [
        { text: 'Seguir contando' },
        {
          text: 'Terminar',
          onPress: async () => {
            if (!token) return;
            setOcupado(true);
            try {
              await conteoApi.terminar(token, campanaId, almacenId, ubicacionId, vuelta);
              navigation.goBack();
            } catch (e) {
              Alert.alert('Error', (e as Error).message);
            } finally {
              setOcupado(false);
            }
          },
        },
      ],
    );
  };

  if (lineas === null) {
    return (
      <View style={estilos.center}>
        <ActivityIndicator size="large" color={COLOR} />
      </View>
    );
  }

  return (
    <View style={estilos.container}>
      {misPendientes.length ? (
        <View style={misPendientes.some((p) => p.error) ? estilos.error : estilos.aviso}>
          <Text style={misPendientes.some((p) => p.error) ? estilos.errorTexto : estilos.avisoTexto}>
            {misPendientes.length} captura(s) sin enviar. No cierres la app hasta que se envíen.
          </Text>
          {misPendientes.map((p) => (
            <View key={p.body.id_cliente} style={{ marginTop: 6 }}>
              <Text style={estilos.avisoTexto}>• {p.etiqueta}</Text>
              {p.error ? (
                <Pressable onPress={() => descartar(p.body.id_cliente)}>
                  <Text style={estilos.errorTexto}>{p.error} — tocar para descartar</Text>
                </Pressable>
              ) : null}
            </View>
          ))}
          <Pressable onPress={reintentar}>
            <Text style={[estilos.avisoTexto, { fontWeight: '700', marginTop: 6 }]}>Reintentar ahora</Text>
          </Pressable>
        </View>
      ) : null}

      <Pressable
        style={estilos.boton}
        onPress={() =>
          navigation.navigate('Conteo2027Captura', { campanaId, almacenId, ubicacionId, ubicacionCodigo, vuelta })
        }
      >
        <Text style={estilos.botonTexto}>+ Agregar producto</Text>
      </Pressable>

      <FlatList
        style={{ marginTop: 12 }}
        data={lineas}
        keyExtractor={(l) => String(l.linea_id)}
        renderItem={({ item }) => (
          <Pressable style={estilos.fila} onPress={() => setAbierta(abierta === item.linea_id ? null : item.linea_id)}>
            <Text style={estilos.filaTitulo}>
              {item.clave_cnis} · Lote {item.numero_lote}
            </Text>
            <Text style={estilos.filaSub} numberOfLines={2}>
              {item.descripcion}
            </Text>
            <Text style={estilos.filaSub}>
              {item.fecha_caducidad ? `Cad. ${fechaLegible(item.fecha_caducidad)} · ` : ''}
              <Text style={{ fontWeight: '700', color: '#0f172a' }}>{unidadDe(item).texto(item.total)}</Text>
            </Text>
            {abierta === item.linea_id
              ? item.capturas.map((c) => (
                  <Pressable
                    key={c.id}
                    onPress={() => anular(c.id, `${unidadDe(item).texto(c.cantidad)} de las ${c.hora}`)}
                    style={{ marginTop: 6 }}
                  >
                    <Text style={estilos.filaSub}>
                      {c.hora} · {unidadDe(item).texto(c.cantidad)} {c.detalle ? `(${c.detalle})` : ''} — anular
                    </Text>
                  </Pressable>
                ))
              : null}
          </Pressable>
        )}
        ListEmptyComponent={<Text style={estilos.vacio}>Aún no capturas nada en esta ubicación.</Text>}
      />

      <Pressable style={[estilos.botonSecundario, ocupado && estilos.deshabilitado]} disabled={ocupado} onPress={terminar}>
        <Text style={estilos.botonTextoSecundario}>Terminar vuelta {vuelta}</Text>
      </Pressable>
    </View>
  );
}
