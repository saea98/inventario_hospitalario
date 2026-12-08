import { NavigationContainer } from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { StatusBar } from 'expo-status-bar';
import React from 'react';
import { ActivityIndicator, View } from 'react-native';

import { CampanasScreen } from './src/conteo2027/CampanasScreen';
import { CapturaScreen } from './src/conteo2027/CapturaScreen';
import { ColaCapturasProvider } from './src/conteo2027/ColaCapturas';
import { UbicacionScreen } from './src/conteo2027/UbicacionScreen';
import { VueltaScreen } from './src/conteo2027/VueltaScreen';
import { AuthProvider, useAuth } from './src/context/AuthContext';
import { RootStackParamList } from './src/navigation/types';
import { AltaLoteScreen } from './src/screens/AltaLoteScreen';
import { ConteoScreen } from './src/screens/ConteoScreen';
import { LocationScreen } from './src/screens/LocationScreen';
import { LoginScreen } from './src/screens/LoginScreen';
import { LotesScreen } from './src/screens/LotesScreen';

const Stack = createNativeStackNavigator<RootStackParamList>();

function Navigator() {
  const { token, loading } = useAuth();

  if (loading) {
    return (
      <View style={{ flex: 1, justifyContent: 'center', alignItems: 'center' }}>
        <ActivityIndicator size="large" color="#0f766e" />
      </View>
    );
  }

  return (
    <Stack.Navigator
      screenOptions={{
        headerStyle: { backgroundColor: '#0f766e' },
        headerTintColor: '#fff',
        headerTitleStyle: { fontWeight: '600' },
      }}
    >
      {!token ? (
        <Stack.Screen name="Login" component={LoginScreen} options={{ headerShown: false }} />
      ) : (
        <>
          <Stack.Screen name="Location" component={LocationScreen} options={{ title: 'Ubicación' }} />
          <Stack.Screen name="Lotes" component={LotesScreen} options={{ title: 'Lotes' }} />
          <Stack.Screen name="Conteo" component={ConteoScreen} options={{ title: 'Conteo' }} />
          <Stack.Screen name="AltaLote" component={AltaLoteScreen} options={{ title: 'Alta de lote' }} />
          <Stack.Screen name="Conteo2027Campanas" component={CampanasScreen} options={{ title: 'Conteo físico 2027' }} />
          <Stack.Screen name="Conteo2027Ubicacion" component={UbicacionScreen} options={{ title: 'Ubicación' }} />
          <Stack.Screen name="Conteo2027Vuelta" component={VueltaScreen} options={{ title: 'Vuelta' }} />
          <Stack.Screen name="Conteo2027Captura" component={CapturaScreen} options={{ title: 'Captura' }} />
        </>
      )}
    </Stack.Navigator>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <ColaCapturasProvider>
        <NavigationContainer>
          <Navigator />
          <StatusBar style="light" />
        </NavigationContainer>
      </ColaCapturasProvider>
    </AuthProvider>
  );
}
