# DOM-07.5 — Visitas técnicas y presupuestos

## Alcance

Cada comercio habilita la visita técnica por servicio dentro de Domicilio y define tarifa, duración y moneda. La opción queda deshabilitada si no existe esa configuración. El cliente solicita el diagnóstico al reservar y describe el problema en el formulario seguro. La reserva y su tarifa se validan en el servidor.

El comercio puede emitir versiones numeradas de un presupuesto. Los conceptos conservan tipo, cantidad, valor unitario e importe en centavos; el total se calcula en servidor. Una versión aceptada no se modifica ni se reemplaza: una propuesta posterior crea una nueva versión pendiente y requiere otra respuesta. Las respuestas del cliente se validan contra la sesión, comercio, turno, cliente, última versión y vigencia.

Aceptar solo registra la decisión y el importe aceptado. No crea un horario, cobro ni reserva de ejecución. La ejecución requiere una acción posterior del cliente y vuelve a consultar la versión aceptada, el profesional, cobertura, traslado y disponibilidad del intervalo completo. La reserva usa la clave de idempotencia del motor de turnos.

El domicilio de diagnóstico se mantiene en el almacenamiento privado de Domicilio. La ejecución reutiliza el domicilio guardado en servidor y no acepta del navegador precio ni ubicación. La descripción del problema y los presupuestos permanecen en las tablas privadas por comercio y no se envían a proveedores IA.

## Migraciones

- SQLite: `062_domicilio_technical_visits.sql`.
- PostgreSQL: `041_domicilio_technical_visits.sql`.

Ambas crean configuración por servicio, visitas, versiones y conceptos de presupuesto, y vínculo idempotente de ejecución. Son aditivas; no cambian migraciones aplicadas.

## Limitaciones

- El flujo inicial agenda un servicio por visita y un profesional por ejecución. No hay ejecución grupal ni agenda simultánea de varios profesionales.
- La cuenta autenticada muestra el estado y permite responder; esta etapa no crea un mensaje adicional de correo o WhatsApp para cada presupuesto. El cliente consulta el presupuesto desde su cuenta.
- No se inicia cobro, y aceptar no garantiza un horario. La vigencia del presupuesto y la disponibilidad se vuelven a validar al reservar.
