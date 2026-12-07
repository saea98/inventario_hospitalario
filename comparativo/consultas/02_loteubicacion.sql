-- Stock de piso por ubicación (capa 1, fuente de verdad)
SELECT p.clave_cnis, l.numero_lote, i.clue,
       a.codigo AS almacen, u.codigo AS ubicacion,
       lu.cantidad, lu.cantidad_reservada
FROM inventario_loteubicacion lu
JOIN inventario_lote l          ON l.id = lu.lote_id
JOIN inventario_producto p      ON p.id = l.producto_id
JOIN inventario_institucion i   ON i.id = l.institucion_id
JOIN inventario_ubicacionalmacen u ON u.id = lu.ubicacion_id
JOIN inventario_almacen a       ON a.id = u.almacen_id
ORDER BY 1, 2, 3, 4, 5
