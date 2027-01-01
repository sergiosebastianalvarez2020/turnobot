# DOM-07.4 — Reservas grupales a domicilio

## Alcance implementado

- Cada comercio tiene una opción independiente para habilitar grupos, apagada por defecto, y un límite de 2 a 10 participantes (valor inicial: 5).
- Un responsable con verificación de servidor crea el grupo. Todos los participantes comparten una ubicación y un profesional.
- Cada participante elige un servicio. El servidor obtiene los servicios activos permitidos a domicilio, suma sus precios y duraciones y agrega una sola tarifa de traslado para la dirección compartida.
- La reserva se guarda como un turno ancla de duración agregada y filas de participantes ordenadas dentro de la misma transacción. Los bloqueos e idempotencia existentes protegen el intervalo completo. No se crean reservas parciales.
- Para cada segmento consecutivo se vuelve a validar la agenda del servicio y del profesional. Las rutas de disponibilidad exponen solo intervalos que admiten todos los segmentos.
- Reprogramar revalida el total y todas las agendas; si el precio cambió y no hay una nueva aceptación, la operación se rechaza sin mover la reserva. Cancelar y los avisos/estados de visita existentes operan sobre el turno ancla del grupo.
- Los avisos existentes consultan las instrucciones de preparación habilitadas para todos los servicios del grupo, deduplicadas y sin incluir datos de ubicación. La confirmación previa sigue asociada al turno ancla.

## Datos y privacidad

Las migraciones aditivas SQLite 061 y PostgreSQL 040 agregan configuración, grupo y participantes. Las filas de participante contienen posición, servicio, duración, precio y horas consecutivas; no se guardan nombres, teléfonos ni correos de participantes. El contacto e identidad pertenecen al responsable en el turno ancla. La ubicación sigue guardada mediante el cifrado de Domicilio existente. El proveedor IA no participa en el flujo de reserva grupal ni recibe la ubicación.

## Límites actuales

- Un solo profesional y un único domicilio por grupo; no hay asignación paralela entre profesionales.
- La tarifa de traslado se cobra una vez al grupo, con la tarifa que resulta de la ubicación compartida.
- La gestión reutiliza la reserva ancla. No se permite cancelar o reprogramar a una persona por separado.
- Ante un cambio de precio, la reprogramación exige aceptar el nuevo total mediante el flujo existente; de lo contrario se conserva la reserva original.
- La interfaz identifica participantes por orden y servicio, sin almacenar identidad individual.

## Validación ejecutada

- SQLite: `tests/test_domicilio_group_bookings.py` (idempotencia concurrente, intervalo, reprogramación, cancelación, permisos/activación, aislamiento y compatibilidad individual).
- Navegador: `tests/visual/test_dom074_group_browser.py` con viewport 1440×900 y 390×844.
- PostgreSQL descartable: `tests_pg/test_dom074_live.py`, migraciones repetibles y cotización servidor con precios/duración y un traslado.
- Controles: Ruff, Ruff format, MyPy según `pyproject.toml`, `node --check static/landing.js` y `git diff --check`.
