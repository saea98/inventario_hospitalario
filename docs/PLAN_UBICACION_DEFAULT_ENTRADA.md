# Plan: ubicación default de entrada por almacén (flag)

**Estado:** **implementado** (2026-12-07) — migración `0113_ubicacionalmacen_es_default_entrada`  
**Enfoque:** flag en catálogo de ubicaciones (no FK en almacén)  
**Fecha acuerdo:** 2026-12-07

## Objetivo

Al registrar/aprobar llegada de proveedor **sin inspección visual**, asignar stock a la **ubicación temporal default del almacén seleccionado** en la llegada (ej. Central → `staging`, Vallejo → `Staging_vallejo`), configurada desde el catálogo.

## Situación actual (antes del cambio)

- Hardcode en `inventario/llegada_views.py`:
  - `STAGING_ALMACEN_CODIGO = 'XXXX010101'`
  - `STAGING_UBICACION_CODIGO = 'staging'`
- Funciones: `get_staging_almacen_ubicacion()`, `asignar_llegada_a_staging()`
- Disparador: `AprobarEntradaView` cuando no hay inspección visual
- Ya existen en BD: Central `staging`, Vallejo `Staging_vallejo`
- **No** hay campo reusable limpio en `UbicacionAlmacen` para marcar el default

## Diseño acordado

### Campo nuevo

En `UbicacionAlmacen`:

- `es_default_entrada` = `BooleanField(default=False)`
- Significado: ubicación temporal de recepción/entrada para ese almacén
- Regla: **máximo una** ubicación activa con el flag por `almacen` (validación en `clean`/`save` + admin; idealmente constraint/índice único parcial)

### Resolución al aprobar

1. Usar `llegada.almacen` (el elegido en la llegada)
2. Buscar `UbicacionAlmacen` con `almacen=llegada.almacen`, `activo=True`, `es_default_entrada=True`
3. Asignar lotes/`LoteUbicacion`/movimientos con esa ubicación (misma lógica de negocio actual, sin hardcode)
4. Si no hay default configurado → no asignar a ciegas; mensaje + estado `UBICACION` (manual), como hoy si falta staging

### Catálogo / admin

- Checkbox “Ubicación default de entrada” en ubicaciones
- Listado filtrable por el flag
- Al marcar una, desmarcar la anterior del mismo almacén (o rechazar si ya hay otra)

### Datos iniciales (en la ventana)

Marcar:

| Almacén | Código almacén | Ubicación default |
|---------|----------------|-------------------|
| Almacén CENTRAL | `XXXX010101` | `staging` |
| Vallejo | `vallejo` | `Staging_vallejo` |

## Archivos a tocar (implementación)

1. `inventario/models.py` — campo + validación
2. Migración Django (schema + opcional data migration de seed Central/Vallejo)
3. `inventario/admin.py` — exponer flag
4. `inventario/llegada_views.py` — reemplazar hardcode; renombrar helpers si aplica
5. Mensajes UI de éxito/error (nombrar almacén + ubicación real)

## Fuera de alcance v1

- Crear ubicaciones automáticamente
- Cambiar flujo con inspección visual
- Reubicar histórico ya asignado
- FK en `Almacen` (alternativa descartada a favor del flag)

## Criterios de aceptación

- [x] Código: resolución por `llegada.almacen` + `es_default_entrada`
- [x] Migración 0113 + seed Central `staging` / Vallejo `Staging_vallejo`
- [x] Admin + formulario catálogo + listado
- [x] Almacén sin default → mensaje + estado `UBICACION`
- [x] Una sola default por almacén (`UniqueConstraint` + `save()`)
- [ ] Validar en prod tras `pull` + rebuild: llegada Vallejo → `Staging_vallejo`, Central → `staging`

## Checklist deploy

1. `git pull` en servidor
2. Rebuild/restart contenedor (`entrypoint.sh` ya ejecuta `migrate --noinput`)
3. Confirmar flags en catálogo (Central/Vallejo)
4. Prueba controlada de aprobación sin inspección

## Notas

- Preferir no desplegar antes de las 17:00 para no alterar asignaciones del turno.
- Si la ventana se mueve, actualizar este doc y reprogramar el recordatorio.
