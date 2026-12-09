import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import {
  API_URL_LOCAL_EJEMPLO,
  API_URL_PRODUCCION,
  DEFAULT_API_URL,
  esUrlLocal,
  getApiUrl,
  setApiUrl,
} from '../api/client';
import { useAuth } from '../context/AuthContext';

export function LoginScreen() {
  const { login } = useAuth();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [apiUrl, setApiUrlDraft] = useState(DEFAULT_API_URL);
  const [mostrarServidor, setMostrarServidor] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const actual = getApiUrl();
    setApiUrlDraft(actual);
    // En Android abrir el panel si aún no hay URL LAN (facilita pegar la IP).
    setMostrarServidor(true);
  }, []);

  const onSubmit = async () => {
    if (!username.trim() || !password) {
      Alert.alert('Datos incompletos', 'Ingrese usuario y contraseña.');
      return;
    }
    setLoading(true);
    try {
      const guardada = await setApiUrl(apiUrl);
      await login(username.trim(), password);
      if (esUrlLocal(guardada)) {
        // Confirmación útil en pruebas: se ve qué servidor usó.
        console.log('API URL', guardada);
      }
    } catch (error) {
      Alert.alert(
        'Error',
        `${error instanceof Error ? error.message : 'No se pudo iniciar sesión'}\n\nServidor: ${apiUrl}`,
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={styles.flex}
      behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
      keyboardVerticalOffset={Platform.OS === 'android' ? 24 : 0}
    >
      <ScrollView
        contentContainerStyle={styles.container}
        keyboardShouldPersistTaps="always"
        keyboardDismissMode="on-drag"
      >
        <Text style={styles.title}>Conteo físico</Text>
        <Text style={styles.subtitle}>Inventario hospitalario</Text>

        <TextInput
          style={styles.input}
          placeholder="Usuario Django"
          autoCapitalize="none"
          autoCorrect={false}
          value={username}
          onChangeText={setUsername}
        />
        <TextInput
          style={styles.input}
          placeholder="Contraseña"
          secureTextEntry
          value={password}
          onChangeText={setPassword}
        />

        <Pressable onPress={() => setMostrarServidor((v) => !v)} style={styles.linkServidor}>
          <Text style={styles.linkServidorTexto}>
            {mostrarServidor ? '▾' : '▸'} Servidor / URL de API (pruebas)
          </Text>
        </Pressable>

        {mostrarServidor ? (
          <View style={styles.servidorBox}>
            <Text style={styles.hint}>
              Misma WiFi que la Mac. Escriba o pegue la URL completa.
              {'\n'}Actual sugerida: {API_URL_LOCAL_EJEMPLO}
            </Text>
            <TextInput
              style={[styles.input, styles.inputMono]}
              placeholder={API_URL_LOCAL_EJEMPLO}
              autoCapitalize="none"
              autoCorrect={false}
              autoComplete="off"
              textContentType="none"
              // En Android el teclado "url" a veces no deja editar bien; usamos el normal.
              keyboardType={Platform.OS === 'ios' ? 'url' : 'default'}
              importantForAutofill="no"
              value={apiUrl}
              onChangeText={setApiUrlDraft}
              selectTextOnFocus
            />
            <View style={styles.presets}>
              <Pressable
                style={styles.presetBtn}
                onPress={() => setApiUrlDraft(API_URL_PRODUCCION)}
              >
                <Text style={styles.presetTexto}>Producción</Text>
              </Pressable>
              <Pressable
                style={styles.presetBtn}
                onPress={() => setApiUrlDraft(API_URL_LOCAL_EJEMPLO)}
              >
                <Text style={styles.presetTexto}>LAN este equipo</Text>
              </Pressable>
            </View>
            {esUrlLocal(apiUrl) ? (
              <Text style={styles.avisoLocal}>Modo local / HTTP — celular y PC en la misma WiFi.</Text>
            ) : null}
          </View>
        ) : null}

        <Pressable style={styles.button} onPress={onSubmit} disabled={loading}>
          {loading ? <ActivityIndicator color="#fff" /> : <Text style={styles.buttonText}>Entrar</Text>}
        </Pressable>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, backgroundColor: '#f8fafc' },
  container: { flexGrow: 1, justifyContent: 'center', padding: 24, paddingBottom: 48 },
  title: { fontSize: 28, fontWeight: '700', color: '#0f766e', marginBottom: 4 },
  subtitle: { fontSize: 16, color: '#64748b', marginBottom: 32 },
  input: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
    fontSize: 16,
  },
  inputMono: { fontSize: 13 },
  linkServidor: { marginBottom: 8, paddingVertical: 4 },
  linkServidorTexto: { color: '#0f766e', fontWeight: '600', fontSize: 14 },
  servidorBox: {
    backgroundColor: '#ecfdf5',
    borderRadius: 10,
    padding: 12,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#a7f3d0',
  },
  hint: { color: '#475569', fontSize: 12, marginBottom: 8, lineHeight: 18 },
  presets: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 4 },
  presetBtn: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: '#0f766e',
    borderRadius: 8,
    paddingVertical: 8,
    paddingHorizontal: 12,
  },
  presetTexto: { color: '#0f766e', fontWeight: '600', fontSize: 13 },
  avisoLocal: { color: '#b45309', fontSize: 12, marginTop: 8 },
  button: {
    backgroundColor: '#0f766e',
    borderRadius: 10,
    padding: 16,
    alignItems: 'center',
    marginTop: 8,
  },
  buttonText: { color: '#fff', fontSize: 16, fontWeight: '600' },
});
