SELECT s.folio, i.clue, a.codigo AS almacen_destino, s.estado,
       s.observaciones_solicitud AS pedido_ib,
       (SELECT count(*) FROM inventario_itemsolicitud it WHERE it.solicitud_id = s.id) AS items
FROM inventario_solicitudpedido s
JOIN inventario_institucion i  ON i.id = s.institucion_solicitante_id
LEFT JOIN inventario_almacen a ON a.id = s.almacen_destino_id
ORDER BY 1
