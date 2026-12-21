# SonarCloud — Saneamiento final: estado de hallazgos excluidos y resueltos

Base: `origin/main` @ `8c48db0` (PR #79). Rama: `fix/sonar-final-sanitize`.
Fecha: 2026-12-21.

Inventario consultado contra la API de SonarCloud (`/api/issues/search` con
`statuses=OPEN,CONFIRMED`). En la base hay **15** hallazgos OPEN/CONFIRMED
(1 VULNERABILITY + 14 MAJOR/CRITICAL), más 0 hotspots en revisión y 0 bugs.

Esta PR resuelve **11** de los 15 (S3776 L493, S107 y 9× S1172). El
defecto estructural del PDF (xref/numeración/longitudes/centrado) era
independiente de los 15 y también se corrigió. De los ítems que la consigna
indica **no modificar**, 2 son los S1192 de `metric_views.sql` y 1 es `ask_ai`
(S3776 L1672); además el CSRF S4502 ya estaba abierto y auditado. Total abierto
tras esta PR: 4 (ask_ai, 2× S1192, S4502). 15 − 4 pendientes = 11 resueltos.

## Resumen por estado

| Hallazgo | Regla | Ubicación | Estado tras esta PR |
| --- | --- | --- | --- |
| Complejidad 18 → 15 | `python:S3776` | `database/database.py::create_business_with_owner` | **Resuelto** (18 → 15; helper `…_provision_business_owner` = 3) |
| 15 parámetros | `python:S107` | `services/appointments.py::_insert_and_build_result` | **Resuelto**: 15 → 3 vía `AppointmentDraft` (13 campos); auxiliares 2 y 4. Sin perder parámetros usados |
| `phone`/`customer_name` sin uso (cancel) | `python:S1172` | `services/appointments.py::cancel_appointment` | **Resuelto**: marcados no-usados; NO son factores de autorización (el `management_token` sí). Justificado: IA/routes los envían por contrato, un test confirma que con token `None` rechaza aunque pasen phone/nombre |
| `phone` sin uso | `python:S1172` | `services/appointments.py::reschedule_appointment` | **Resuelto** (marcado explícito; firma intacta por compatibilidad) |
| `customer_name` sin uso | `python:S1172` | `services/appointments.py::reschedule_appointment` | **Resuelto** (idem) |
| `business_id` sin uso | `python:S1172` | `services/email_dispatcher.py::send_report_email` | **Resuelto** (compatibilidad, `_ = business_id`) |
| `consent_source` sin uso | `python:S1172` | `services/identity/resolution.py::verify_and_link_customer` | **Resuelto** (API pública, `_ = consent_source`) |
| `business_id` sin uso | `python:S1172` | `services/notifications.py::send_apply_notice_to_superadmin` | **Resuelto** (`_ = business_id`) |
| `expires_at` sin uso | `python:S1172` | `services/notifications.py::send_approved_invitation_email` | **Resuelto** (`_ = expires_at`) |
| `style` sin uso | `python:S1172` | `services/reports.py::_PDFWriter.set_font` | **Resuelto + bug real**: ahora aplica negrita (`/F2`) |
| `align` sin uso | `python:S1172` | `services/reports.py::_PDFWriter.cell` | **Resuelto + bug real**: ahora aplica C/R (antes izquierda SIEMPRE) |

Además, el análisis del PDF reveló un defecto previo no contemplado: el
escritor acumulaba el contenido en `self._content` pero `output()` leía
`self._pages`, de modo que los reportes PDF no volcaban texto. Se corrigió el
volicado de páginas.

### Corrección estructural del PDF (defecto independiente de los 15)

La validación reveló que el PDF generado NO se abría: la tabla xref tenía
offsets incorrectos y los objetos 4/5 de fuentes colisionaban con las
páginas/streams (numeración no única), además de `/Length` inconsistente y
centrado con `w=0` fuera del margen. Se reescribió `_PDFWriter.output()` con:

- numeración de objetos correlativa y sin colisiones (catálogo, árbol, página+stream por página, fuentes al final);
- `/Length` = bytes exactos entre `stream\n` y `\nendstream`;
- tabla xref con offsets reales calculados tras serializar;
- `w=0` = ancho disponible (`page_width - 2*margin`), centrado/desplazamiento dentro de los márgenes y rect de borde de ese ancho;
- fuentes con `/Encoding /WinAnsiEncoding` para que los acentos (í, ñ, á) se extraen como Unicode correcto (sin `U+FFFD` ni `(cid:`).

Validación con `pypdf.PdfReader(strict=True)` y `pdfminer`: PDF de 1 y varias
páginas abre, extrae texto y acentos; un xref corrompido es rechazado en modo
estricto (prueba de que el modo estricto es real). Tests unitarios sin BD
(`TestPDFWriterStructure`) + test estricto de `generate_appointment_report_pdf`
con `get_today_appointments` mockeado (sin bases descartables, `pypdf` opcional
vía `importorskip`).

## Ítems que la consigna indica NO modificar todavía

### 1. `services/ai.py::ask_ai` — complejidad 114 (`python:S3776`, L1672)

**Estado real: abierto y NO tocado.**

- Mezcla persistencia de conversación, handoff, preparación de prompt,
  despacho ordenado de herramientas y confirmaciones con efectos secundarios.
- Se mantiene intacta para evitar una refactorización de alto riesgo. No se
  tocó `ask_ai` ni sus llamadores en esta PR.
- Requiere caracterizar los caminos (persistencia, handoff, efectos
  secundarios) antes de dividir; no se marcó como falso positivo.

### 2. `database/metric_views.sql` — 2× `plsql:S1192` (L27 y L54)

**Estado real: abierto y NO tocado.**

- L27: `turnobot_metrics_view_owner` repetido 3 veces dentro del bloque
  `DO $$ ... $$` (PL/pgSQL).
- L54: el mismo nombre de rol repetido en la consulta de verificación de
  privilegios.
- El script usa `DO $$`/psql (`\set`, meta-comandos): una constante PL/pgSQL no
  es portable a ese formato y refactorizar solo para la regla aumentaría el
  riesgo sin cambio funcional. No se marcó automáticamente como falso
  positivo; revisión manual de dialecto/regla pendiente fuera de esta PR.

### 3. `application/__init__.py` — `python:S4502` (L100, CSRF deshabilitado)

**Estado real: abierto y NO tocado; ya auditado previamente.**

- Corresponde al aviso CSRF auditado. La protección sigue siendo por vista
  con tokens vinculados a sesión y excepciones justificadas por
  autenticación explícita/firma. No se cambió SameSite, estado OAuth de
  consumo único ni cabeceras en esta PR.
- Centralización global requiere inventario y migración deliberada de
  excepciones; se documenta su estado real sin modificar.

## Validación ejecutada en esta PR

- `ruff check` y `ruff format --check`: los 7 archivos modificados aprobados.
- `mypy` sobre los 6 módulos modificados: sin errores. Los 3 `attr-defined`
  previos en `services/queue_worker.py` (103/159/163, `getuid`/`fchmod`) son
  limitaciones de Windows, presentes también en `origin/main`.
- Complejidad cognitiva (algoritmo Sonar, `cognitive_complexity`):
  `create_business_with_owner` 18 → 15; ninguna función modificada > 15.
- Comportamiento verificado en SQLite (sin PG): provisionamiento único
  (slug único, settings/agenda/miembros, modo pending), creación/
  reprogramación con token y con `phone`/`customer_name` posicionales y por
  keyword, rechazo con token inválido, y contenido real del PDF con negrita
  y alineación C/R.
- Tests focales nuevos/passing sin PG: `TestPDFWriterFormatting` (5) y
  `tests/test_email_dispatcher.py` (9).

No se ejecutó suite integral local ni CI en esta rama; la validación integral
corre en GitHub Actions tras el push (sin merge ni deploy).
