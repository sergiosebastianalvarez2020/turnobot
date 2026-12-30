# A-15.8 — Portal de suscripción del comercio

## Estado de integración

La rama parte de `origin/main` `e0ea7bb981f176ceff7105e3d6dbeb1cc04c9fc7`, que incluye A-15.3, A-15.5, A-15.6 y la remediación de seguridad S-01. A-15.7 no está integrada en esta base ni se encontró un PR abierto para su rama. Por eso esta iteración implementa la navegación y la vista del contrato de suscripción disponible en A-15.6; no implementa lecturas de cargos, pagos, saldos, constancias o instrucciones de pago y no declara vacíos esos saldos.

## Arquitectura y seguridad

- Rutas de solo lectura `GET /admin/suscripcion` y `/b/<slug>/admin/suscripcion`, registradas en `routes/register_admin.py`.
- Reutiliza el gate administrativo actual de `routes.admin._require_admin_membership`: el titular (`owner`) y el rol explícitamente administrativo (`admin`) pueden leer el contrato; `staff`/`customer` quedan denegados por el gate. Esto coincide con «titular o usuario expresamente autorizado» de A-15.8. Verifica el slug con `_check_route_slug` y rechaza cualquier contexto `delegated_management` con 403. El diseño A-15.7 excluye el portal del comercio, por lo que la política detallada de visibilidad de cargos/pagos deberá confirmarse al integrar su contrato antes de exponer esos datos.
- El comercio se obtiene del contexto de tenant de la sesión/host mediante `get_current_business_id()`; nunca de parámetros de consulta. La lectura usa `services.subscriptions.list_business_subscriptions()` y `get_subscription_billing_contract()`, no consultas directas a tablas ni cálculos financieros.
- La plantilla recibe una lista permitida de campos de presentación: plan, precio efectivo congelado, periodicidad, estado, período contractual y características del snapshot. No renderiza notas, IP, correo de actores, eventos internos ni auditoría.
- La navegación «Mi suscripción» se agrega al panel administrativo. No existe endpoint de escritura ni cambio financiero. Las solicitudes de plan, renovación y cancelación solo preparan un correo de consulta a soporte; no cambian el contrato ni cancelan nada.
- `static/admin_subscription_portal.css` adapta la vista a pantallas estrechas, usa texto con contraste legible y conserva foco visible. No requiere migraciones.
- El mapa de rutas suma exactamente dos reglas y dos endpoints (291 reglas / 252 endpoints); los contratos de `application_factory` y `standalone_create_app` se actualizaron y enumeran las URLs canónicas.

## Contrato de consumo propuesto para A-15.7

Al integrarse A-15.7, el portal consumirá un servicio de lectura de resumen por `business_id` resuelto por el servidor. El view model esperado contiene:

- `subscription`: snapshot actual de A-15.6, formateado por el servicio comercial.
- `billing_summary`: resumen actual derivado por A-15.7, con moneda, deuda vencida, cargos pendientes, pagos confirmados, pagos parciales y créditos separados.
- `charges` y `payments`: filas ya filtradas por el servicio al `business_id` autorizado, con solamente campos públicos del comercio.
- `payment_instructions`: métodos/instrucciones configurados por plataforma y visibles al comercio.
- `receipts`: identificador y URL de descarga de constancias internas autorizadas.
- `request_capabilities`: solicitudes permitidas; enviar una solicitud no ejecuta acciones contractuales.

El portal no recibirá notas internas, actor/IP de auditoría, candidatos de pagos duplicados, datos de otros comercios ni estados de plataforma no destinados al comercio. No recalculará deuda o importes. La conexión a ese contrato y sus permisos se completará cuando A-15.7 esté integrada.

## Pruebas previstas y estado

- `tests/test_business_subscription_portal.py`: gate owner/admin, rechazo de delegación, slug, aislamiento del ID de tenant, estados de suscripción y filtrado de campos internos.
- `tests/visual/test_business_subscription_portal_browser.py`: Playwright Chromium y axe en 320, 375, 390, 768 y 1440 px. Usa contrato sintético únicamente en prueba.
- `tests_pg/test_business_subscription_portal_live.py`: integra A-15.6 con una suscripción real en PostgreSQL descartable y verifica el read model del portal. Tras A-15.7 se agregarán lecturas reales de cargos, pagos, saldos e instrucciones/constancias.
- No se añadió migración; el portal no persiste solicitudes ni modifica contratos.

## Resultados locales y limitaciones

- SQLite + Chromium/axe y contratos de `application_factory`/`standalone_create_app`: **20 passed, 10 deselected** en la selección focal final. El grupo visual cubre los cinco anchos.
- Cobertura de `routes/business_subscription_portal.py`: **95%** en esa batería focal.
- Regresiones A-15.5/A-15.6: **24 passed** (`tests/test_commercial_plans.py` y `tests/test_subscriptions.py`).
- Ruff check/format, MyPy explícito sobre los cinco archivos Python nuevos/tocados y `git diff --check`: aprobados al finalizar esta iteración.
- PostgreSQL local: el test de integración quedó **skipped** porque `TURNOBOT_PG_URL` no está configurada. No se cuenta como aprobado.

Hasta integrar A-15.7, el portal identifica explícitamente como no disponibles los cargos, vencimientos financieros, deuda, pagos, saldos a favor, instrucciones y constancias. No presenta montos cero ni datos de ejemplo en runtime. Las pruebas no deben confundirse con validación de las tablas ni permisos de A-15.7. El PR definitivo queda pendiente de integrar A-15.7, sustituir este aviso por el servicio final de lectura y ejecutar la prueba PostgreSQL descartable; no se publicará mientras ese contrato real siga pendiente.
