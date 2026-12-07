# SDD — Sistema de Inventario Hospitalario

| Campo | Valor |
|--------|--------|
| **Documento** | Software Design Document (estado actual del sistema) |
| **Audiencia** | Equipo de desarrollo / arquitectura |
| **Versión** | 1.0 |
| **Fecha** | 2026-12-07 |
| **Código** | Django app `inventario` + proyecto `inventario_hospitalario` |
| **Stack vigente** | Django **4.2.16**, Python **3.11**, PostgreSQL, Gunicorn, Docker |

> Este SDD describe **lo que el sistema hace hoy**. No es un plan de evolución. Detalle operativo y de despliegue complementario: `docs/DOCUMENTACION_TECNICA.md`, manuales en `docs/`.

---

## 1. Propósito y alcance

### 1.1 Propósito

Plataforma web para administrar el **ciclo de abasto hospitalario**: catálogos (CLUES, almacenes, productos CNIS, proveedores), **entrada** desde proveedores (citas → llegada → ubicación), **existencia por lote/ubicación**, **pedidos** de unidades médicas, **propuestas de surtimiento** con reserva FEFO, **picking/surtido**, traslados, conteo físico, devoluciones, salidas, reportes y APIs de lectura para interoperabilidad.

### 1.2 Dentro de alcance (hoy)

- Inventario multi-almacén / multi-ubicación con trazabilidad por lote.
- Logística de proveedores (citas, llegadas, EPA/documentos).
- Pedidos institucionales → propuesta automática → reserva → surtido.
- Conteo físico (web + API móvil), traslados entre almacenes.
- Reportes (existencias, kardex, inventarios, caducos, usuarios, etc.).
- Control de acceso por roles/menús.
- API interop de **solo lectura** (API key + scopes).
- Monitor ligero de seguridad (Telegram) vía cron.

### 1.3 Fuera de alcance (hoy)

- GeoDjango / datos geoespaciales.
- ERP financiero completo (solo referencias a contrato, remisión, orden de suministro, pedido IB).
- Escritura masiva vía interop (lectura).

---

## 2. Contexto del sistema

```text
┌──────────────────┐     HTTPS      ┌─────────────────────┐
│ Navegador (UI)   │───────────────►│ Nginx (opcional)    │
└──────────────────┘                └──────────┬──────────┘
                                               │
┌──────────────────┐   /api/...     ┌──────────▼──────────┐
│ Clientes móvil / │───────────────►│ Gunicorn + Django   │
│ sistemas externos│  FastAPI/a2wsgi│  + FastAPI (interop)│
└──────────────────┘                └──────────┬──────────┘
                                               │
                                    ┌──────────▼──────────┐
                                    │ PostgreSQL          │
                                    │ inventario_bd       │
                                    └─────────────────────┘
```

- **UI**: plantillas Django + Bootstrap 5 / Crispy Forms.
- **Auth UI**: sesión Django; usuario custom `inventario.User` (`AUTH_USER_MODEL`).
- **Interop / móvil**: FastAPI montado vía `a2wsgi` (`mobile_api`), autenticación por API key (`ApiConsumidor`).
- **Estáticos**: WhiteNoise en producción.
- **Jobs**: scripts/cron (caducados, monitor seguridad); Airflow opcional en `airflow_setup/` (entorno aparte).

---

## 3. Arquitectura lógica

| Capa | Responsabilidad | Ubicación típica |
|------|-----------------|------------------|
| Presentación | Templates, forms, vistas CBVs/FBVs | `templates/`, `*_views.py`, `*_forms.py` |
| Aplicación / dominio | Generación de propuestas, reservas, llegadas, conteos | `propuesta_generator.py`, `lote_utils.py`, `fase5_utils.py`, `llegada_views.py`, services |
| Persistencia | ORM Django | `models.py`, `pedidos_models.py`, `llegada_models.py`, `transferencia_models.py`, `interop_models.py` |
| Integración | Excel/PDF, Telegram, interop HTTP | `openpyxl`, WeasyPrint/xhtml2pdf, `security_*`, `mobile_api/` |
| Seguridad | Middleware roles, CSRF, permisos | `middleware.py`, `access_control*.py`, `MenuItemRol` |

**Proyecto Django:** `inventario_hospitalario`  
**App principal:** `inventario` (monolito modular por archivos/URLconfs).

---

## 4. Modelo de dominio (núcleo)

### 4.1 Catálogos

| Entidad | Rol |
|---------|-----|
| `Institucion` | Unidad/CLUE solicitante o dueña de stock |
| `Almacen` | Almacén físico ligado a institución |
| `UbicacionAlmacen` | Rack/pasillo/staging dentro de un almacén |
| `Producto` | Insumo por clave CNIS |
| `Proveedor` | Proveedor de entrada |
| `OrdenSuministro` | Orden de suministro (enlace documental al lote) |

### 4.2 Inventario

| Entidad | Rol |
|---------|-----|
| `Lote` | Unidad de control: número de lote + producto + institución; `cantidad_disponible`, `cantidad_reservada`, estado (Disponible/Suspendido/Caducado…), caducidad, datos SAICA/contrato/remisión |
| `LoteUbicacion` | Cantidad del lote en una ubicación; puede tener `cantidad_reservada` |
| `MovimientoInventario` | Kardex: ENTRADA, SALIDA, AJUSTE_*, TRANSFERENCIA_*, etc. |

Ver secciones **4.2.1** (existencias) y **4.2.2** (movimientos/kardex).

### 4.2.1 Cómo se manejan las existencias (importante)

Hoy **no hay un solo número de “existencia”**: hay capas. Eso genera la sensación de “3 lugares”.

| Capa | Dónde | Qué representa | ¿Fuente de verdad? |
|------|--------|----------------|--------------------|
| **1. Física por ubicación** | `LoteUbicacion.cantidad` | Piezas en un rack/ubicación | **Sí — stock de piso** |
| **2. Física agregada del lote** | `Lote.cantidad_disponible` | Suma (o copia) de sus `LoteUbicacion` | **Derivada** (debe = Σ ubicaciones) |
| **3. Reserva / compromiso** | `LoteAsignado` (`surtido=False`) | Pedido/propuesta que ya “apartó” piezas | **Sí — reservas activas** |
| **3b. Campos denormalizados** | `Lote.cantidad_reservada`, `LoteUbicacion.cantidad_reservada` | Copia de reservas | **No** (pueden desfasarse; no usar para decidir) |

**Fórmulas canónicas** (también en `existencia_service.py`):

```text
fisico_lote     = Lote.cantidad_disponible          # idealmente = Σ LoteUbicacion.cantidad
reservado       = Σ LoteAsignado.cantidad_asignada WHERE surtido = False
disponible_neto = max(0, fisico_lote − reservado)   # lo que aún se puede proponer/surtir
```

A nivel ubicación (picking/propuesta):

```text
neto_ubicacion = max(0, LoteUbicacion.cantidad − Σ LoteAsignado activos de esa LU)
```

**Alcance real de `existencia_service.py`:** su docstring pide que toda API o reporte de disponibilidad pase por él, pero hoy solo lo usan `views_reporte_inventario_detallado.py` e `interop_services.py`. Otros módulos (`propuesta_generator.py`, `picking_views.py`, `views_reporte_disponibilidad.py`, entre otros) **repiten la misma fórmula** con su propio código. Hoy los resultados coinciden, pero un cambio en la regla tendría que hacerse en cada uno.

**Escrituras al campo denormalizado:** `propuesta_generator.py` ya no usa `cantidad_reservada` para decidir, pero **sigue actualizándolo** al reservar y liberar (`Lote` y `LoteUbicacion`). Por eso el campo existe y cambia, aunque no es confiable.

**Kardex** = historial en `MovimientoInventario` (entradas/salidas/ajustes). Es auditoría, no el saldo “vivo”.

```text
                    ┌─────────────────────────┐
  Pedido/propuesta  │ LoteAsignado (reserva)    │  ← no mueve piso; compromete
                    └───────────┬─────────────┘
                                │ al surtir
                                ▼
┌──────────────┐   sync    ┌────────────────────┐     escribe     ┌────────────────────┐
│ LoteUbicacion│◄─────────►│ Lote.cant_disp     │                 │ MovimientoInventario│
│ .cantidad    │  (suma)   │ (agregado)         │ ───────────────►│ (kardex)            │
└──────────────┘           └────────────────────┘                 └────────────────────┘
   stock piso                 vista de lote                            historial
```

### 4.2.2 ¿Hay un servicio único de movimientos? (estado real)

**No.** Hoy **no** existe un único servicio transaccional con bloqueo que sea el único autorizado a tocar cantidades y escribir kardex.

- Hay **51** llamadas a `MovimientoInventario.objects.create` en unos 23 archivos (llegadas, surtido en `fase5_utils`, conteos, traslados, transferencias, ajustes UI, picking, cargas, etc.). Las que más tienen son `llegada_views.py` (7), `picking_views.py` (5) y `views_inventario.py` (4).
  - **6 de ellas están en código muerto:** `AGREGAR_AL_VIEWS.py`, `vistas_faltantes.py` y `vistas_completas_faltantes.py` no se importan desde ningún módulo ni URL. Los caminos activos son **~45**. Esos tres archivos se pueden borrar.
- `select_for_update` + `transaction.atomic` solo aparecen en **3 archivos**: `fase5_utils.py` (surtir y revertir surtido), `views_inventario.py` (cierta salida) y `picking_views.py` (cambio de ubicación). Llegadas, traslados, transferencias, conteos y cargas masivas escriben **sin bloqueo**.
- **Las reservas tampoco se bloquean.** `PropuestaGenerator.generate` corre en `@transaction.atomic`, pero lee la disponibilidad **sin** `select_for_update`. Si se validan dos pedidos al mismo tiempo sobre el mismo lote, ambos pueden ver el mismo neto disponible y **reservar de más** (dos `LoteAsignado` que juntos exceden el físico). Es el mismo problema que el de los movimientos, pero del lado del compromiso de stock.
- Lectura de disponibilidad neta sí tiene un intento de centralización: `existencia_service.py` (ver alcance real en 4.2.1).

**Ideal de diseño (aún no es el estado actual):** un solo servicio de movimiento que, en una transacción con bloqueo de `LoteUbicacion` (y lote), actualice ubicación → sincronice lote → inserte `MovimientoInventario`, y que el resto del sistema solo lo invoque. La generación de reservas (`LoteAsignado`) debería bloquear de la misma forma las `LoteUbicacion` que lee.

### 4.3 Entrada de proveedores

| Entidad | Rol |
|---------|-----|
| `CitaProveedor` | Programación; debe autorizarse para recibir |
| `LlegadaProveedor` / ítems / documentos | Recepción real (remisión, cantidades, lotes, QC, facturación, supervisión, ubicación) |

**Comportamiento al aprobar sin inspección visual:** asignación a la ubicación con flag **`es_default_entrada`** del **almacén de la llegada** (`asignar_llegada_a_staging` / `get_ubicacion_default_entrada`). Si no hay default configurado → estado `UBICACION` (manual). Seed inicial: Central `staging`, Vallejo `Staging_vallejo` (migración 0113). Detalle: `docs/PLAN_UBICACION_DEFAULT_ENTRADA.md`.

### 4.4 Pedidos y surtimiento

| Entidad | Rol |
|---------|-----|
| `SolicitudPedido` | Pedido de institución; `observaciones_solicitud` = **número de pedido IB** |
| `ItemSolicitud` | Líneas CNIS + cantidades |
| `PropuestaPedido` | Propuesta generada al validar |
| `ItemPropuesta` | Línea propuesta |
| `LoteAsignado` | Reserva concreta lote+ubicación+cantidad; `surtido` True/False |

**Estados solicitud (resumen):** PENDIENTE → VALIDADA / RECHAZADA / CANCELADA → (preparación/entrega según flujo).  
**Estados propuesta:** GENERADA → REVISADA → EN_SURTIMIENTO → SURTIDA / PARCIAL / CANCELADA / NO_DISPONIBLE.

**Regla de asignación (FEFO):** en `propuesta_generator.py` — prioriza caducidad (margen mínimo configurable, hoy **20 días**), luego lote, luego ubicación. Excluye no disponibles / bajo margen de caducidad.

### 4.5 Otros módulos de dominio

- **Traslados:** `OrdenTraslado` / `ItemTraslado` (origen → destino, tránsito, recepción).
- **Conteo físico:** registros por `LoteUbicacion`, dashboard, carga masiva, API móvil.
- **Devoluciones a proveedor** y **salidas/distribución** (fase 4).
- **Transferencias** (`transferencia_*`).
- **Roles/menús:** `MenuItemRol` + middleware.
- **Interop:** `ApiConsumidor` (API key, scopes: existencias, lotes, productos, almacenes).
- **Auditoría:** `LogSistema`, logs de propuestas, cancelación de citas con usuario/motivo.

---

## 5. Flujos principales

### 5.1 Cadena de valor (entrada → surtido)

```mermaid
flowchart LR
  Cita[Cita autorizada] --> Llegada[Llegada / recepción]
  Llegada --> Inv[Lote + LoteUbicacion + ENTRADA]
  Inv --> Pedido[Solicitud VALIDADA]
  Pedido --> Prop[Propuesta + LoteAsignado]
  Prop --> Pick[Picking / surtido]
  Pick --> Sal[SALIDA + surtido=True]
```

Detalle: `docs/DIAGRAMA_FLUJO_ENTRADA_SUMINISTRO.md`.

### 5.2 Pedido (resumen técnico)

1. Crear `SolicitudPedido` + ítems (folio sistema `SOL-…`; pedido IB en observaciones).
2. Validar → dispara generación de `PropuestaPedido` y `LoteAsignado` (reservas).
3. Revisar/editar propuesta en almacén.
4. Picking / surtir → movimientos de salida (`fase5_utils`) y marca `surtido=True`.
5. Acuse de entrega (Excel/PDF).

### 5.3 Existencias y reportes

- Reportes bajo `/reportes/…`: existencias, existencias por claves, inventario detallado, kardex, comparativo, caducidad, ubicaciones vacías, usuarios, etc.
- Export Excel (openpyxl); PDF en varios flujos (WeasyPrint / xhtml2pdf / ReportLab).

---

## 6. Mapa de módulos y rutas

| Módulo | Prefijo | Notas |
|--------|---------|--------|
| Dashboard | `/` | Home autenticado |
| Catálogos | `/instituciones/`, `/productos/`, `/ubicaciones-almacen/` | CRUD |
| Lotes / movimientos | `/lotes/`, `/movimientos/` | Incluye editar ubicaciones |
| Logística | `/logistica/` | Citas, traslados, conteos, **pedidos**, propuestas, picking, acuses |
| Pedidos (alt.) | `/pedidos/` | Rutas alternativas / reportes |
| Llegadas | bajo logística / `llegada_urls` | Recepción proveedor |
| Devoluciones | `/devoluciones/` | |
| Reportes | `/reportes/` | |
| Admin roles | `/admin-roles/` | Menús por rol |
| Django Admin | `/admin/` | |
| Health | `/health/`, `/diagnostico/` | |
| Interop API | `/api/v1/interop/…` | GET existencias, lotes, productos, almacenes |
| Móvil conteos | routers en `mobile_api` | Auth + conteos |

URLconf raíz: `inventario_hospitalario/urls.py` → `inventario.urls` + auth + admin.

---

## 7. Seguridad y control de acceso

- Autenticación por sesión; cambio/reset de contraseña Django.
- `ControlAccesoRolesMiddleware` + `MenuItemRol`: restringe vistas según grupos/roles.
- Permisos Django y decoradores (`access_control.py`, `decorators_roles.py`).
- Producción: cookies secure, HSTS, CSP parcial, CSRF trusted origins.
- Interop: header API key → `ApiConsumidor` + scopes.
- Monitor de seguridad ligero: `inventario/security_*` + `scripts/cron_monitorear_seguridad.sh` → alertas Telegram.

---

## 8. Datos, consistencia y reglas críticas

1. **Clave de lote de negocio:** `numero_lote` + `producto` + `institucion` (`unique_together` en `Lote`).
2. **Ubicación:** `unique_together` (`almacen`, `codigo`) en `UbicacionAlmacen`.
3. **Reservas:** fuente de verdad operativa = `LoteAsignado` con `surtido=False`.
4. **Caducados:** estado lote = 6 y/o `fecha_caducidad < hoy`; jobs/scripts de actualización; propuestas respetan margen mínimo de días.
5. **Pedido IB:** campo UI “observaciones” de la solicitud = folio de negocio externo (IB).
6. **Staging de entrada:** hoy global a Central; pendiente parametrizar por almacén (flag).

---

## 9. Integraciones y entregables

| Integración | Uso |
|-------------|-----|
| Excel (openpyxl/pandas) | Cargas masivas, export reportes, acuses |
| PDF | EPA, acuses, reportes |
| Telegram | Alertas seguridad / notificaciones configurables |
| FastAPI interop | Consumidores externos lectura |
| Docker / Gunicorn | Runtime producción |
| Jenkins (`Jenkinsfile`) | CI/CD según ambiente |

---

## 10. Despliegue (resumen)

- Imagen: `python:3.11-slim` amd64; `entrypoint.sh` → `migrate` + `collectstatic` + Gunicorn (prod) / runserver (debug).
- Compose: servicio `web` (+ Redis declarado; no es núcleo del inventario web).
- BD PostgreSQL **externa** al compose típico (`POSTGRES_*` en `.env`).
- Ambientes: scripts `deploy-dev.sh` / `deploy-qa.sh` / `deploy-prod.sh`; guías de migrate multi-ambiente en raíz del repo.

---

## 11. Estructura de código relevante

```text
inventario_hospitalario/     # settings, urls, wsgi
inventario/
  models.py                  # núcleo inventario + citas + traslados + roles…
  pedidos_models.py          # pedidos / propuestas / LoteAsignado
  llegada_*.py               # llegada proveedores
  propuesta_generator.py     # FEFO + reservas
  fase5_utils.py             # movimientos al surtir
  views_reporte_*.py         # reportes
  interop_*.py               # consumidores API
  middleware.py / access_control*.py
mobile_api/                  # FastAPI: conteo + interop
docs/                        # manuales + este SDD
scripts/                     # operaciones / cron / one-shots
```

---

## 12. Criterios de calidad conocidos (para desarrollo)

- No borrar `LoteUbicacion` para “sacar” existencia: poner cantidad en **0** (alineado a UI editar ubicaciones) y registrar movimiento/ajuste cuando aplique.
- Probar siempre: login/roles, llegada→ubicación, validar pedido→reserva, surtir, reportes Excel, interop con API key.
- Migraciones: coordinar ambientes (hay documentación específica de sync/`--fake`).
- Django 4.2 LTS sin soporte extendido a largo plazo; upgrade a 5.2 es decisión aparte (no bloquea funcionalidad actual).

---

## 13. Referencias internas

| Documento | Contenido |
|-----------|-----------|
| `docs/DOCUMENTACION_TECNICA.md` | Stack, env, deploy, seguridad |
| `docs/DIAGRAMA_FLUJO_ENTRADA_SUMINISTRO.md` | Flujo punta a punta |
| `docs/MANUAL_*.md` | Manuales funcionales por módulo |
| `docs/GUIA_PERMISOS_Y_ROLES.md` / `MAPEO_VISTAS_ROLES.md` | Roles |
| `docs/PLAN_UBICACION_DEFAULT_ENTRADA.md` | Cambio acordado (pendiente) staging por almacén |
| `ARQUITECTURA_PEDIDOS.md` | Detalle histórico del módulo pedidos |

---

## 14. Glosario breve

| Término | Significado en este sistema |
|---------|------------------------------|
| CNIS | Clave de producto |
| CLUE / IB CLUE | Identificador de unidad |
| Pedido IB | Folio de negocio en `observaciones_solicitud` |
| FEFO | Primero caduca, primero sale |
| Staging | Ubicación temporal de recepción |
| LoteAsignado | Reserva de stock para una propuesta |
| EPA | Documento/impresión asociada a llegada |

---

*Fin del SDD v1.0 — estado del sistema al 2026-12-07.*
