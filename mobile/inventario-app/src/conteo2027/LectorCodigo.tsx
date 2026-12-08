// Lector de códigos de barras con la cámara del celular (fase 3). Lee un código
// y cierra; el código leído pasa por el mismo camino que si se tecleara, así que
// la captura manual sigue funcionando igual en celulares sin cámara o si el
// código no se deja leer.
import { BarcodeScanningResult, BarcodeType, CameraView, useCameraPermissions } from 'expo-camera';
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Linking, Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { COLOR, estilos } from './estilos';

// Etiquetas vistas en almacén: Code128 (lote y fechas IMSS), EAN-13 / ITF-14
// (GTIN), y QR / DataMatrix por si alguna ubicación o proveedor los usa.
const TIPOS: BarcodeType[] = [
  'code128',
  'code39',
  'code93',
  'ean13',
  'ean8',
  'upc_a',
  'upc_e',
  'itf14',
  'codabar',
  'qr',
  'datamatrix',
];

// Quita separadores GS1 (FNC1 llega como \x1d) y otros caracteres de control.
export function limpiarCodigo(texto: string): string {
  return texto.replace(/[\x00-\x1f\x7f]/g, '').trim();
}

type Props = {
  visible: boolean;
  titulo: string;
  ayuda?: string;
  onLeido: (codigo: string) => void;
  onCerrar: () => void;
};

export function LectorCodigo({ visible, titulo, ayuda, onLeido, onCerrar }: Props) {
  const [permiso, pedirPermiso] = useCameraPermissions();
  const [linterna, setLinterna] = useState(false);
  // El escáner dispara varias veces por segundo: solo se usa la primera lectura.
  const leido = useRef(false);
  // El permiso se pide solo una vez por apertura; si lo niega, queda el botón.
  const pedido = useRef(false);

  useEffect(() => {
    if (visible) {
      leido.current = false;
    } else {
      pedido.current = false;
      setLinterna(false);
    }
  }, [visible]);

  useEffect(() => {
    if (visible && !pedido.current && permiso && !permiso.granted && permiso.canAskAgain) {
      pedido.current = true;
      pedirPermiso();
    }
  }, [visible, permiso, pedirPermiso]);

  const alLeer = ({ data }: BarcodeScanningResult) => {
    if (leido.current) return;
    const codigo = limpiarCodigo(data || '');
    if (!codigo) return;
    leido.current = true;
    onLeido(codigo);
  };

  let contenido: React.ReactNode;
  if (!permiso) {
    contenido = (
      <View style={estilos.center}>
        <ActivityIndicator color="#fff" />
      </View>
    );
  } else if (!permiso.granted) {
    contenido = (
      <View style={estilos.center}>
        <Text style={s.textoClaro}>La app no tiene permiso para usar la cámara.</Text>
        <Text style={[s.textoClaro, { marginTop: 8, opacity: 0.8 }]}>Puedes teclear el código a mano.</Text>
        {permiso.canAskAgain ? (
          <Pressable style={[estilos.boton, s.ancho]} onPress={pedirPermiso}>
            <Text style={estilos.botonTexto}>Dar permiso</Text>
          </Pressable>
        ) : (
          <Pressable style={[estilos.boton, s.ancho]} onPress={() => Linking.openSettings()}>
            <Text style={estilos.botonTexto}>Abrir ajustes</Text>
          </Pressable>
        )}
      </View>
    );
  } else {
    contenido = (
      <>
        <CameraView
          style={StyleSheet.absoluteFill}
          facing="back"
          enableTorch={linterna}
          barcodeScannerSettings={{ barcodeTypes: TIPOS }}
          onBarcodeScanned={visible ? alLeer : undefined}
        />
        <View style={s.marcoContenedor} pointerEvents="none">
          <View style={s.marco} />
          <Text style={[s.textoClaro, { marginTop: 16 }]}>
            {ayuda || 'Apunta a un solo código; si la etiqueta tiene varios, tapa los demás con el dedo.'}
          </Text>
        </View>
      </>
    );
  }

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onCerrar} statusBarTranslucent>
      <View style={s.fondo}>
        <View style={s.barra}>
          <Text style={s.titulo}>{titulo}</Text>
        </View>
        <View style={{ flex: 1 }}>{contenido}</View>
        <View style={s.pie}>
          {permiso?.granted ? (
            <Pressable style={[s.botonPie, linterna && { backgroundColor: COLOR }]} onPress={() => setLinterna((v) => !v)}>
              <Text style={s.textoClaro}>{linterna ? 'Apagar luz' : 'Luz'}</Text>
            </Pressable>
          ) : null}
          <Pressable style={s.botonPie} onPress={onCerrar}>
            <Text style={s.textoClaro}>Teclear a mano</Text>
          </Pressable>
        </View>
      </View>
    </Modal>
  );
}

const s = StyleSheet.create({
  fondo: { flex: 1, backgroundColor: '#000' },
  barra: { paddingTop: 52, paddingBottom: 12, paddingHorizontal: 16, backgroundColor: '#000' },
  titulo: { color: '#fff', fontSize: 18, fontWeight: '700' },
  textoClaro: { color: '#fff', textAlign: 'center', fontSize: 15 },
  ancho: { alignSelf: 'stretch', marginTop: 20 },
  marcoContenedor: { ...StyleSheet.absoluteFillObject, justifyContent: 'center', alignItems: 'center', padding: 24 },
  marco: { width: '85%', height: 140, borderWidth: 3, borderColor: '#fff', borderRadius: 12 },
  pie: { flexDirection: 'row', gap: 12, padding: 16, paddingBottom: 36, backgroundColor: '#000' },
  botonPie: {
    flex: 1,
    padding: 14,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: '#fff',
    alignItems: 'center',
  },
});
