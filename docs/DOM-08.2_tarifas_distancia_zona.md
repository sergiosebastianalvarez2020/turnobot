# DOM-08.2 — Tarifas avanzadas por distancia y zona

## Política

La tarifa avanzada es opcional y se crea desactivada. Mientras está desactivada,
DOM-03 conserva la tarifa fija o por zona habitual. Al activarla, cada comercio
elige una sola base (`fixed` o `zone`), las zonas habilitadas, la distancia
incluida, el valor por kilómetro, un máximo de traslado opcional y una política
de respaldo (`fixed`, `zone` o `manual`). No se suman las dos tarifas base.

La distancia se calcula con metros enteros y montos en centavos. El adicional
es `ceil(max(0, distancia_metros - incluida_metros) * centavos_por_km / 1000)`.
Se suma una sola vez a la base seleccionada; si el máximo es mayor que cero,
el traslado final es el menor entre esa suma y el máximo. Los importes inválidos,
negativos, fuera de rango o con precisión superior a la moneda se rechazan.

Solo la fuente explícita `authorized_external` se considera facturable. DOM-08.1
actualmente ofrece únicamente la estimación simulada local, marcada como
`simulated`, que nunca se cobra. Una estimación ausente, simulada, mal formada o
de fuente no autorizada activa el respaldo configurado. Con `manual`, la
cotización se detiene y pide una cotización manual. Esto evita cobrar una
distancia aproximada como si fuese una medición autorizada. Hoy no hay proveedor
externo real habilitado, credenciales ni llamadas de red para rutas.

## Privacidad y snapshots

El origen del comercio se cifra con la clave de ubicaciones de Domicilio y
contexto asociado al comercio y propósito. El destino se toma de la ubicación
autorizada de la cotización; no se guarda en texto claro. Las claves de caché de
DOM-08.1 son HMAC opacas, limitadas por tamaño y vencimiento, y aisladas por
comercio. Logs y auditoría de configuración no incluyen coordenadas.

La respuesta de cotización incluye únicamente el desglose (metros, origen de la
estimación, modo de base, adicional, respaldo y total), nunca coordenadas ni
referencias. El servidor vuelve a cotizar al confirmar y exige el total aceptado
si cambió. Los snapshots de cotización guardan la regla aplicada y el precio
aceptado, sin ubicación. La reprogramación que cambie el precio debe volver a
recibir aceptación usando el flujo existente.

La vista previa del panel es un ejemplo aritmético en el servidor; no comprueba
una ruta real, no crea una reserva y no cobra. Los comercios sin función activa
continúan usando DOM-03. Para visitas técnicas y grupos, la cotización existente
reutiliza el único cargo de traslado. En una instalación actual, esos flujos
solo pueden aplicar el respaldo mientras la única fuente de rutas siga siendo
simulada.

## Persistencia y validación

- SQLite: `migrations/064_domicilio_distance_pricing.sql`.
- PostgreSQL: `migrations_pg/043_domicilio_distance_pricing.sql`.
- `domicilio_distance_pricing` almacena opciones privadas por comercio.
- `domicilio_distance_pricing_zones` limita zonas dentro del mismo comercio.
- `domicilio_distance_quote_snapshots` conserva el cálculo sin ubicaciones.
- La interfaz administrativa está limitada a owner/admin, usa CSRF y valida
  valores en el servidor.

La validación local focal no equivale a la suite integral Linux de CI.
