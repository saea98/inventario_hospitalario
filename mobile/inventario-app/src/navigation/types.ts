export type RootStackParamList = {
  Login: undefined;
  Location: undefined;
  Lotes: { ubicacionId: number; ubicacionCodigo: string };
  Conteo: {
    loteUbicacionId: number;
    clave: string;
    numeroLote: string;
    cantidadSistema: number;
    fechaCaducidad: string | null;
  };
  AltaLote: { ubicacionId: number; ubicacionCodigo: string };
  Conteo2027Campanas: undefined;
  Conteo2027Ubicacion: { campanaId: number; campanaNombre: string; almacenId: number; almacenNombre: string };
  Conteo2027Vuelta: {
    campanaId: number;
    almacenId: number;
    ubicacionId: number;
    ubicacionCodigo: string;
    vuelta: number;
  };
  Conteo2027Captura: {
    campanaId: number;
    almacenId: number;
    ubicacionId: number;
    ubicacionCodigo: string;
    vuelta: number;
  };
};
