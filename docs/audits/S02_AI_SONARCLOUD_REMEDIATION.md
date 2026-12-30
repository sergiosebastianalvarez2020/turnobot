# S-02 — Saneamiento SonarCloud del sistema de IA

## Alcance

Rama `fix/sonar-ai-maintainability`, basada en `origin/main` `924e00bc6f342852a722eac524f93349f3081d44`. Se atendieron los avisos SonarCloud abiertos dentro de los archivos S-02 indicados: extracción de helpers para complejidad cognitiva, eliminación de parámetro interno no usado, constantes de modelos, simplificación de iteración/condicionales y separación manual de aserciones compuestas. No se tocaron archivos del alcance de S-01 ni módulos fuera de la lista solicitada.

## Cambios

- `routes/ai_monitoring.py`: separa lectura/validación del formulario, acciones, límite de tasa y período; las rutas conservan CSRF, gate platform y auditoría.
- `services/ai_adaptive.py`: separa validación de respuestas/herramientas y combinación de modelos; mantiene selección, rutas y migración de opciones.
- `services/ai_provider_feedback.py`: separa análisis del `Retry-After` y del payload de error.
- `services/ai_adaptive_store.py`: separa actualización/reapertura de incidentes, evaluación de cuota/circuito y persistencia de muestras.
- `services/ai_adaptive_alerts.py`: separa claim, contenido y finalización de entrega; la fila PostgreSQL se consume por índices explícitos.
- `services/ai_adaptive_admin.py`: separa validación y persistencia de modelos/proveedores.
- `services/ai_router.py`: separa preparación e invocación de intentos preservando deadline global, timeout por proveedor, fallback y contabilidad.
- `services/ai.py`: simplifica snapshot de clientes y extracción del resultado de herramienta; quita `conversation` de `build_contents`, cuya única llamada interna no lo usaba.
- Pruebas focales: aserciones divididas sin remover condiciones y ramas de monitoreo/feedback cubiertas con mocks. No se realizaron llamadas reales a proveedores.

## Validación

- Ruff check, Ruff format check, MyPy explícito sobre los ocho módulos de producción y `git diff --check`: resultados registrados al cerrar esta rama.
- Pruebas SQLite y mocks: los ocho módulos arriba indicados finalizaron con **224 passed, 22 deselected**, en 194,81 s. La exclusión corresponde a casos PostgreSQL identificados por `-k 'not postgresql'`; no representa casos aprobados. Tras rebasar sobre la punta actual de `origin/main`, los otros siete módulos dieron 202 passed y `test_conversation_flow.py` se repitió por separado: 22 passed, 22 skipped (casos PostgreSQL). La primera repetición integrada tuvo un error de configuración de `--basetemp` en esos 22 casos; repetir con el directorio padre creado resolvió el harness sin cambios de código.
- Cobertura de esos módulos con `coverage.py`: **71% total**. Desglose: `routes/ai_monitoring.py` 100%, `services/ai_adaptive.py` 91%, `services/ai_adaptive_admin.py` 80%, `services/ai_adaptive_alerts.py` 87%, `services/ai_adaptive_store.py` 95%, `services/ai_provider_feedback.py` 95%, `services/ai.py` 55% y `services/ai_router.py` 48%. Es cobertura total de los archivos fuente incluidos en la batería focal, no diff-coverage de SonarCloud; no se afirma un porcentaje de cobertura de código nuevo. Las pruebas existentes se preservaron y se agregaron casos de rutas/feedback.
- PostgreSQL descartable: `tests_pg/test_ai_adaptive_live.py` no pudo iniciar porque el fixture local rechazó la conexión a `127.0.0.1:55439` (`fe_sendauth: no password supplied`). Ningún caso PostgreSQL llegó a ejecutarse. No se modificó ni mostró ninguna credencial.
- No se ejecutó la suite integral local; CI integral queda para GitHub Actions.

## Pendientes y límites

La validación real PostgreSQL permanece pendiente de un entorno descartable correctamente configurado. La cobertura de `ai.py` y `ai_router.py` sigue baja en esta batería focal y requiere la suite correspondiente de CI para una medición integral; no se aumentó artificialmente ni se atribuyó a líneas nuevas. No se cambiaron proveedores, modelos, configuración comercial, límites ni reglas del router. Esta rama no declara aprobado el Quality Gate; el análisis posterior al push debe confirmarlo.
