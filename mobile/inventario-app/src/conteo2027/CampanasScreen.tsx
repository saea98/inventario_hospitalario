import { NativeStackScreenProps } from '@react-navigation/native-stack';
import React, { useCallback, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, Text, View } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { Campana, conteoApi } from '../api/conteo2027';
import { useAuth } from '../context/AuthContext';
import { RootStackParamList } from '../navigation/types';
import { COLOR, estilos } from './estilos';

type Props = NativeStackScreenProps<RootStackParamList, 'Conteo2027Campanas'>;

export function CampanasScreen({ navigation }: Props) {
  const { token } = useAuth();
  const [campanas, setCampanas] = useState<Campana[] | null>(null);
  const [error, setError] = useState('');

  useFocusEffect(
    useCallback(() => {
      if (!token) return;
      setError('');
      conteoApi
        .campanas(token)
        .then(setCampanas)
        .catch((e: Error) => {
          setError(e.message);
          setCampanas([]);
        });
    }, [token]),
  );

  if (campanas === null) {
    return (
      <View style={estilos.center}>
        <ActivityIndicator size="large" color={COLOR} />
      </View>
    );
  }

  const opciones = campanas.flatMap((c) => c.almacenes.map((a) => ({ campana: c, almacen: a })));

  return (
    <View style={estilos.container}>
      <Text style={estilos.titulo}>Conteo físico</Text>
      <Text style={estilos.sub}>Elige la campaña de tu almacén donde vas a contar.</Text>
      {error ? (
        <View style={estilos.error}>
          <Text style={estilos.errorTexto}>{error}</Text>
        </View>
      ) : null}
      <FlatList
        data={opciones}
        keyExtractor={(o) => `${o.campana.id}-${o.almacen.id}`}
        renderItem={({ item }) => (
          <Pressable
            style={estilos.fila}
            onPress={() =>
              navigation.navigate('Conteo2027Ubicacion', {
                campanaId: item.campana.id,
                campanaNombre: item.campana.nombre,
                almacenId: item.almacen.id,
                almacenNombre: item.almacen.nombre,
              })
            }
          >
            <Text style={estilos.filaTitulo}>{item.almacen.nombre}</Text>
            <Text style={estilos.filaSub}>
              {item.campana.nombre} · {item.campana.vueltas} vueltas
            </Text>
          </Pressable>
        )}
        ListEmptyComponent={
          <Text style={estilos.vacio}>No hay campañas de conteo abiertas en tus almacenes.</Text>
        }
      />
    </View>
  );
}
