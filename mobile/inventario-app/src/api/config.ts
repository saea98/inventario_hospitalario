import Constants from 'expo-constants';
import * as SecureStore from 'expo-secure-store';

export const API_URL_KEY = 'inventario_api_url';

export const API_URL_PRODUCCION = 'https://inventarios.almacen.proyectosceib.com.mx/api/v1';

/** URL LAN de pruebas en vivo (IP WiFi de este equipo de desarrollo). */
export const API_URL_LOCAL_EJEMPLO = 'http://192.168.100.61:8700/api/v1';

function fromBuildConfig(): string {
  const fromEnv = process.env.EXPO_PUBLIC_API_URL?.replace(/\/$/, '');
  if (fromEnv) return fromEnv;

  const fromExtra = (Constants.expoConfig?.extra as { apiUrl?: string } | undefined)?.apiUrl?.replace(
    /\/$/,
    '',
  );
  if (fromExtra) return fromExtra;

  return API_URL_PRODUCCION;
}

/** URL embebida en el build (EAS / .env). */
export const DEFAULT_API_URL = fromBuildConfig();

let currentApiUrl = DEFAULT_API_URL;

/**
 * Normaliza lo que teclee el usuario:
 * - quita espacios y barra final
 * - si solo puso host:puerto, agrega /api/v1
 */
export function normalizarApiUrl(valor: string): string {
  let url = (valor || '').trim().replace(/\/+$/, '');
  if (!url) return DEFAULT_API_URL;
  if (!/^https?:\/\//i.test(url)) {
    url = `http://${url}`;
  }
  if (!/\/api\/v1$/i.test(url)) {
    url = `${url.replace(/\/+$/, '')}/api/v1`;
  }
  return url;
}

export function getApiUrl(): string {
  return currentApiUrl;
}

export async function loadApiUrl(): Promise<string> {
  try {
    const stored = await SecureStore.getItemAsync(API_URL_KEY);
    if (stored) {
      currentApiUrl = normalizarApiUrl(stored);
      return currentApiUrl;
    }
  } catch {
    // SecureStore no disponible en algunos entornos; se usa el default del build.
  }
  currentApiUrl = DEFAULT_API_URL;
  return currentApiUrl;
}

export async function setApiUrl(valor: string): Promise<string> {
  const url = normalizarApiUrl(valor);
  currentApiUrl = url;
  await SecureStore.setItemAsync(API_URL_KEY, url);
  return url;
}

export async function resetApiUrl(): Promise<string> {
  currentApiUrl = DEFAULT_API_URL;
  await SecureStore.deleteItemAsync(API_URL_KEY);
  return currentApiUrl;
}

export function esUrlLocal(url: string): boolean {
  return /^http:\/\//i.test(url) || /localhost|127\.0\.0\.1|192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\./i.test(url);
}
