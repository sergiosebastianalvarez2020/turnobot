# DOM-06: operación, piloto y rollback de TurnoBot Domicilio

Documento local de la entrega DOM-01..DOM-05. Resume cómo operar el módulo, qué controles de privacidad aplican, cómo actualizar el esquema y cómo pilotear o desactivar Domicilio sin perder datos. No contiene secretos ni datos personales.

## 1. Alcance y principios

TurnoBot Domicilio agrega reservas con modalidad `local` o `domicilio`, agenda por profesional y modalidad, márgenes de traslado, cobertura y tarifas por localidad/zona, ubicación privada cifrada, progreso de visita con avisos opcionales y un límite de datos para el asistente de IA.

Principios operativos:

- El módulo nace desactivado. Ningún comercio existente queda habilitado por una migración.
- La habilitación efectiva requiere tres condiciones simultáneas: flag global `TURNOBOT_DOMICILIO_ENABLED=1` en el proceso, autorización de plataforma y activación del comercio.
- Las migraciones son aditivas y versionadas. No se editan migraciones ya aplicadas.
- La ubicación privada se cifra y no se incluye en eventos de Calendar, correos, respuestas públicas de disponibilidad, registros de auditoría ni solicitudes a proveedores de IA.
- Cualquier cambio de esquema o activación en un entorno real requiere respaldo previo y autorización del operador.

## 2. Habilitación, activación y desactivación

### 2.1 Condiciones de habilitación

| Nivel | Control | Efecto |
|---|---|---|
| Global | Variable de entorno `TURNOBOT_DOMICILIO_ENABLED=1` | Habilita el módulo en el proceso. Sin ella, la autorización de plataforma se rechaza y el módulo queda inactivo. |
| Plataforma | Pantalla `/superadmin/negocios/<business_id>/domicilio` | Concede o revoca autorización y registra auditoría. Revocar también desactiva la configuración operativa. |
| Comercio | Pantalla `/admin/domicilio` o `/b/<slug>/admin/domicilio` (owner/admin) | Activa la configuración, define modalidades, servicios, profesionales, horarios y márgenes. |

La condición efectiva es `global && authorized && module_active`, con consistencia entre la modalidad del comercio y la de cada servicio. El estado se recalcula en cada lectura; no se guarda como verdad separada.

### 2.2 Activación paso a paso

1. Confirmar respaldo reciente de la base y del entorno.
2. Aplicar migraciones pendientes según la sección 6 y verificar la versión de esquema.
3. Configurar las claves dedicadas fuera de Git: `DOMICILIO_LOCATION_KEY` (mínimo 32 caracteres) y, si se usan avisos por correo/cola, la clave existente `WHATSAPP_ENCRYPTION_KEY`. No registrar estos valores en logs, documentos ni tickets.
4. Definir `TURNOBOT_DOMICILIO_ENABLED=1` en la configuración del servicio y reiniciar la aplicación de forma controlada.
5. En plataforma, autorizar al comercio piloto y revisar el historial de auditoría.
6. En el panel del comercio, configurar modalidades, servicios, profesionales/recursos, horarios, márgenes, cobertura/tarifas y avisos de visita. Guardar.
7. Verificar que el comercio figura como activo y realizar las pruebas de humo de la sección 8 sin envíos reales.

### 2.3 Desactivación y reactivación

- **Desactivar el comercio:** desmarcar “Activar configuración” en el panel y guardar. Se conservan tablas, configuración, historial y turnos existentes; se bloquean nuevas reservas a domicilio y el comercio deja de estar activo para los límites de IA de Domicilio. Los turnos locales siguen funcionando según la agenda general.
- **Revocar autorización:** desde plataforma, revocar. El sistema pone `authorized=0` y `module_active=0` en una sola operación auditada. La agenda queda bloqueada hasta una nueva autorización y activación.
- **Apagar globalmente:** retirar el flag global o fijarlo en `0` y reiniciar. Todos los comercios quedan inactivos sin borrar datos. Las tareas de aviso en cola se revalidan contra el módulo activo antes de enviar y fallan sin entrega si el módulo está inactivo.
- **Reactivar:** volver a conceder autorización de plataforma, activar la configuración del comercio y revisar que la agenda siga siendo válida. Si el flag global estuvo apagado, la autorización debe repetirse cuando corresponda según el flujo operativo.
- **Precaución de privacidad al desactivar:** un comercio sin Domicilio activo vuelve al chat habitual con texto libre y al riesgo residual documentado en `DOM05_PRIVACY.md`. La desactivación no borra ubicaciones cifradas; la limpieza de retención es una tarea separada.

## 3. Agenda, profesionales y traslados

- Cada recurso reservable activo del comercio puede asociarse a una membresía activa (`owner`, `admin` o `staff`). Una persona y un recurso solo pueden aparecer una vez.
- Los horarios se definen por profesional, modalidad (`local`/`domicilio`) y día de la semana (0=lunes a 6=domingo), con franjas `HH:MM-HH:MM` separadas por coma. Las franjas deben quedar dentro del horario general del comercio, no superponerse y respetar el cierre por día vacío.
- No se pueden reasignar profesionales mientras haya turnos confirmados en esos recursos. Primero se resuelven o cancelan los turnos afectados.
- Los márgenes de traslado se expresan en minutos enteros entre 0 y 360: local→domicilio, domicilio→local y domicilio→domicilio. Local→local no agrega margen.
- El margen se aplica una sola vez entre turnos consecutivos del mismo profesional en el mismo día o en el cruce de medianoche inmediato. No estima rutas reales ni tráfico; es una regla de capacidad conservadora.

## 4. Cobertura, tarifas y reserva a domicilio

- La cobertura se valida por **localidad y zona declaradas por el cliente**. No hay geocercado ni verificación cartográfica: la selección manual de zona debe ser revisada por el comercio en el piloto.
- Modos de tarifa: `free` (sin traslado), `fixed` (tarifa fija por visita) y `zone` (tarifa según zona activa). Montos en centavos, moneda de tres letras. El panel valida montos no negativos y con hasta dos decimales.
- La cotización pública se expone en `POST /b/<slug>/api/domicilio/quote`, con límite de solicitudes por IP/comercio. El admin puede cotizar correcciones de turnos existentes.
- La reserva a domicilio exige la clave `DOMICILIO_LOCATION_KEY`. Sin clave válida se bloquean las reservas nuevas. Se guarda una copia histórica del precio aceptado: servicio, traslado, total, moneda, zona, duración y márgenes aplicados.
- El Wizard público/chat de Domicilio evita pedir la dirección en texto libre: continúa mediante el formulario seguro. La ubicación privada no se incluye en la disponibilidad pública ni en eventos de Calendar.
- Para reprogramar o corregir un turno a domicilio desde el detalle admin se vuelve a cotizar y el cliente/operador acepta el nuevo total antes de guardar.

## 5. Visitas, avisos y asistente de IA

### 5.1 Progreso de visita

- Estados admitidos: `confirmada → en camino → llegó` o `confirmada → llegó`.
- Repetir el mismo evento es idempotente: no duplica historial ni avisos.
- Al reprogramar cambia la fecha/hora del turno y la siguiente transición inicia una versión nueva; los avisos de la versión anterior quedan inválidos.
- Las transiciones y los avisos caducan **2 horas después del inicio del turno**, en la zona horaria del comercio. La interfaz oculta las acciones vencidas.
- El detalle admin del turno muestra estado, datos privados de ubicación, enlace “Cómo llegar”, botón para copiar dirección y el enlace manual de WhatsApp cuando corresponde. El formulario de visita conserva la ruta con `slug` para comercios con URL propia.

### 5.2 Avisos

- Por cada evento (`En camino`, `Llegó`) se elige: sin aviso, WhatsApp manual, correo o ambos.
- **WhatsApp manual** abre un enlace `wa.me` con un borrador que el operador revisa y envía desde su cuenta. El sistema no envía mensajes de WhatsApp automáticamente.
- **Correo** usa la cola existente. El worker revalida antes de enviar: comercio, turno confirmado, modalidad domicilio, módulo activo, versión y estado de visita, fecha/hora, destinatario, preferencia vigente y caducidad. Si algo no coincide, la tarea termina en `failed` sin envío ni reintentos.
- El payload de la cola se cifra con `WHATSAPP_ENCRYPTION_KEY` y solo contiene identificador, evento, versión, fecha y hora. Ni el correo ni el borrador manual incluyen dirección, coordenadas ni indicaciones privadas.

### 5.3 Asistente de IA y privacidad

- Con Domicilio activo, el backend restringe las entradas enviadas a IA a opciones públicas exactas permitidas por `services/ai_data_boundary.py`. El historial del navegador no se reenvía.
- Texto ambiguo o desconocido se responde localmente con la opción de continuar en el formulario seguro.
- Los resultados de herramientas de agenda se presentan localmente; el router rechaza cargas de agenda antes de elegir proveedor, incluyendo fallback.
- La ubicación privada no se incorpora al historial, a solicitudes iniciales, reintentos ni fallback, ni a logs, métricas o eventos de Calendar.
- Los comercios **sin Domicilio activo** conservan el chat generativo habitual y su riesgo residual: un redactor determinístico bloquea patrones comunes, pero texto libre arbitrario con datos de dirección puede llegar al proveedor. Esta decisión está documentada en `DOM05_PRIVACY.md`; eliminar el riesgo exigiría restringir globalmente el chat libre y cambiar sus contratos.
- Las operaciones privadas de identidad, consulta, cancelación y reprogramación se resuelven localmente con sus verificaciones existentes.

## 6. Migraciones y actualización

Archivos nuevos:

- SQLite: `053_domicilio.sql` (ajustes, servicios y auditoría), `054_domicilio_agenda.sql` (profesionales, horarios, márgenes y columna `appointments.modality`), `055_domicilio_reservas.sql` (tarifas, zonas y detalle histórico), `056_domicilio_visits.sql` (preferencias, estado e historial de visitas).
- PostgreSQL: `031_domicilio.sql` a `034_domicilio_visits.sql`, equivalentes.

Procedimiento:

1. Respaldo verificado y ventana de mantenimiento definida.
2. **SQLite:** el arranque ejecuta las migraciones pendientes en orden y registra `schema_version` y `migration_log`; es idempotente. Verificar que la versión final sea 56 y que el conteo de `migration_log` coincida con las migraciones aplicadas.
3. **PostgreSQL:** usar el runner explícito, primero en seco y luego aplicando:
   - `python scripts/migrate_pg.py --dry-run` (con `DATABASE_URL` apuntando al destino correcto)
   - `python scripts/migrate_pg.py`
   - Verificar versión final 34 y `schema_migrations` con 34 filas.
4. Comprobar que los datos previos se conservaron y que `appointments.modality` quedó en `local` para turnos existentes; ningún comercio existente debe quedar con autorización o módulo activo.
5. Reejecutar el runner/migrador para confirmar que no hay pendientes y que los checksums no cambiaron.
6. No modificar archivos de migración ya aplicados: el runner PostgreSQL detecta checksum alterado y falla; SQLite no debe editarse manualmente por el mismo motivo operativo.

Validación local ya realizada sobre bases descartables: creación limpia SQLite 000→056 y PostgreSQL 000→034, actualización desde 052/030 con datos previos, reejecución idempotente, conservación de datos, defaults seguros, restricciones `CHECK` y detección de checksum alterado en PostgreSQL. El detalle final de la ejecución integral está en el informe DOM-06.

## 7. Riesgos y controles

| Riesgo | Control vigente | Acción operativa |
|---|---|---|
| Pérdida de `DOMICILIO_LOCATION_KEY` | Cifrado AES-256-GCM con clave dedicada; sin clave se bloquean reservas nuevas | Resguardar la clave en gestor de secretos; la pérdida impide recuperar direcciones. Para rotar, migrar cifrados antes de retirar la clave anterior. |
| Dirección enviada por chat en comercio sin Domicilio | Redactor determinístico de patrones comunes | Riesgo residual aceptado y documentado; no prometer garantía para texto libre. Piloto con Domicilio activo para usar formulario seguro. |
| Zona declarada incorrecta | Cobertura por localidad/zona declaradas, sin geocercado | Confirmar cobertura con el cliente y revisar tarifas en el piloto. |
| Márgenes de traslado insuficientes | Reglas de conflicto por profesional y modalidad | Medir tiempos reales en el piloto y ajustar márgenes; no representan rutas reales. |
| Aviso manual enviado por error o fuera de horario | Borrador revisable; enlace `wa.me` no automático | Capacitar al operador; usar correo o “sin aviso” cuando corresponda. |
| Aviso vencido o turno modificado | Caducidad de 2 horas y revalidación completa en worker | Revisar tareas `failed`; no reenviar manualmente sin verificar el turno. |
| Falla de transporte de correo | Reintentos de la cola existente | Monitorear cola y worker; los datos privados no viajan en la tarea. |
| Módulo desactivado por error | Triple condición y auditoría de cambios | Revisar historial en panel/plataforma; reactivar según sección 2.3. |
| Ubicaciones retenidas más tiempo del deseado | `purge_old_locations` disponible pero no programado automáticamente | Definir plazo (recomendación inicial: 90 días) y programar tarea operativa antes del piloto. |
| Cambios de esquema no verificados | Runner versionado, checksums y pruebas en bases descartables | Respaldo, `--dry-run`, verificación de versión y datos; nunca editar migraciones aplicadas. |
| Suite Windows con limitaciones | CI Linux es la validación integral; Windows tiene fallos conocidos de symlink y concurrencia | No declarar integralidad por ejecuciones parciales; usar GitHub Actions para el veredicto integral. |
| Dependencia de proveedor de IA | Límite de datos y fallback sin agenda | Con Domicilio activo, texto libre deriva al formulario; verificar que el proveedor no reciba ubicación. |

## 8. Guía de piloto

Objetivo: validar operación real controlada con un comercio autorizado, sin envíos reales en la primera etapa y con evidencia registrada.

1. **Preparación:** respaldo, migraciones aplicadas, claves cargadas fuera de Git, flag global configurado y comercio piloto autorizado. Confirmar que los demás comercios permanecen sin autorización.
2. **Configuración mínima:** un servicio con modalidad domicilio (o ambas), un profesional con recurso, horario semanal acotado, una zona activa con tarifa, márgenes de traslado y avisos inicialmente en “sin aviso” o WhatsApp manual.
3. **Pruebas de humo:**
   - Cotización pública por localidad/zona válida e inválida; verificar límite de solicitudes y ausencia de datos privados en respuestas.
   - Reserva a domicilio desde el flujo público/chat; verificar precio aceptado, enlace seguro y detalle privado solo para owner/admin del comercio.
   - Intento de acceso a detalle y acciones de visita desde otro comercio o sin membresía: debe rechazarse.
   - Transiciones de visita, idempotencia al repetir evento, reprogramación y caducidad de dos horas. Verificar que el formulario conserve el `slug` del comercio.
   - Aviso por correo con proveedor simulado y enlace manual de WhatsApp; confirmar que no hay dirección en el contenido.
   - Chat con Domicilio activo: opciones permitidas, texto libre derivado al formulario, sin historial del navegador ni ubicación enviada al proveedor. Repetir con Domicilio inactivo para documentar el comportamiento residual esperado.
   - Revisión visual en 375, 390, 768 y 1440 px de panel, agenda, cobertura, formulario público, detalle de turno y estados de error.
4. **Operación asistida:** habilitar avisos reales solo cuando el comercio confirme textos, canal y responsable. Revisar cola y auditoría.
5. **Criterios de salida:** sin errores bloqueantes de aislamiento, privacidad, cifrado, migración ni accesibilidad crítica; tiempos de traslado ajustados; comercio capacitado en avisos manuales y tratamiento de direcciones.
6. **Cierre:** definir responsable de retención de ubicaciones, revisar logs sin datos privados y acordar fecha de evaluación de ampliación o rollback.

## 9. Rollback funcional

El rollback funcional es no destructivo y se prefiere al borrado de datos:

1. **Contención inmediata:** desmarcar “Activar configuración” en el comercio y guardar; si es necesario, revocar autorización en plataforma. Opcionalmente apagar el flag global y reiniciar para todos los comercios.
2. **Cola de avisos:** las tareas pendientes se invalidan/rechazan al revalidar contra el módulo inactivo. Verificar que no queden envíos en curso y revisar tareas `failed`.
3. **Aplicación:** desplegar la versión anterior de la aplicación con el procedimiento habitual y autorización correspondiente. Las tablas nuevas son aditivas; si el código anterior las ignora, no es necesario eliminarlas. No ejecutar borrados de tablas ni columnas como rollback.
4. **Esquema:** no revertir migraciones aplicadas ni editarlas. Si una migración falló, restaurar el respaldo en una base aislada, diagnosticar y corregir con una nueva migración.
5. **Datos:** conservar las ubicaciones cifradas y la clave mientras existan turnos que las necesiten. Si se requiere eliminar datos por retención, usar el mecanismo operativo correspondiente con respaldo y autorización expresa, nunca un borrado manual improvisado.
6. **Reactivación:** seguir la sección 2.3 y repetir las pruebas de humo antes de reabrir reservas a domicilio.

## 10. Evidencia local DOM-06

Validación local ejecutada el 2027-01-01 en Windows sobre la rama `main` en `9270128eaaa0ca1e362be540cf2ae7eec8ec4539` con los cambios DOM sin commitear. No se hizo commit, push, despliegue ni modificación de entornos reales. Se usaron bases descartables SQLite y un clúster PostgreSQL 18 temporal en loopback (`127.0.0.1:55471`), detenido al finalizar.

| Comprobación | Comando / alcance | Resultado |
|---|---|---|
| Migraciones descartables | Script local `dom06_migrations_check.py`: SQLite 000→056 y PostgreSQL 000→034; casos clean, upgrade, idempotencia y checksum | `ALL MIGRATION CHECKS PASSED` |
| Focal DOM y contrato (PG) | 10 archivos: `test_application_factory.py`, `test_standalone_create_app.py`, `test_ai_stage3.py`, `test_ai_model.py`, `test_knowledge.py`, `test_domicilio.py`, `test_domicilio_visits.py`, `test_dom05.py`, `test_dom05_boundary.py`, `test_fase_4f_query_adaptation.py` | **284 passed** en 358.55 s; exit 0 |
| Regresión general PG inicial | `tests/` sin visual ni OTP, `-n 8` | 26 failed / 3603 passed / 25 skipped en 3300.61 s; exit 1 |
| Re-ejecución focalizada de afectados | `test_google_calendar_hybrid.py`, `test_migration_window.py`, `test_persistent_identity.py`, `test_s04_appointments_refactor.py` (146 casos recolectados) | **146 passed** en 254.4 s; exit 0 |
| Suite PostgreSQL completa limpia | `tests_pg/`, `-n 2`, contra clúster temporal | **254 passed** en 919.01 s (15:19); exit 0 |
| Flujo OTP → reserva (PG) | `tests/test_otp_booking_flow.py` | **9 passed** en 112.38 s; exit 0 |
| Visuales Domicilio | `tests/visual/test_domicilio_browser.py` (320, 390 y 1440 px) | **5 passed** en 41.13 s; exit 0 |
| Viewports adicionales | Prueba temporal 375 y 768 px, eliminada tras ejecutar | **4 passed** en 24.87 s; exit 0 |
| Ruff check | `python -m ruff check .` | `All checks passed!`; exit 0 |
| Ruff format | `ruff format --check` sobre 24 archivos relevantes | `24 files already formatted`; exit 0 |
| MyPy | `python -m mypy` | `Success: no issues found in 179 source files`; exit 0 |
| JavaScript | `node --check static/landing.js` | exit 0 |
| Diferencias Git | `git diff --check` | exit 0 |

La corrida SQLite-only de la suite general (255 fallos) se excluyó por no representar el backend de validación. Después de corregir los 26 fallos de la corrida general PG, se re-ejecutaron solo los 4 archivos afectados; no se repitió localmente la suite general completa de `tests/` tras esos arreglos. `tests_pg/` sí se ejecutó completo y limpio. La validación integral en `tests/` y `tests_pg/` en CI queda pendiente hasta commitear y publicar los cambios. Este resultado local es un `GO LOCAL` de DOM-06 y no autoriza por sí solo un despliegue a producción. Se mantiene documentado en `docs/DOM05_PRIVACY.md` el riesgo residual de texto libre para comercios sin Domicilio activo.
