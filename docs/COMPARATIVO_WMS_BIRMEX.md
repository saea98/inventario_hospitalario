# Comparativo: WMS BIRMEX contra el Inventario Hospitalario

| Campo | Valor |
| --- | --- |
| Fecha | 2026-12-14 |
| Fuentes del WMS | Manual del escritorio 1.0.96 (103 páginas), manual de la app móvil 1.8.20 (28 páginas), simulador `wms_birmex/simulador-wms` |
| Fuente nuestra | `docs/SDD_SISTEMA_INVENTARIO.md` (2026-12-07), commits hasta `1358eb6` y búsqueda en el código |
| Lector | Responsable del proyecto y equipo de desarrollo |
| Estado | En pausa: se retoma al cerrar el conteo 2027 |

## En resumen

El WMS BIRMEX está más adelantado que nosotros **dentro de la nave del almacén**. Trabaja por puesto: recepción, acomodo, surtido, montacargas, empaque y despacho. Cada puesto avisa al siguiente, y la app móvil confirma cada paso escaneando la etiqueta del rack.

Nosotros estamos más adelantados **antes de que llegue la mercancía y en el control administrativo**. Tenemos citas de proveedor, llegada con documentos y control de calidad, pedidos con propuesta automática, traslados, el conteo físico por campaña y la API de interoperabilidad.

Lo que más nos falta, en orden de importancia:

1. **Reglas físicas del almacén:** capacidad por ubicación, no mezclar productos, zonas exclusivas de controlados y red fría.
2. **Confirmar con escáner** al surtir y al acomodar, no solo al contar.
3. **Empaque y despacho** como etapas propias, con paquete cerrado, transportista, guía y manifiesto.
4. **Asignar tareas de surtido a personas** y medir su productividad.
5. **Calidad y mermas:** cuarentena con dictamen, área de dañados y acta de destrucción con firma.
6. **Avisos entre puestos.**

Antes de copiar funciones, hay que cerrar un pendiente nuestro de integridad. Lo describe el SDD en la sección 4.2.2: los movimientos y las reservas se escriben sin bloqueo de fila. El WMS da por hecho ese control en todas sus reglas.

## Qué es cada cosa

- **WMS BIRMEX.** Sistema de almacén para los CEFEDIS de BIRMEX. Tiene un programa de escritorio, una app móvil instalable (PWA), un tablero para televisión y un portal para el operador logístico. Recibe los ASN, las órdenes, los dictámenes y las citas desde **SIACADIS**; no los captura.
- **Simulador.** Copia del WMS en HTML que funciona sin servidor, para capacitar. Cubre 13 puestos con casos al azar en tres modos: guiado, práctica libre y evaluación. La evaluación se aprueba con 75 y entrega un código de constancia.
- **Inventario Hospitalario.** Nuestro sistema: Django con PostgreSQL, interfaz web y una app móvil (React Native, versión 1.2.2). Hoy la app móvil se usa sobre todo para el conteo físico.

La diferencia de fondo: el WMS **recibe** pedidos y embarques de otro sistema. Nosotros **generamos** pedidos y citas. Por eso varias funciones no se comparan uno a uno.

## Comparativo por etapa

Leyenda: ✅ lo tenemos · 🟡 lo tenemos en parte · ❌ no lo encontré en el código.

### Entrada

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Embarque anunciado (ASN) que llega por integración | Cita de proveedor autorizada y llegada capturada en el sistema | ✅ con otro enfoque |
| Recepción parcial: lo faltante queda pendiente | La llegada registra cantidades por partida | 🟡 hay que confirmar si queda saldo pendiente |
| Lo dañado no se recibe | Hay control de calidad en la llegada | 🟡 |
| Temperatura de llegada obligatoria para red fría, con rechazo fuera de 2–8 °C | El producto solo tiene `tipo_red` (ambiente o red fría); no se captura temperatura | ❌ |
| Ubicación de recepción (andén) | Ubicación default de entrada por almacén (`es_default_entrada`) | ✅ |
| Recibir desde el móvil, también sin señal | La recepción solo es web | ❌ |

### Acomodo

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Lista de lo pendiente de acomodar | Estado `UBICACION` de la llegada | 🟡 |
| Capacidad por ubicación; rechaza lo que no cabe | `UbicacionAlmacen` no tiene capacidad | ❌ |
| Una ubicación guarda un solo producto | No se valida | ❌ |
| Controlados solo en su zona; refrigerados solo en ubicaciones del equipo de frío | No hay tipo de resguardo ni zona exclusiva | ❌ |
| Ubicación asignada por el administrador; si se elige otra, se pide motivo | No existe | ❌ |
| Confirmar la ubicación escaneando la etiqueta del rack | Solo en el conteo 2027 | 🟡 |
| Código de pallet (LPN) | No existe | ❌ |

### Pedido, autorización y surtido

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Orden de suministro | Solicitud de pedido con folio IB | ✅ |
| Lotes sugeridos por FEFO | `propuesta_generator.py`, con margen de 20 días | ✅ |
| Cambiar lote con categoría y motivo | La propuesta se puede editar | 🟡 sin motivo estructurado |
| Botón «¿Por qué se eligió este lote?» | No existe | ❌ |
| Autorizar lo que hay; el faltante queda para después | Estados PARCIAL / NO_DISPONIBLE | 🟡 |
| Surtir desde el andén (cross-docking) | No existe | ❌ |
| Prioridad por programa (Soportes de vida primero, en rojo) | No hay programa ni prioridad | ❌ |
| Ordenar por fecha de entrega al instituto | No encontré fecha comprometida de entrega | ❌ |
| Tareas asignadas a un surtidor, automática o manualmente | Hay `usuario_surtido`, pero no hay cola ni asignación | ❌ |
| Tomar, completar y cancelar una tarea; la cancelada vuelve a la cola con su lote apartado | El picking marca surtido por partida | 🟡 |
| Confirmar la ubicación escaneando al surtir | No existe | ❌ |
| Llamado de montacargas | No existe | ❌ |

### Empaque y despacho

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Paquetes por orden, varios por orden, con número `ORD-…-PAQ-n` | No existe | ❌ |
| Estado de inventario «preparado» entre surtido y salida | Al surtir sale directo del inventario | ❌ |
| Despacho con transportista y guía obligatorios | No existe | ❌ |
| Despacho por remisión, validando lotes y cantidades | No existe | ❌ |
| Manifiesto de embarque en PDF con firmas | Acuse de entrega en Excel/PDF | 🟡 |
| Inventario de cajas de empaque con aviso de abastecer | No existe | ❌ |
| Portal del operador logístico, con rutas y viajes | No existe | ❌ |

### Devoluciones, calidad y mermas

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Devolución de unidad médica a cuarentena | Hay ubicación tipo «cuarentena» y «devoluciones» | 🟡 sin flujo |
| Dictamen sanitario (liberar, dañado, bloquear, baja) | No existe | ❌ |
| Área de dañados con días de permanencia y aviso a los 30 días | Estado de lote «Deteriorado» | 🟡 |
| Acta de destrucción con folio, evidencia y firma electrónica | No existe | ❌ |
| Devolución al proveedor con folio, acuse y firma | Módulo de devoluciones a proveedor | ✅ hay que comparar campos |
| Bitácora de red fría por equipo, con corrección sin borrar | No existe | ❌ |

### Inventario y control

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Existencia por producto, lote, ubicación y estado | `Lote` + `LoteUbicacion` | ✅ |
| Kárdex con motivo y usuario | `MovimientoInventario` y reporte kárdex | ✅ |
| Inventario a una fecha de corte | Reportes de inventario | 🟡 hay que confirmar el corte histórico |
| Ajuste de existencia con motivo | Ajustes en la interfaz | ✅ |
| Conteo cíclico por zona, por claves al azar o por ubicación | Conteo 2027 por campaña, con congelamiento, simulación, aplicación y reversa | ✅ el nuestro es más completo para el conteo anual |
| Trazabilidad de un lote en una pantalla, para retiro de producto | Kárdex por lote | 🟡 |
| Mapa del almacén con colores, búsqueda y reubicación arrastrando | Reporte de ubicaciones vacías | ❌ |
| Etiquetas de ubicación en PDF (A4 o térmica), con Code 128 | Se usan etiquetas en el conteo 2027 | 🟡 hay que confirmar si las generamos |
| Nomenclatura de ubicación configurable por almacén | Campos libres pasillo, rack, nivel y sección | 🟡 |
| Traspasos entre almacenes | Traslados y transferencias | ✅ |
| Retroceder una etapa con motivo y movimiento de reversión | Reversa solo en el conteo 2027 | 🟡 |

### Supervisión y soporte

| Función del WMS | Nosotros hoy | Estado |
| --- | --- | --- |
| Avisos entre puestos que se quitan solos al hacer la acción | Notificaciones por Telegram configurables | 🟡 |
| Avisos push en el móvil con la pantalla bloqueada | No existe | ❌ |
| Panel de control operativo | Dashboard de inicio | 🟡 |
| Indicadores: OTIF, fill rate, exactitud, de muelle a disponible | Desplazamiento mensual | 🟡 |
| Productividad por persona y por día | No existe | ❌ |
| Tablero para televisión con cuenta de solo lectura | No existe | ❌ |
| Reportes armados por el usuario, guardados y compartidos | Reporte de lotes personalizado | 🟡 |
| Registro de errores visible para el administrador | `LogSistema` y `LogErrorPedido` | 🟡 |
| Mesa de servicio con folios y tiempos de atención | No existe | ❌ |
| Asistente de ayuda dentro del sistema | No existe | ❌ |
| Manual dentro del sistema, siempre de la versión vigente | Manuales en `docs/` | 🟡 |
| Sesión por turno y bloqueo por intentos fallidos | Sesión Django y monitor de seguridad | 🟡 hay que confirmar el bloqueo |
| Simulador de capacitación con evaluación | No existe | ❌ |

## Lo que tenemos y el WMS no

- **Citas de proveedor** con autorización, y llegada con documentos, control de calidad y EPA.
- **Pedidos generados aquí,** con propuesta automática y reserva. El WMS los recibe de SIACADIS.
- **Conteo físico por campaña:** congelamiento del inventario, vueltas, captura por unidad, cola sin señal en la app, simulación, aplicación y reversa.
- **API de interoperabilidad** de solo lectura, con llave y alcances.
- **Cargas masivas** desde Excel y más de 70 rutas de reportes.

## Qué conviene hacer y en qué orden

Las propuestas siguen el recorrido de la mercancía. Cada bloque depende del anterior.

| Orden | Bloque | Qué incluye | Por qué en este orden |
| --- | --- | --- | --- |
| 0 | **Integridad** | Un solo servicio de movimientos con bloqueo de fila; reservas con bloqueo | Todo lo demás escribe inventario. Sin esto, más puestos significan más choques. |
| 1 | **Reglas de ubicación** | Capacidad, un producto por ubicación, tipo de resguardo (controlado, red fría), nomenclatura y etiquetas con código de barras | Son la base del escaneo y del acomodo guiado. |
| 2 | **Escaneo en la app** | Acomodar y surtir desde la app, confirmando la ubicación con la cámara. Reusa el lector y la cola sin señal del conteo 2027. | Ya tenemos la mitad hecha. |
| 3 | **Tareas de surtido** | Cola de tareas, asignación a surtidor, tomar, completar y cancelar; prioridad y fecha de entrega | Permite medir productividad. |
| 4 | **Empaque y despacho** | Estado «preparado», paquetes, transportista y guía, manifiesto | Cierra el ciclo de salida con evidencia. |
| 5 | **Calidad y mermas** | Cuarentena con dictamen, área de dañados, acta de destrucción con firma, bitácora de red fría | Lo pide una revisión sanitaria. |
| 6 | **Supervisión** | Avisos entre puestos, panel e indicadores, trazabilidad de lote en una pantalla, retroceder etapa | Aprovecha los datos de los bloques anteriores. |
| 7 | **Soporte y capacitación** | Manual en el sistema, simulador por puesto, mesa de servicio | Cuando el flujo esté estable. |

Montacargas, inventario de cajas, portal del operador logístico y asistente se dejan para después. Dependen de cómo opere cada almacén.

## Qué hay que decidir antes

Estas preguntas son del responsable del proyecto. Cambian el alcance.

1. **¿El sistema va a operar la nave por puestos?** O sea, con surtidor, empacador y despachador como usuarios distintos. Si solo hay una o dos personas por almacén, los bloques 3 y 4 se simplifican mucho.
2. **¿Hay integración con SIACADIS o con otro sistema de BIRMEX?** El WMS recibe de ahí ASN, órdenes, dictámenes y citas. Si nosotros también, cambian la entrada y las devoluciones.
3. **¿Quién emite el dictamen sanitario?** ¿Hay Responsable Sanitario como usuario?
4. **¿Se manejan medicamentos controlados y red fría en zonas físicas separadas?** Define el bloque 1.
5. **¿Hay programas con prioridad,** como Soportes de vida, **o fechas comprometidas de entrega?**

## Qué no pude confirmar

Estos puntos quedaron marcados 🟡 porque la búsqueda en el código no basta. Hay que revisarlos en pantalla:

- si la llegada deja saldo pendiente cuando llega menos;
- si el inventario a una fecha de corte reconstruye la historia o muestra solo el saldo actual;
- si generamos etiquetas de ubicación o solo las leemos;
- si hay bloqueo de usuario por intentos fallidos.
