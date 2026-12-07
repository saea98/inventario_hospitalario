SELECT s.folio AS solicitud, pp.estado AS estado_propuesta,
       pp.total_solicitado, pp.total_disponible, pp.total_propuesto,
       p.clave_cnis, ip.cantidad_solicitada, ip.cantidad_disponible,
       ip.cantidad_propuesta, ip.cantidad_surtida, ip.estado AS estado_item
FROM inventario_itempropuesta ip
JOIN inventario_propuestapedido pp ON pp.id = ip.propuesta_id
JOIN inventario_solicitudpedido s  ON s.id = pp.solicitud_id
JOIN inventario_producto p         ON p.id = ip.producto_id
ORDER BY 1, 6
