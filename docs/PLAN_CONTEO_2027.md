# Plan: conteo físico 2027 desde la app móvil

**Estado:** propuesta, pendiente de decisiones (ver "Decisiones abiertas")
**Rama:** `modulo_conteo2027`
**Fecha:** 2026-12-07

## Objetivo

Contar las existencias de cada almacén, ubicación por ubicación, con la llave
**CNIS + lote + ubicación**, desde la app móvil. Cada clave se cuenta 3 veces;
el **tercer conteo** es la existencia inicial de 2027. Ese resultado **no toca
el inventario** hasta que un supervisor o administrador ordena aplicarlo.

## Qué existe hoy

| Pieza | Situación | Uso para el conteo 2027 |
|---|---|---|
| App móvil `mobile/inventario-app` (Expo 52, React Native) | Login, almacén, ubicación, lotes de la ubicación, conteo, alta de lote | Base de las pantallas nuevas |
| API `mobile_api` (FastAPI montada en Django) | Router `/conteos`, permisos por almacén del usuario | Se agrega un router nuevo |
| `conteo_mobile_services.py` | **Ajusta el inventario en el momento** y copia un solo valor a los 3 conteos | No sirve: el conteo 2027 no debe tocar existencias |
| `RegistroConteoFisico` | Uno por `LoteUbicacion` (OneToOne), sin periodo; 6,256 registros de ene–jul 2026 | No sirve: no permite un segundo levantamiento ni guarda quién contó cada vuelta |
| Catálogo `UbicacionAlmacen` | Almacén + código; 4,512 activas en Central, 1,987 en Vallejo | Fuente de ubicaciones a contar |
| Códigos de barras | **No hay** campo de código de barras en `Producto` ni en `Lote`; la app no usa cámara | Hay que agregarlo |

Datos del respaldo 07/12/2026: de 405 almacenes solo 5 tienen existencias.

| Almacén | Ubicaciones con piezas | Claves lote-ubicación | Piezas |
|---|---|---|---|
| Central | 1,746 | 5,687 | 8.9 M |
| Vallejo | 6 | 704 | 5.5 M |
| Dental-Laboratorio | 75 | 259 | 688 K |
| Alto-Costo | 99 | 1,839 | 134 K |
| Jaula4 | 5 | 52 | 51 K |

**Ojo con Vallejo:** 699 claves (5.47 M piezas) están en una sola ubicación,
`V01.00.00`, aunque el catálogo tiene 1,987 ubicaciones. Si se cuenta por
ubicación física real, el conteo sirve también para reubicar ese inventario
(ver "Aplicación").

## Diseño propuesto

### 1. Campaña de conteo (modelo nuevo)

`CampanaConteo`: nombre ("Inicial 2027"), almacenes incluidos, fecha de corte,
estado `PREPARACION → EN_CONTEO → CERRADA → APLICADA` (o `CANCELADA`), quién la
abrió, cerró y aplicó.

Al pasar a `EN_CONTEO` se guarda una **foto del sistema**: por cada
`LoteUbicacion` con piezas del almacén, la cantidad en ese momento. La foto no
se muestra a quien cuenta (conteo ciego); sirve para el reporte de diferencias.

### 2. Líneas de conteo (modelo nuevo)

`LineaConteo`: campaña, ubicación (del catálogo), producto (CNIS), número de
lote, caducidad, y referencia opcional al `Lote`/`LoteUbicacion` existente
(vacía si el producto se encontró y el sistema no lo tenía ahí).

Por cada vuelta (1, 2, 3): cantidad, usuario, fecha y hora, dispositivo.
Unicidad: campaña + ubicación + producto + lote.

Reglas sugeridas para las vueltas:
- Conteo ciego: el contador no ve la existencia del sistema ni los conteos previos.
- Cada vuelta la hace un usuario distinto (decidido; el servidor lo valida).
- La vuelta 3 es la definitiva. Si las vueltas 1 y 2 coinciden, la 3 puede ser
  solo confirmación (decisión abierta 3).
- Una ubicación se marca "cerrada para la vuelta N" cuando el contador termina;
  así se ve el avance y no se mezclan vueltas.

### 3. App móvil (pantallas nuevas, menú aparte del conteo actual)

1. Elegir campaña y almacén (solo los del usuario, con la regla de permisos actual).
2. Elegir ubicación: **teclear el código** (siempre disponible) o, desde la fase 3, leer su etiqueta.
3. Lista de lo capturado en esa ubicación para la vuelta actual (sin cantidades del sistema).
4. Agregar línea: escanear el código del producto o capturar CNIS + lote +
   caducidad; teclear la cantidad.
5. "Terminar ubicación" para la vuelta.

**Lectura de códigos** (revisado con 4 etiquetas reales, 2026-12-07)

Las cajas **no traen GS1 DataMatrix** con lote y caducidad. Cada proveedor
usa algo distinto:

| Etiqueta | Códigos de barras | Qué se puede leer |
|---|---|---|
| Liomont (formato IMSS-Bienestar) | Code128 `000438` y `20250904202709040133` | Lote; fabricación 2025-09-04, caducidad 2027-09-04, cantidad 0133. La clave CNIS solo viene impresa |
| Alpharma (metamizol) | ITF-14 `3750222629525…` | Solo el GTIN de la caja; lote y caducidad impresos |
| DL (jeringas) | ITF-14 `17501128115152` | Solo el GTIN de la caja; no se ve lote |
| Plantago | EAN-13 `7501075725605`, código interno `040B400050` y un tercero sin texto | GTIN y código interno; lote impreso |

Por eso la app lee **cualquier código** y el servidor lo interpreta en este orden:
1. **Código ya conocido** (tabla `codigo → CNIS` que se llena sola): da la clave.
2. **Número de lote** de un lote existente (comparando sin ceros a la izquierda:
   el sistema guarda `438` para el lote `000438`). Si el número está en varias
   claves (hoy 211 casos), pide elegir.
3. **Patrón de fechas IMSS-Bienestar** (`AAAAMMDD AAAAMMDD NNNN`): llena
   fabricación y caducidad.
4. **Desconocido:** se captura la clave a mano y el código queda asociado para
   las siguientes cajas.

Lo demás:
- Elegido el CNIS, la app ofrece los lotes que el sistema conoce de esa clave
  (sin cantidades, para no romper el conteo ciego); si no está, se teclea.
- Cantidad: "cajas × piezas por caja + sueltas", porque las etiquetas traen
  piezas por caja impresas, no en el código.
- **Ubicaciones:** se capturan a mano con el código del catálogo; leer una
  etiqueta (QR o código de barras) es opcional y llega en la fase 3.
- Se descarta OCR del texto impreso en v1: necesita un módulo nativo extra y
  no es confiable con plástico y reflejos.
- Hallazgo: el lote `438` de `010.000.0813.00` tiene caducidad 2027-04-09 en el
  sistema y la etiqueta dice 04/09/2027 (código: 2027-09-04). Parece día y mes
  invertidos al capturar. Leer el código evitaría ese error; vale revisar si
  hay más casos así.

**Conectividad:** v1 en línea con una cola local que reintenta los envíos si
se cae la red. Un modo totalmente sin conexión es mucho más trabajo; solo si
los almacenes no tienen buena señal (decisión abierta 4).

### 4. Pantallas web para supervisión

- Avance por almacén y ubicación: ubicaciones contadas por vuelta y pendientes.
- Diferencias: vuelta 1 vs 2 vs 3 y contra la foto del sistema; exportar a Excel.
- Reasignar una ubicación a recontar.
- Imprimir etiquetas QR de ubicaciones.
- Cerrar campaña, ver la **simulación** de la aplicación y **aplicar**.

### 5. Aplicación del tercer conteo (solo supervisor o administrador)

Un permiso nuevo, por ejemplo `aplicar_conteo_campana`. Primero una
**simulación** (como el `--dry-run` del script de ajuste por Excel) y luego la
aplicación real, todo en una transacción:

- Clave contada y existente: `LoteUbicacion.cantidad` = vuelta 3, con
  movimiento `AJUSTE_POSITIVO`/`AJUSTE_NEGATIVO` y motivo "Conteo Inicial 2027".
- Clave contada que no existía: se crea el `Lote` (si no existe CNIS + lote) y
  el `LoteUbicacion`.
- Clave del sistema que nadie contó: depende del alcance (decisión abierta 2).
- Reservas activas sobre claves que bajan: se mueven a otra ubicación del mismo
  lote con `servicio_ubicaciones` (lo del PR #2); lo que no quepa se reporta.
- Respaldo de lo que había antes y script de reversa, como en
  `ajuste_lotes_cero_desde_excel.py`.
- `sincronizar_cantidad_disponible()` de cada lote afectado.

Se prueba primero en el ambiente comparativo con el respaldo real.

## Decisiones tomadas (2026-12-07)

- **Se congela el almacén** desde el conteo hasta la aplicación (prevista
  alrededor del 7 de enero de 2027). Implementado: ver "Congelamiento de
  inventario".
- **Equipo:** celulares con cámara (sin lectores dedicados).
- **Vallejo** se cuenta por ubicación física real; la aplicación del conteo
  reubica lo que hoy está en `V01.00.00`.
- **Cada vuelta la hace una persona distinta.**
- **Lo no encontrado queda en 0** al aplicar. Se aplica a las ubicaciones que
  completaron las 3 vueltas; las ubicaciones sin contar no se tocan y salen en
  un reporte.

## Decisiones abiertas

1. **¿Siempre 3 vueltas?** ¿La tercera se hace aunque la 1 y la 2 coincidan?
   Mientras no se decida: siempre 3.

## Fases

| Fase | Contenido | Se puede probar con |
|---|---|---|
| 0 | Congelamiento de inventario por almacén: **hecho** (migración `0114`). Ubicación default de entrada: **hecho** (`cc5322a`). Pendiente: reubicar los 45 lotes de Vallejo que están en `staging` de Central | Reporte de los 45 lotes y verificación física |
| 1 | **Hecho** (migración `0115`): campaña, foto del sistema, vueltas por ubicación, líneas, capturas, códigos aprendidos, API `/conteo2027`, admin mínimo | 23 pruebas automáticas + ensayo con Jaula4 del respaldo |
| 2 | **Hecho**: pantallas de campaña, ubicación (tecleada), vuelta y captura (código tecleado, clave, lote, caducidad DD/MM/AAAA, cajas × piezas + sueltas) y cola de reintentos en memoria | Compila (TypeScript y empaquetado Android); falta probar en un celular |
| 3 | **Hecho** (app 1.1.0, `expo-camera`): lectura con cámara de códigos de caja y de etiquetas de ubicación; la captura a mano sigue disponible. Pendiente: imprimir etiquetas de ubicación | Etiquetas reales en TestFlight / Android |
| 4 | **Hecho** (migración `0116`): menú *Supervisión de conteo físico*: avance por almacén y ubicación, diferencias (vueltas y sistema) con Excel, detalle de ubicación, reabrir o liberar la última vuelta, bitácora | 18 pruebas + Central del respaldo (5,687 claves) |
| 5 | **Hecho** (migración `0117`): cerrar el conteo por almacén, simulación con Excel, aplicación de la última vuelta (movimientos `CONTEO:<id>`, lotes nuevos, reacomodo de reservas) y reversa exacta mientras siga congelado | Pruebas automáticas + Central completo del respaldo (aplicar y revertir) |
| 6 | Ensayo en un almacén chico (Jaula4: 5 ubicaciones, 52 claves) antes del conteo real | Producción controlada |

## Relación con la ubicación default de entrada

**Aplicado** en `main` (commit `cc5322a`, migración `0113`): bandera
`es_default_entrada` en `UbicacionAlmacen`, una por almacén (índice único
parcial). Central → `staging`, Vallejo → `Staging_vallejo`. Llegadas y
transferencias usan la default del almacén; sin default, asignación manual.
Probado con el respaldo 07/12: la migración aplica sin errores y la asignación
va a `staging`, `Staging_vallejo` o pide ubicación manual (Jaula4).

Consecuencias para el conteo:
- Las ubicaciones default deben **contarse y vaciarse** antes del corte; la
  campaña debe incluirlas.
- **Pendiente histórico:** antes del cambio, las llegadas de Vallejo se
  asignaban a `staging` de Central. En el respaldo hay **45 lotes de 36
  llegadas de Vallejo con 886,468 piezas** en `staging` de Central (y
  `Lote.almacen` = Central). Si físicamente están en Vallejo, el conteo de
  Central no los va a encontrar (quedarían en 0) y el de Vallejo los
  registraría como nuevos. Conviene reubicarlos antes de la campaña o que la
  aplicación los trate como traslado entre almacenes.

## Congelamiento de inventario

Implementado en la migración `0114` (pantalla **Gestión de Inventario →
Congelamiento de inventario**, para Administrador y Supervisión).

- Se congela por almacén, con motivo y fin previsto (informativo). Se libera
  con motivo. Queda historial de quién congeló y liberó, y cuándo.
- **Candado en la base de datos:** un trigger en `inventario_loteubicacion`
  rechaza cualquier cambio de existencia física en ubicaciones de un almacén
  congelado: entradas de proveedor o transferencia, surtidos, ajustes, conteos
  que ajustan (app móvil actual), edición de ubicaciones, cargas masivas y
  scripts. No depende de revisar cada pantalla.
- **Sí se permite:** registrar llegadas, generar pedidos y reservas (no mueven
  piezas) y cualquier movimiento en almacenes no congelados.
- **Avisos:** barra amarilla en todas las páginas con los almacenes congelados.
  Si alguien intenta mover existencias, no se guarda nada de esa operación y ve
  un mensaje claro (la petición entera corre en una transacción mientras haya
  algún congelamiento). La app móvil recibe HTTP 423 con el mismo mensaje.
- **Aplicación del conteo:** podrá saltar el candado solo dentro de su
  transacción con `permitir_movimientos_en_congelamiento()`.
- **Pendiente conocido:** cambios directos a `Lote.cantidad_disponible` sin
  tocar ubicaciones no se bloquean; la aplicación del conteo los corrige al
  sincronizar cada lote.
- Probado con el respaldo 07/12: con Central congelado se bloquean la
  aprobación de llegadas, el conteo móvil y la edición web; Vallejo opera
  normal. Costo del trigger: ~20 µs por fila.

## Fases 1 y 2: cómo usarlo

1. Congelar el almacén (Gestión de Inventario → Congelamiento de inventario).
2. Admin de Django → Campañas de conteo → agregar campaña con sus almacenes.
3. En la lista, acción **"Iniciar almacenes pendientes"**: toma la foto del
   sistema (solo si el almacén está congelado) y pone la campaña en conteo.
4. En la app: **Conteo físico 2027** → almacén → teclear ubicación → la app
   asigna la siguiente vuelta libre (nunca la misma persona dos vueltas) →
   agregar productos → **Terminar vuelta**.
5. Avance, diferencias y recuentos: menú **Gestión de inventario →
   Supervisión de conteo físico** (Administrador y Supervisión).
   - *Reabrir* la última vuelta terminada: la misma persona la retoma en la app.
   - *Liberar* la última vuelta (en curso o terminada): se anulan sus capturas
     y otra persona la cuenta de nuevo. Ambas piden motivo y quedan en la bitácora.

Pendientes conocidos:
- La cola de envíos vive en memoria: si se cierra la app con capturas sin
  enviar, se pierden (la app lo avisa y no deja terminar la vuelta). Para
  guardarla en el teléfono hace falta agregar `@react-native-async-storage/async-storage`.
- Imprimir etiquetas de ubicación (QR o Code128) desde la web: pendiente.
- La caducidad capturada distinta a la del sistema se reporta, pero no se cambia al aplicar.

### Aplicar el conteo de un almacén (fase 5)

Menú **Supervisión de conteo físico** → almacén → **Cerrar y aplicar**:
1. **Cerrar el conteo:** pide que no haya vueltas en curso; la app deja de aceptar capturas.
   Se puede reabrir mientras no se aplique.
2. **Simulación** (también en Excel): qué existencias cambian, piezas que suman y restan,
   claves que quedan en 0, lotes nuevos, reservas que habrá que mover, ubicaciones pendientes.
3. **Aplicar** (escribir APLICAR): en las ubicaciones con todas sus vueltas, cada CNIS + lote
   queda con la última vuelta y lo no encontrado en 0; las pendientes no cambian (hay que
   confirmarlo). Cada cambio deja un movimiento de ajuste con documento `CONTEO:<id>`.
   Las reservas que se quedan sin piezas se mueven a otra ubicación del mismo lote; lo que
   no cabe se reporta para reasignar.
4. **Revertir** (con motivo) mientras el almacén siga congelado: regresa existencias,
   reservas, reservado por ubicación y totales de lote a como estaban, y quita los lotes
   que se crearon.
5. Cuando todo esté bien, **liberar el almacén** en Congelamiento de inventario. Después ya
   no se puede revertir.

### Conteo después de reacomodar el almacén (2026-12-08)

Antes del conteo se reacomoda el almacén, así que los lotes pueden estar en otra ubicación que la del
sistema. El conteo no cambia: en cada ubicación se captura lo que hay y, al aplicar, cada clave + lote
toma el lote que ya existe y se le asigna esa ubicación; solo se da de alta un lote si no existe.
Las existencias no cambian mientras se cuenta: todo se aplica junto al final, con la última vuelta.

- **App: lote que no existe.** Si el lote tecleado no está registrado para la clave, la app lo avisa,
  sugiere lotes parecidos (sin guiones o espacios, O/0, I/1, un carácter de diferencia) y pide
  confirmar antes de guardar. Con muchos lotes, el campo de lote filtra la lista. Endpoint:
  `GET /api/v1/conteo2027/productos/{id}/lotes/verificar?numero_lote=&almacen_id=`.
- **Web: Por lote.** Supervisión → almacén → *Por lote* suma cada clave + lote en todo el almacén.
  *No encontrado* = tenía existencia y ninguna vuelta terminada lo capturó en ninguna ubicación
  (lista para depurar; con Excel). *Completo en otra ubicación* = la cantidad coincide pero cambió de
  lugar. Avance y Aplicar muestran cuántos lotes no se han encontrado.
- **Ubicaciones vacías.** Una ubicación que tenía existencia y quedó vacía por el reacomodo se debe
  recorrer y terminar sin capturas; si no, queda pendiente y conserva su existencia al aplicar.
