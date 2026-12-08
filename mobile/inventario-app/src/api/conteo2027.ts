// API del conteo físico por campaña (conteo inicial 2027). Conteo ciego: el
// servidor nunca devuelve existencias del sistema ni conteos de otras vueltas.
import { query, request } from './client';

export type AlmacenCampana = { id: number; nombre: string; codigo: string };
export type Campana = { id: number; nombre: string; vueltas: number; almacenes: AlmacenCampana[] };

export type UbicacionConteo = {
  id: number;
  codigo: string;
  descripcion: string;
  vueltas_cerradas: number;
  vueltas_total: number;
  en_curso_vuelta: number | null;
  en_curso_usuario: string | null;
  ya_contada_por_mi: boolean;
  coincidencia_exacta: boolean;
};

export type CapturaLinea = { id: number; cantidad: number; detalle: string; hora: string };
export type LineaVuelta = {
  linea_id: number;
  clave_cnis: string;
  descripcion: string;
  numero_lote: string;
  fecha_caducidad: string | null;
  total: number;
  capturas: CapturaLinea[];
};

export type Producto = { id: number; clave_cnis: string; descripcion: string };
export type LoteConocido = { numero_lote: string; fecha_caducidad: string | null; en_este_almacen: boolean };

/** ¿El lote tecleado existe para la clave? Si no, lotes parecidos (sin cantidades). */
export type VerificacionLote = { existe: boolean; lote: LoteConocido | null; parecidos: LoteConocido[] };

/** Igual que el servidor: sin espacios, en mayúsculas y sin ceros a la izquierda ('000438' = '438'). */
export function normalizarLote(numero: string): string {
  const texto = (numero || '').replace(/\s+/g, '').toUpperCase();
  if (!texto) return 'S/L';
  return texto.replace(/^0+/, '') || '0';
}

export type CodigoInterpretado = {
  tipo: 'producto' | 'lote' | 'fechas' | 'desconocido';
  codigo: string;
  productos: Producto[];
  lotes: (LoteConocido & { producto: Producto })[];
  fecha_fabricacion: string | null;
  fecha_caducidad: string | null;
  mensaje: string;
};

export type NuevaCaptura = {
  id_cliente: string;
  vuelta: number;
  cantidad: number;
  producto_id: number;
  numero_lote: string;
  fecha_caducidad?: string | null;
  fecha_fabricacion?: string | null;
  detalle?: string;
  codigo_leido?: string;
  asociar_codigo?: boolean;
};

const base = (c: number, a: number) => `/conteo2027/campanas/${c}/almacenes/${a}`;

export const conteoApi = {
  campanas: (token: string) => request<Campana[]>('/conteo2027/campanas', { token }),

  ubicaciones: (token: string, c: number, a: number, q: string) =>
    request<UbicacionConteo[]>(`${base(c, a)}/ubicaciones?${query({ q })}`, { token }),

  tomar: (token: string, c: number, a: number, ubicacionId: number) =>
    request<{ ubicacion_id: number; codigo: string; vuelta: number }>(
      `${base(c, a)}/ubicaciones/${ubicacionId}/tomar`,
      { method: 'POST', token },
    ),

  lineas: (token: string, c: number, a: number, ubicacionId: number, vuelta: number) =>
    request<LineaVuelta[]>(`${base(c, a)}/ubicaciones/${ubicacionId}/vueltas/${vuelta}/lineas`, { token }),

  capturar: (token: string, c: number, a: number, ubicacionId: number, body: NuevaCaptura) =>
    request<{ captura_id: number; total_linea_vuelta: number; repetida: boolean; lote_conocido: boolean }>(
      `${base(c, a)}/ubicaciones/${ubicacionId}/capturas`,
      { method: 'POST', token, body },
    ),

  anular: (token: string, c: number, a: number, capturaId: number) =>
    request<{ total_linea_vuelta: number }>(`${base(c, a)}/capturas/${capturaId}`, { method: 'DELETE', token }),

  terminar: (token: string, c: number, a: number, ubicacionId: number, vuelta: number) =>
    request(`${base(c, a)}/ubicaciones/${ubicacionId}/vueltas/${vuelta}/terminar`, { method: 'POST', token }),

  productos: (token: string, q: string) =>
    request<Producto[]>(`/conteo2027/productos?${query({ q })}`, { token }),

  lotes: (token: string, productoId: number, almacenId: number) =>
    request<LoteConocido[]>(
      `/conteo2027/productos/${productoId}/lotes?${query({ almacen_id: almacenId })}`,
      { token },
    ),

  verificarLote: (token: string, productoId: number, numeroLote: string, almacenId: number) =>
    request<VerificacionLote>(
      `/conteo2027/productos/${productoId}/lotes/verificar?${query({ numero_lote: numeroLote, almacen_id: almacenId })}`,
      { token },
    ),

  interpretar: (token: string, codigo: string, almacenId: number) =>
    request<CodigoInterpretado>(
      `/conteo2027/codigos/interpretar?${query({ codigo, almacen_id: almacenId })}`,
      { token },
    ),
};

export function nuevoIdCliente(): string {
  const r = () => Math.floor(Math.random() * 0x100000000).toString(16).padStart(8, '0');
  return `${Date.now().toString(16)}${r()}${r()}`;
}

// Fechas: se capturan como DD/MM/AAAA (así vienen en las etiquetas) y se envían como AAAA-MM-DD.
const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

export function fechaDesdeTexto(texto: string): string | null {
  const m = texto.trim().match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (!m) return null;
  const [d, mes, a] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const f = new Date(Date.UTC(a, mes - 1, d));
  if (f.getUTCFullYear() !== a || f.getUTCMonth() !== mes - 1 || f.getUTCDate() !== d) return null;
  return `${a}-${String(mes).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
}

export function textoDesdeFecha(iso: string | null): string {
  if (!iso) return '';
  const [a, m, d] = iso.split('-');
  return `${d}/${m}/${a}`;
}

// "4 sep 2027": evita confundir día y mes al capturar.
export function fechaLegible(iso: string | null): string {
  if (!iso) return '';
  const [a, m, d] = iso.split('-').map(Number);
  return `${d} ${MESES[m - 1]} ${a}`;
}
