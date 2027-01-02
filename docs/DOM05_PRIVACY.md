# DOM-05: frontera estructurada de privacidad para IA

## Política implementada

La salida hacia proveedores IA se valida en `services.ai_router.AIProviderRouter`
antes de seleccionar proveedor, adaptativo, reintento o fallback. La frontera
acepta únicamente una intención pública canónica exacta, una instrucción de
sistema fija sin datos de negocio y una configuración acotada. Rechaza texto
libre, historial múltiple, contexto comercial, herramientas y resultados de
herramientas. El adaptador administrativo de prueba de proveedor usa la misma
frontera con una sonda fija. No se envían nombres, teléfonos, emails, domicilios,
coordenadas, notas, presupuestos ni contenido libre del comercio.

El chat público habitual ya no entrega consultas libres al proveedor, tanto si
Domicilio está activo como si está inactivo. `routes.public_api` ejecuta primero
las operaciones locales de reserva y responde el resto desde datos estructurados
locales de servicios, precios y horarios. Disponibilidad, identidad, consulta de
turnos, cambios, cancelación, cobertura y cotización se mantienen en flujos
locales o formularios autenticados. Una consulta ambigua recibe una guía local;
si menciona domicilio, ubicación o cobertura ofrece el formulario seguro. Los
datos enviados al formulario no se reenvían al chat ni a proveedores.

`ask_ai` también devuelve respuestas locales y no persiste texto libre ni datos
de contacto. `build_contents` solo puede construir una intención de la lista
cerrada. Si un flujo interno intenta adjuntar datos o una configuración no
permitida, el router falla cerrado antes de todos los proveedores y fallbacks.
Los contenidos de seguimiento de herramientas no satisfacen la forma permitida.

## Cambio de experiencia y límites

- Consultas de servicios, precios y horarios muestran información local actual.
- El cliente inicia disponibilidad y reservas desde selectores/formularios; una
  respuesta generativa ya no interpreta preguntas libres ni conversa sobre
  conocimiento comercial arbitrario.
- Consultas ambiguas reciben instrucciones locales y no se repite ni se refleja
  el texto original en la respuesta.
- Las intenciones canónicas siguen siendo compatibles con la frontera para
  consumidores internos, pero el chat público resuelve sus operaciones localmente.
- La sonda fija del panel superadmin comprueba conexión del proveedor y no
  transporta datos del cliente o comercio.

La política protege las solicitudes a proveedores IA. No convierte el chat en un
canal apropiado para datos privados: los filtros locales de ubicación son una
ayuda de experiencia, no una clasificación perfecta de texto arbitrario. El
texto libre puede procesarse localmente por la aplicación y su persistencia,
telemetría o retención depende de los caminos locales que lo reciban. La
garantía demostrada aquí es que no sale a proveedores IA. Formularios
autenticados deben seguir siendo el único canal para ubicación, identidad y
presupuestos privados.

## Evidencia de esta implementación

- Proveedores simulados capturan contenido y configuración para comprobar que
  solicitudes permitidas contienen solo la intención canónica y la instrucción
  fija, y que direcciones, coordenadas, referencias, contactos, historial,
  campos de herramientas y prompts dinámicos son rechazados.
- Se cubren ambas configuraciones de Domicilio, consultas normales, fallback y
  la sonda administrativa fija.
- SQLite focal: `python -m pytest -v -p no:cacheprovider tests/test_dom05.py tests/test_dom05_boundary.py` — **24 passed, 3 skipped, exit 0**. Los tres skips son variantes PG sin servidor en esa ejecución.
- PostgreSQL descartable propio: mismo grupo más `tests/test_ai_tools_integration.py` y `tests_pg/test_dom05_live.py` — **42 passed, 0 skipped, exit 0**. Clúster propio en `127.0.0.1:65406`, `data_directory`, PID y puerto verificados; detenido con `pg_ctl -m fast -w`, puerto cerrado y directorio temporal retirado.
- Regresión de aislamiento del chat: `tests/test_calendar_ai_isolation.py` — **32 passed, exit 0**.
- Ruff check en 11 archivos Python afectados: **exit 0**. Ruff format check en esos 11 archivos: **11 already formatted, exit 0**.
- MyPy según `[tool.mypy].files`: **207 source files, sin issues, exit 0**. `git diff --check`: **exit 0**.

Estas corridas locales no sustituyen la suite integral de GitHub Actions en
Linux/Python 3.12.
