# SonarCloud: refactor local de incidencias altas

Base: `a632db94ddde6849f4b7bb579043ae7204424c6c` (main tras PR #75 y #77).
Rama: `refactor/sonar-high-integral-cleanup`. Inventario consultado el 21-12-2026.

La API de SonarCloud devuelve **25** incidencias HIGH abiertas/confirmadas,
no 159. Hay una vulnerabilidad abierta y cero hotspots pendientes.
No se modificaron reglas, exclusiones, estados ni umbrales de SonarCloud.

| Categoría | Inicial | Tratadas localmente | Pendientes de cambio/revisión |
| --- | ---: | ---: | ---: |
| Complejidad S3776 | 22 | 21 | 1 |
| Literales SQL S1192 | 2 | 0 | 2 |
| Seguridad S4502 | 1 | 0 | 1 |

“Tratadas” significa refactor implementado y revisado; **no** resolución
confirmada por SonarCloud. La medición definitiva, la cobertura nueva >=80 %,
el Quality Gate y la ausencia de nuevas incidencias requieren CI tras publicar.

## Cambios y complejidad inicial

| Archivos | Funciones afectadas: complejidad inicial |
| --- | --- |
| `database/pg_pool.py` | init_pg_pool 18; split_sql_statements 55; adapt_query_for_postgres 22; _protected_sql_spans 48; _split_top_level_items 18; _scan_values_tuples 35; _scan_quoted_identifier 18; _adapt_update_boolean_params 18 |
| `database/database.py` | create_business_with_owner 23; _validate_weekly_schedule_entry 18 |
| `database/metrics_ro.py` | run_metrics 16 |
| `database/migration_window.py` | validate_window_manifest 34 |
| `database/migrator.py` | migrate_sqlite_to_postgres 41 |
| `routes/public.py`, `routes/public_api.py` | Validadores de reserva: 28 y 22 |
| `services/appointments.py` | create_appointment 24; reschedule_appointment 18 |
| `services/google_calendar.py` | sync_appointment_to_google_calendar 19 |
| `services/queue_worker.py` | Lock SQLite 19; informes programados 16 |
| `services/whatsapp/webhooks.py` | _handle_messages_change 16 |

Se separaron validación, escaneo SQL y procesamiento por elemento. Se revisaron
orden de errores, pertenencia al comercio, límites transaccionales, locks,
rollback/commit y consumo OTP. La complejidad posterior se revisó estructuralmente
con objetivo <=15, incluidos auxiliares; no hay medición local del analizador Sonar.

## Pendientes justificados

- `services/ai.py::ask_ai` (114): mezcla persistencia de conversación, handoff,
  preparación del prompt, despacho ordenado de herramientas y confirmaciones
  con efectos secundarios. Requiere caracterizar esos caminos antes de dividirla;
  se mantiene intacta para evitar una refactorización de alto riesgo.
- Dos `plsql:S1192` en `database/metric_views.sql`: es un script PostgreSQL/psql.
  Los literales son nombres de roles usados por comprobaciones de privilegios.
  Introducir constantes PL/SQL no es compatible con ese script; convertirlo a
  SQL dinámico solo para satisfacer la regla aumentaría el riesgo. Revisión manual
  de dialecto/regla pendiente; no se marcó como falso positivo automáticamente.
- `python:S4502`: se reutiliza [la auditoría CSRF](SONARCLOUD_MAIN_CSRF.md)
  y la corrección OAuth ya integrada por #77. La protección sigue siendo por vista,
  con tokens vinculados a sesión y excepciones justificadas por autenticación
  explícita/firma. No se cambió SameSite=Strict, estado OAuth de consumo único,
  cabeceras ni aislamiento. Una centralización global necesita inventario y
  migración deliberada de excepciones; no se introduce en este refactor.

## Evidencia local

- Ruff check y format: los 11 módulos modificados aprobados.
- MyPy configurado: 51 archivos aprobados. Comprobación explícita de los 11:
  tres errores preexistentes en Windows en `services/queue_worker.py`, líneas
  103 y 159 (`Module has no attribute "getuid"`) y 163
  (`Module has no attribute "fchmod"`), todos `attr-defined`.
  La versión base reproduce los mismos errores en 103, 238 y 242.
  Con plataforma Linux aparecen tres `unused-ignore` preexistentes del uso de
  fcntl (196, 252, 254); no se añadieron supresiones. Los cuerpos sin tipos
  conservan el alcance incremental configurado de MyPy.
- Adaptación SQL sin PostgreSQL: 78 aprobadas, 6 pruebas reales deseleccionadas.
  Comparación diferencial de splitter/spans contra la base: 20.000 entradas
  deterministas sin diferencias.
- Pool/parser/migrador: 43 aprobadas, 1 omitida (requiere PostgreSQL).
- OAuth/CSRF focal: 10 aprobadas, 1 omitida, 90 deseleccionadas y 4 subpruebas
  aprobadas con SQLite temporal.
- PostgreSQL 18.7 local efímero: **47 aprobadas, 0 fallidas, 0 omitidas,
  114 deseleccionadas** (121 s). Incluye seis adaptaciones booleanas reales,
  creación/reprogramación de reservas, aislamiento, validaciones públicas y
  migrador (copia, rollback, dry-run, destino ocupado e identidad/FKs).
  El clúster se detuvo y eliminó al finalizar.
- Los seis fallos iniciales `no such table: users` se produjeron al ejecutar
  casos de PostgreSQL sin su backend preparado; esos seis casos pasan con el
  PostgreSQL efímero. Un primer lanzador quedó bloqueado por pipes heredados
  antes de ejecutar pytest; se cerró ese proceso y se corrigió el lanzador.
- Comprobación de contenido Git: 52 archivos de migraciones idénticos a la base.
  Se preservan ventana 001-010, checksums, PostgreSQL 014/015 y SQLite 036/037.

No se ejecutó una suite integral local. Los resultados de grupos separados
no equivalen a una suite integral aprobada. No hubo push, merge, despliegue,
acceso a producción ni operaciones AWS/OCI.

Recomendación: GO para solicitar autorización de publicación y ejecutar CI
integral en Linux/Python 3.12. NO-GO para merge hasta validar CI, SonarCloud,
cobertura y resolver o aceptar explícitamente los pendientes de revisión.
