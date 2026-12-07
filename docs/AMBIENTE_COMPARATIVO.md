# Ambiente comparativo (base vs rama)

Sirve para probar un cambio **antes de llevarlo a producción**: se corre el mismo escenario en dos versiones del código, cada una sobre una copia idéntica del respaldo de producción, y se comparan las tablas de inventario resultantes.

- Si el cambio es un **refactor**, base y rama deben quedar **idénticas**.
- Si el cambio **corrige o modifica una regla**, solo deben aparecer las diferencias esperadas.

Todo corre en tu máquina. Nada se conecta al servidor de producción.

---

## 1. Piezas

| Pieza | Qué es |
|---|---|
| `../inventario_comparativo/base` | Copia del código de referencia (lo que está en producción). `git worktree` en modo detached. |
| `../inventario_comparativo/rama` | Copia del código con el cambio. Es una rama normal: ahí se edita y se hace commit. |
| Postgres local (`db`) | Una sola instancia con tres bases: `inventario_respaldo` (plantilla intacta), `inventario_base`, `inventario_rama`. Puerto `127.0.0.1:5440`. |
| `web_base` | Django con el código base sobre `inventario_base` → http://localhost:8701 |
| `web_rama` | Django con el código de la rama sobre `inventario_rama` → http://localhost:8702 |

Los scripts están en `comparativo/`:

| Script | Uso |
|---|---|
| `worktrees.sh crear <ref_base> <rama>` | Crea las dos copias del código. |
| `restaurar.sh <respaldo>` | Carga un respaldo de producción y deja las dos bases listas. |
| `reiniciar.sh` | Regresa ambas bases al estado exacto del respaldo (segundos). |
| `comparar.sh <etiqueta>` | Toma snapshot de ambas bases y las compara. |
| `worktrees.sh quitar` | Quita las copias del código (no borra la rama). |

---

## 2. Requisitos

- Docker Desktop.
- Un respaldo de la base de producción (ver paso 3.2).

No hace falta tener `psql` ni `pg_dump` instalados: todo corre en contenedores.

---

## 3. Uso paso a paso

### 3.1 Crear las copias del código

```bash
comparativo/worktrees.sh crear origin/main feature/mi-cambio
```

- `origin/main` debe ser **exactamente lo que está en producción**. Si producción corre un tag o commit específico, usa ese.
- Si `feature/mi-cambio` no existe, se crea a partir de la referencia base.

### 3.2 Obtener el respaldo de producción

Formato recomendado: custom (`-Fc`), más rápido de restaurar. Desde una máquina con acceso al servidor:

```bash
docker run --rm -e PGPASSWORD postgres:18 pg_dump -Fc -h <host> -p <puerto> -U <usuario> inventario_bd > comparativo/respaldo/prod_AAAAMMDD.dump
```

- `pg_dump` debe ser de la misma versión que el servidor o más nueva. Producción usa Postgres 18; si cambia de versión, ajusta la imagen (y define `PG_IMAGE=postgres:<versión>` en `comparativo/.env`).
- `comparativo/respaldo/` está en `.gitignore`. **El respaldo contiene datos reales: no lo subas al repo ni lo compartas.**

### 3.3 Restaurar

```bash
comparativo/restaurar.sh comparativo/respaldo/prod_AAAAMMDD.dump
```

Además de cargar el respaldo, este script:

- **apaga las notificaciones guardadas en la base** (`ConfiguracionNotificaciones`: Telegram y correo), para que una prueba no mande avisos reales;
- crea `inventario_base` e `inventario_rama` como copias de la plantilla;
- levanta `web_base` y `web_rama`. Cada uno aplica **sus propias migraciones** al arrancar, así que si la rama trae migraciones nuevas, solo se aplican en `inventario_rama`.

Los errores del tipo `role "..." does not exist` en `salidas/restauracion_errores.log` son normales.

Para entrar a la aplicación local usa tu usuario habitual (las contraseñas vienen del respaldo) o crea uno:

```bash
docker compose -f comparativo/docker-compose.yml --env-file comparativo/.env exec web_base python manage.py createsuperuser
```

(repetir con `web_rama`).

### 3.4 Correr el escenario en ambos lados

Haz **la misma secuencia de operaciones** en http://localhost:8701 (base) y http://localhost:8702 (rama). Por ejemplo: registrar una llegada, validar un pedido, surtir la propuesta.

Para que la comparación sea limpia:

- Usa el **mismo usuario** en ambos lados.
- Haz las operaciones **en el mismo orden**.
- Cuando el escenario sea largo o se repita seguido, conviene escribirlo como comando de `manage.py` y correrlo en ambos contenedores.

### 3.5 Comparar

```bash
comparativo/comparar.sh surtido_pedido_123
```

Salida típica:

```
✓ 01_lote: idéntico (15234 filas)
✓ 02_loteubicacion: idéntico (18011 filas)
✗ 04_movimientoinventario: base 90211 filas, rama 90212 filas — 0 solo en base, 1 solo en rama
      + rama: clave_cnis=010.000.0104.00, numero_lote=ABC123, ...
✗ conteo de filas: 1 tabla(s) con distinto número de filas
      inventario_movimientoinventario: base 90211 → rama 90212 (+1)
Invariantes (violaciones encontradas en cada lado):
  = lote_reservada_desfasada: base 37, rama 37
RESULTADO: HAY DIFERENCIAS. Detalle completo en .../salidas/surtido_pedido_123/diferencias
```

- El detalle completo de cada tabla queda en `comparativo/salidas/<etiqueta>/diferencias/<tabla>.csv`.
- Si una columna cambia por razones esperadas (por ejemplo, un texto de `motivo` con la hora), exclúyela: `--ignorar 04_movimientoinventario:motivo`.

### 3.6 Repetir

```bash
comparativo/reiniciar.sh
```

Regresa ambas bases al respaldo en segundos, sin volver a cargarlo.

### 3.7 Limpiar

```bash
docker compose -f comparativo/docker-compose.yml --env-file comparativo/.env down -v
```

```bash
comparativo/worktrees.sh quitar
```

`down -v` borra el volumen de Postgres local (el respaldo cargado). `worktrees.sh quitar` no borra la rama ni sus commits; si la copia tiene cambios sin commit, se niega a quitarla.

---

## 4. Qué se compara

Las consultas están en `comparativo/consultas/`. Todas identifican las filas por **llaves de negocio** (clave CNIS, número de lote, CLUE, código de almacén y ubicación, folio de solicitud), nunca por ids ni fechas automáticas. Así los dos lados se pueden comparar aunque los ids generados difieran.

| Consulta | Contenido |
|---|---|
| `01_lote` | Saldo por lote, reserva denormalizada, estado, caducidad. |
| `02_loteubicacion` | Stock de piso por ubicación (fuente de verdad). |
| `03_loteasignado` | Reservas por solicitud/lote/ubicación y si ya se surtieron. |
| `04_movimientoinventario` | Kardex: tipo, cantidades, motivo, documentos, usuario. |
| `05_solicitudpedido` | Solicitudes: folio, CLUE, estado, pedido IB. |
| `06_propuesta` | Propuestas y sus líneas. |
| `90_invariantes` | Reglas que siempre deben cumplirse (ver abajo). |
| `99_conteo_tablas` | Filas por tabla en **todo** el esquema: detecta escrituras en tablas no cubiertas arriba. |

**Invariantes** (cada fila es una violación):

1. `lote_distinto_de_suma_ubicaciones`: `Lote.cantidad_disponible` ≠ suma de sus `LoteUbicacion`.
2. `reserva_excede_fisico_ubicacion`: las reservas activas de una ubicación superan su cantidad física.
3. `lote_reservada_desfasada`: `Lote.cantidad_reservada` ≠ reservas activas reales.

Es normal que el respaldo ya traiga violaciones (ver SDD 4.2.1). Lo importante es que **la rama no agregue nuevas**. Para agregar una regla o tabla, crea otro archivo `.sql` en `consultas/` con un solo `SELECT` sin `;` al final.

---

## 5. Seguridad

- El compose **no lee `.env` del proyecto**: fija sus propias variables de BD. Es deliberado: los valores por defecto de `settings.py` apuntan a un servidor real, y un contenedor sin variables se conectaría ahí.
- Postgres y las dos aplicaciones solo escuchan en `127.0.0.1`.
- Telegram y correo quedan apagados (variables vacías y `ConfiguracionNotificaciones` desactivada en la base restaurada).
- Los respaldos (`comparativo/respaldo/`) y resultados (`comparativo/salidas/`) están en `.gitignore`.

---

## 6. Limitaciones

- **Concurrencia:** correr el escenario paso a paso no reproduce problemas de simultaneidad, como dos validaciones de pedido al mismo tiempo (SDD 4.2.2). Para esos casos se necesita un escenario que lance las operaciones en paralelo.
- **Cron y jobs:** este ambiente no ejecuta los cron del servidor (caducados, monitor de seguridad). Si un cambio los toca, se corren a mano dentro del contenedor.
- **Migraciones desde cero (corregido):** antes, las migraciones no se podían aplicar sobre una base vacía. `0023_documentollegada_...` duplicaba a `0023_itempropuesta_...` + `0024_llegadaproveedor_...`, `0027` volvía a crear tablas de `0026`, y `0101` buscaba un `ContentType` que en una base nueva aún no existe. Ya se corrigieron sin cambiar el estado final de Django y sin efecto en ambientes donde ya estaban aplicadas. Hoy `migrate` sobre una base vacía y `manage.py test` funcionan.
- **Modelos sin migración:** `makemigrations --check` reporta cambios en modelos que no tienen migración (opciones de `CitaProveedor`, renombres de índices, `choices` de varios campos). Ya existían antes de esta corrección; conviene revisarlos aparte.
- **Arquitectura:** las imágenes son `linux/amd64` para igualar producción. En Mac con Apple Silicon corren emuladas: la primera construcción y el arranque son más lentos.
