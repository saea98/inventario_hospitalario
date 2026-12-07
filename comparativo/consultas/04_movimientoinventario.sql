-- Kardex (sin fechas automáticas ni ids)
SELECT p.clave_cnis, l.numero_lote, i.clue,
       m.tipo_movimiento, m.cantidad, m.cantidad_anterior, m.cantidad_nueva,
       m.motivo, m.documento_referencia, m.pedido, m.folio, m.remision,
       usr.username AS usuario, m.anulado
FROM inventario_movimientoinventario m
JOIN inventario_lote l        ON l.id = m.lote_id
JOIN inventario_producto p    ON p.id = l.producto_id
JOIN inventario_institucion i ON i.id = l.institucion_id
LEFT JOIN inventario_user usr ON usr.id = m.usuario_id
ORDER BY 1, 2, 3, 4, 5, 6, 7
