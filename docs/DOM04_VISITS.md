# DOM-04: operación y avisos de visitas

El comercio configura por separado los avisos de **En camino** y **Llegó**: ninguno, WhatsApp manual, correo o ambos. WhatsApp manual abre un enlace `wa.me` con un borrador que el operador revisa y envía. El sistema no envía ese mensaje automáticamente.

Una visita solo acepta las transiciones `confirmada → en camino → llegó` o `confirmada → llegó`. Repetir el mismo evento no duplica el historial ni el aviso. Al reprogramar, la siguiente transición inicia una versión nueva y los avisos de la versión anterior quedan inválidos. La fecha y hora de cada versión se guardan en `domicilio_visit_state`.

Las transiciones y los avisos caducan dos horas después del inicio del turno, según la zona horaria del comercio. La interfaz oculta las acciones vencidas. El worker revalida antes de enviar cada correo: comercio, turno confirmado, modalidad, módulo activo, versión y estado de visita, fecha y hora, destinatario, preferencia vigente y caducidad. Una tarea inválida termina en `failed` sin entrega ni reintentos; un fallo de transporte conserva la política de reintentos de la cola.

El contenido de los correos no incluye dirección, coordenadas ni instrucciones privadas. El payload de la cola se cifra con `WHATSAPP_ENCRYPTION_KEY`, conforme a la cola existente, y solo contiene identificador, evento, versión, fecha y hora. El borrador manual incluye nombre, comercio y estado, pero no dirección. `DOMICILIO_LOCATION_KEY` sigue protegiendo la ubicación según [DOM03_PRIVACY.md](DOM03_PRIVACY.md).

Migraciones: SQLite `056_domicilio_visits.sql`; PostgreSQL `034_domicilio_visits.sql`. Las pruebas SQLite y PostgreSQL usan bases descartables y simulan cualquier entrega de correo.
