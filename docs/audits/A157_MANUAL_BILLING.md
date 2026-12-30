# A-15.7 - Cobros manuales

## Alcance implementado

- Cargos por periodos a partir de snapshots contractuales inmutables de A-15.6. Las pruebas gratuitas, renovaciones y costos iniciales siguen politicas explicitas.
- Pagos manuales en ARS enteros, pendientes o confirmados atomicamente, asignaciones parciales, saldo a favor, deteccion de duplicados, anulacion, rechazo, condonacion y auditoria transaccional.
- Medios diferenciados: efectivo, transferencia bancaria, Mercado Pago registrado manualmente y otro medio manual. No se conecta la API de Mercado Pago, no se crean links ni se inician cobros.
- Vistas superadmin para cobros, configuracion, ficha financiera del comercio, suscripcion, cargos, pagos y constancia HTML interna.
- El contrato `billing.get_business_portal_billing_contract()` mantiene una lista de campos permitidos para A-15.8 y no expone correos ni identificadores de operadores. A-15.8 debe derivar `business_id` de la sesion tenant autenticada y aplicar su autorizacion web.

## Fechas

Los datos persisten en UTC (`TIMESTAMPTZ` en PostgreSQL y texto ISO UTC en SQLite). Los campos `datetime-local` de superadmin se interpretan en `America/Argentina/Buenos_Aires` y se convierten a UTC. La interfaz presenta fechas como `dd/mm/aaaa hh:mm` en horario argentino.

## Migraciones

- SQLite: `050_business_billing.sql`.
- PostgreSQL: `028_business_billing.sql` (las numeraciones son independientes entre motores).
- Se conserva la continuidad posterior a A-15.6: `049` SQLite y `027` PostgreSQL. Ambas migraciones de A-15.7 crean la misma estructura y restricciones financieras. `mercado_pago_manual` es un registro manual, no una integracion externa.

## Arquitectura y contratos

`services/billing.py` conserva el contrato publico para rutas, pruebas y suscripciones. Las operaciones comparten locks por comercio, transacciones, idempotencia, eventos y auditoria. `services/billing_portal.py` separa la proyeccion de lectura comercial de la vista interna de plataforma; `billing.get_business_portal_billing_contract()` conserva un punto de entrada estable.

El motor se modularizo por responsabilidades dentro de `services/billing.py`: reconstruccion historica, agregacion actual, elegibilidad de periodos, decisiones del costo inicial, deduplicacion/idempotencia y normalizacion de asignaciones pasan por helpers de dominio. Las operaciones mutables conservan su limite transaccional y los locks compartidos.

## Validacion local realizada

Resultados de A-15.7.1 en `feat/a157-manual-billing`, sobre `5f7cbb27bab5ee688b056d468e24d06662124a36`:

- **PostgreSQL descartable real:** contenedor local `turnobot-a155-pg`, PostgreSQL 16.16. Las credenciales se leyeron en memoria del contenedor y no se imprimieron. Migraciones, esquema y pruebas live pasaron; `tests_pg/test_manual_billing_live.py` tuvo 25 casos aprobados, con aislamiento, transacciones, idempotencia y concurrencia.
- El error inicial `fe_sendauth: no password supplied` provenia del `TURNOBOT_PG_URL` heredado, que no incluia contrasena. Se resolvio usando la configuracion del contenedor local aislado, sin consultar produccion.
- **Bateria focal combinada:** 51 casos aprobados en `tests/test_manual_billing.py`, `tests/test_superadmin_billing_routes.py`, `tests/visual/test_superadmin_billing_browser.py`, `tests_pg/test_manual_billing_live.py`, `tests/test_postgresql_migrations.py` y `tests/test_postgres_schema.py`. Playwright/axe recorrio 320, 375, 390, 768 y 1440 px.
- **Cobertura focal con ramas:** 95.3345% exacto en `services/billing.py`, `services/billing_portal.py` y `routes/superadmin_billing.py`; por archivo, 95%, 100% y 96%. No se excluyo codigo. Se agregaron casos para identificadores, estados de cargos, filas inexistentes, hidratacion y periodos de prueba, cancelados, gratuitos, solapados y ya cargados.
- **HTTP con Flask test client:** sesion platform, CSRF, Origin, configuracion, pagos y cargos, anulaciones, bonificaciones, duplicados, constancias, saldos, errores y aislamiento entre comercios.
- **Ruff check:** aprobado en 15 archivos Python. **Ruff format --check:** 13 archivos formateados.
- **MyPy:** aprobado para 152 archivos configurados, incluyendo servicio, rutas y pruebas SQLite/PostgreSQL/Playwright de A-15.7.
- **`git diff --check` y `py_compile`:** aprobados. Git solo informo normalizacion CRLF en dos plantillas existentes.
- Migraciones PostgreSQL y esquema se comprobaron contra una instancia descartable. La suite integral del proyecto no se ejecuto localmente y debe quedar a cargo de GitHub Actions.

## Complejidad cognitiva

Se hizo una medicion local de complejidad cognitiva basada en AST y se extrajeron los bloques de mayor anidamiento en helpers de dominio. El maximo calculado para funciones de `services/billing.py`, `services/billing_portal.py` y `routes/superadmin_billing.py` es 15. El analisis de SonarCloud en el PR debe confirmar su metrica oficial.

## Estado de gates

Los gates locales solicitados de PostgreSQL descartable, cobertura (>=90%), Ruff, formato, MyPy y diff check pasaron. La CI integral y SonarCloud todavia deben ejecutarse en GitHub; estos resultados locales no los sustituyen.

## Limites

- No se mueve dinero ni se hacen cobros automaticos; Mercado Pago no usa API.
- No se generan facturas ni comprobantes fiscales.
- El portal comercial A-15.8 debe aplicar su gate de titular/administrador, CSRF, aislamiento tenant y rechazo de sesiones delegadas.
- La constancia interna aun no habilita acceso directo del propietario; depende de A-15.8.
