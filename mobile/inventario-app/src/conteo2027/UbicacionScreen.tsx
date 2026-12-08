// Elegir la ubicación a contar: se teclea el código o se lee la etiqueta con la cámara.
// Leer la etiqueta solo busca; para tomar la vuelta hay que tocar la ubicación.
import { useFocusEffect } from '@react-navigation/native';
import { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Alert, FlatList, Pressable, Text, TextInput, View } from 'react-native';

import { conteoApi, UbicacionConteo } from '../api/conteo2027';
import { useAuth } from '../context/AuthContext';
import { RootStackParamList } from '../navigation/types';
import { COLOR, estilos } from './estilos';
import { LectorCodigo } from './LectorCodigo';

type Props = NativeStackScreenProps<RootStackParamList, 'Conteo2027Ubicacion'>;

function estadoTexto(u: UbicacionConteo): string {
  if (u.en_curso_vuelta) return `Vuelta ${u.en_curso_vuelta} en curso (${u.en_curso_usuario})`;
  if (u.vueltas_cerradas >= u.vueltas_total) return 'Completa';
  if (u.ya_contada_por_mi) return `${u.vueltas_cerradas}/${u.vueltas_total} · ya la contaste`;
  return `${u.vueltas_cerradas}/${u.vueltas_total} vueltas`;
}

export function UbicacionScreen({ route, navigation }: Props) {
  const { campanaId, campanaNombre, almacenId, almacenNombre } = route.params;
  const { token } = useAuth();
  const [texto, setTexto] = useState('');
  const [filas, setFilas] = useState<UbicacionConteo[]>([]);
  const [cargando, setCargando] = useState(false);
  const [tomando, setTomando] = useState<number | null>(null);
  const [recarga, setRecarga] = useState(0);
  const [camara, setCamara] = useState(false);

  useFocusEffect(useCallback(() => setRecarga((n) => n + 1), []));

  useEffect(() => {
    if (!token) return;
    if (texto.trim().length < 1) {
      setFilas([]);
      return;
    }
    setCargando(true);
    const t = setTimeout(() => {
      conteoApi
        .ubicaciones(token, campanaId, almacenId, texto.trim())
        .then(setFilas)
        .catch((e: Error) => Alert.alert('Error', e.message))
        .finally(() => setCargando(false));
    }, 300);
    return () => clearTimeout(t);
  }, [token, texto, campanaId, almacenId, recarga]);

  const tomar = async (u: UbicacionConteo) => {
    if (!token) return;
    setTomando(u.id);
    try {
      const r = await conteoApi.tomar(token, campanaId, almacenId, u.id);
      navigation.navigate('Conteo2027Vuelta', {
        campanaId,
        almacenId,
        ubicacionId: u.id,
        ubicacionCodigo: r.codigo,
        vuelta: r.vuelta,
      });
    } catch (e) {
      Alert.alert('No se puede contar esta ubicación', (e as Error).message);
    } finally {
      setTomando(null);
    }
  };

  return (
    <View style={estilos.container}>
      <Text style={estilos.titulo}>{almacenNombre}</Text>
      <Text style={estilos.sub}>{campanaNombre}</Text>
      <Text style={estilos.label}>Código de ubicación</Text>
      <TextInput
        style={estilos.input}
        placeholder="Escribe el código, ej. C04.01.12"
        autoCapitalize="characters"
        autoCorrect={false}
        value={texto}
        onChangeText={setTexto}
      />
      <Pressable style={estilos.botonSecundario} onPress={() => setCamara(true)}>
        <Text style={estilos.botonTextoSecundario}>Leer etiqueta con la cámara</Text>
      </Pressable>
      <LectorCodigo
        visible={camara}
        titulo="Etiqueta de ubicación"
        ayuda="Apunta al código de la etiqueta de la ubicación."
        onCerrar={() => setCamara(false)}
        onLeido={(c) => {
          setCamara(false);
          setTexto(c.toUpperCase());
        }}
      />
      {cargando ? <ActivityIndicator style={{ marginTop: 12 }} color={COLOR} /> : null}
      <FlatList
        style={{ marginTop: 12 }}
        data={filas}
        keyExtractor={(u) => String(u.id)}
        keyboardShouldPersistTaps="handled"
        renderItem={({ item }) => (
          <Pressable
            style={[estilos.fila, item.coincidencia_exacta && estilos.filaElegida]}
            disabled={tomando !== null}
            onPress={() => tomar(item)}
          >
            <Text style={estilos.filaTitulo}>{item.codigo}</Text>
            {item.descripcion && item.descripcion !== item.codigo ? (
              <Text style={estilos.filaSub}>{item.descripcion}</Text>
            ) : null}
            <Text style={estilos.filaSub}>{estadoTexto(item)}</Text>
            {tomando === item.id ? <ActivityIndicator color={COLOR} /> : null}
          </Pressable>
        )}
        ListEmptyComponent={
          texto.trim() && !cargando ? <Text style={estilos.vacio}>No hay ubicaciones con ese código.</Text> : null
        }
      />
    </View>
  );
}
