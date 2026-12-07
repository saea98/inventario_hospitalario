-- Reglas que deben cumplirse siempre. Cada fila es una violación.
-- regla 1: Lote.cantidad_disponible = suma de sus LoteUbicacion
SELECT 'lote_distinto_de_suma_ubicaciones' AS regla,
       p.clave_cnis, l.numero_lote, i.clue,
       l.cantidad_disponible AS valor, COALESCE(sum(lu.cantidad), 0) AS esperado
FROM inventario_lote l
JOIN inventario_producto p    ON p.id = l.producto_id
JOIN inventario_institucion i ON i.id = l.institucion_id
LEFT JOIN inventario_loteubicacion lu ON lu.lote_id = l.id
GROUP BY p.clave_cnis, l.numero_lote, i.clue, l.cantidad_disponible
HAVING l.cantidad_disponible <> COALESCE(sum(lu.cantidad), 0)
UNION ALL
-- regla 2: reservas activas de una ubicación no exceden su cantidad física
SELECT 'reserva_excede_fisico_ubicacion',
       p.clave_cnis, l.numero_lote, i.clue || ' @ ' || a.codigo || '/' || u.codigo,
       sum(la.cantidad_asignada), lu.cantidad
FROM inventario_loteasignado la
JOIN inventario_loteubicacion lu   ON lu.id = la.lote_ubicacion_id
JOIN inventario_lote l             ON l.id = lu.lote_id
JOIN inventario_producto p         ON p.id = l.producto_id
JOIN inventario_institucion i      ON i.id = l.institucion_id
JOIN inventario_ubicacionalmacen u ON u.id = lu.ubicacion_id
JOIN inventario_almacen a          ON a.id = u.almacen_id
WHERE la.surtido = FALSE
GROUP BY p.clave_cnis, l.numero_lote, i.clue, a.codigo, u.codigo, lu.cantidad
HAVING sum(la.cantidad_asignada) > lu.cantidad
UNION ALL
-- regla 3: campo denormalizado Lote.cantidad_reservada = reservas activas reales
SELECT 'lote_reservada_desfasada',
       p.clave_cnis, l.numero_lote, i.clue,
       l.cantidad_reservada, COALESCE(r.activo, 0)
FROM inventario_lote l
JOIN inventario_producto p    ON p.id = l.producto_id
JOIN inventario_institucion i ON i.id = l.institucion_id
LEFT JOIN (
    SELECT lu.lote_id, sum(la.cantidad_asignada) AS activo
    FROM inventario_loteasignado la
    JOIN inventario_loteubicacion lu ON lu.id = la.lote_ubicacion_id
    WHERE la.surtido = FALSE
    GROUP BY lu.lote_id
) r ON r.lote_id = l.id
WHERE l.cantidad_reservada <> COALESCE(r.activo, 0)
ORDER BY 1, 2, 3, 4
