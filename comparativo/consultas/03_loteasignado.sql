-- Reservas (capa 3, fuente de verdad de lo comprometido)
SELECT s.folio AS solicitud, p.clave_cnis, l.numero_lote, i.clue,
       a.codigo AS almacen, u.codigo AS ubicacion,
       la.cantidad_asignada, la.surtido
FROM inventario_loteasignado la
JOIN inventario_itempropuesta ip   ON ip.id = la.item_propuesta_id
JOIN inventario_propuestapedido pp ON pp.id = ip.propuesta_id
JOIN inventario_solicitudpedido s  ON s.id = pp.solicitud_id
JOIN inventario_loteubicacion lu   ON lu.id = la.lote_ubicacion_id
JOIN inventario_lote l             ON l.id = lu.lote_id
JOIN inventario_producto p         ON p.id = l.producto_id
JOIN inventario_institucion i      ON i.id = l.institucion_id
JOIN inventario_ubicacionalmacen u ON u.id = lu.ubicacion_id
JOIN inventario_almacen a          ON a.id = u.almacen_id
ORDER BY 1, 2, 3, 4, 5, 6
