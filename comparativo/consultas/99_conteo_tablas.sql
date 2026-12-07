-- Filas por tabla: detecta escrituras inesperadas en tablas no cubiertas arriba.
-- Usa estadísticas exactas (count) vía consulta dinámica.
SELECT table_name AS tabla,
       (xpath('/row/c/text()',
              query_to_xml(format('SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text::bigint AS filas
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
  AND table_name NOT IN ('django_session', 'django_admin_log')
ORDER BY 1
