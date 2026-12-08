// Cola de capturas pendientes de enviar. Si se cae la red, la captura se
// guarda aquí y se reintenta cada 10 s; el servidor no duplica gracias al
// id_cliente. La cola vive en memoria: si se cierra la app con pendientes, se
// pierden (por eso la pantalla avisa y no deja terminar la vuelta).
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import { conteoApi, NuevaCaptura } from '../api/conteo2027';
import { useAuth } from '../context/AuthContext';

export type Pendiente = {
  campanaId: number;
  almacenId: number;
  ubicacionId: number;
  body: NuevaCaptura;
  etiqueta: string;
  error?: string; // rechazo del servidor: no se reintenta
};

type Cola = {
  pendientes: Pendiente[];
  enviados: number; // aumenta con cada envío exitoso (para refrescar pantallas)
  agregar: (p: Pendiente) => void;
  descartar: (idCliente: string) => void;
  reintentar: () => void;
};

const ColaContext = createContext<Cola | undefined>(undefined);
const REINTENTO_MS = 10000;

export function ColaCapturasProvider({ children }: { children: React.ReactNode }) {
  const { token } = useAuth();
  const [pendientes, setPendientes] = useState<Pendiente[]>([]);
  const [enviados, setEnviados] = useState(0);
  const enviando = useRef(false);
  const ref = useRef<Pendiente[]>([]);
  ref.current = pendientes;

  const enviar = useCallback(async () => {
    if (!token || enviando.current) return;
    enviando.current = true;
    try {
      for (const p of ref.current.filter((x) => !x.error)) {
        try {
          await conteoApi.capturar(token, p.campanaId, p.almacenId, p.ubicacionId, p.body);
          setPendientes((prev) => prev.filter((x) => x.body.id_cliente !== p.body.id_cliente));
          setEnviados((n) => n + 1);
        } catch (e) {
          if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429) {
            const msg = e.message;
            setPendientes((prev) =>
              prev.map((x) => (x.body.id_cliente === p.body.id_cliente ? { ...x, error: msg } : x)),
            );
          } else {
            break; // sin red o error del servidor: se reintenta después
          }
        }
      }
    } finally {
      enviando.current = false;
    }
  }, [token]);

  useEffect(() => {
    if (!pendientes.some((p) => !p.error)) return;
    const t = setTimeout(enviar, REINTENTO_MS);
    return () => clearTimeout(t);
  }, [pendientes, enviar]);

  const agregar = useCallback(
    (p: Pendiente) => {
      ref.current = [...ref.current, p];
      setPendientes(ref.current);
      enviar();
    },
    [enviar],
  );

  const descartar = useCallback((idCliente: string) => {
    setPendientes((prev) => prev.filter((x) => x.body.id_cliente !== idCliente));
  }, []);

  const value = useMemo(
    () => ({ pendientes, enviados, agregar, descartar, reintentar: enviar }),
    [pendientes, enviados, agregar, descartar, enviar],
  );
  return <ColaContext.Provider value={value}>{children}</ColaContext.Provider>;
}

export function useColaCapturas() {
  const ctx = useContext(ColaContext);
  if (!ctx) throw new Error('useColaCapturas debe usarse dentro de ColaCapturasProvider');
  return ctx;
}
