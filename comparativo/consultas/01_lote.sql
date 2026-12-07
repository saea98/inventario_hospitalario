-- Saldo por lote (capa 2) + campo denormalizado de reserva (capa 3b)
SELECT p.clave_cnis, l.numero_lote, i.clue,
       l.cantidad_inicial, l.cantidad_disponible, l.cantidad_reservada,
       l.estado, l.fecha_caducidad,
       a.codigo AS almacen, u.codigo AS ubicacion
FROM inventario_lote l
JOIN inventario_producto p      ON p.id = l.producto_id
JOIN inventario_institucion i   ON i.id = l.institucion_id
LEFT JOIN inventario_almacen a  ON a.id = l.almacen_id
LEFT JOIN inventario_ubicacionalmacen u ON u.id = l.ubicacion_id
ORDER BY 1, 2, 3
