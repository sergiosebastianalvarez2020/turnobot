# A-11.84 — Cierre definitivo y preparación de publicación

## 1. Revisar el estado real

### Rama y SHA

| Elemento | Valor |
|---|---|
| **Rama actual** | `feature/customer-identity-schema` |
| **SHA actual (HEAD)** | `7179234c1bee6a748a91915135775095c8c8af95` |
| **HEAD vs origin/feature/customer-identity-schema** | Iguales: el remote ya tiene los 3 commits (`d516449`, `c5ec845`, `7179234`) |
| **HEAD vs origin/main** | No mergeado |

### Archivos modificados (7, en working tree, sin commitear)

| Archivo | Cambio principal | Dif diff lines |
|---|---|---|
| `routes/public.py` | Removido `authenticated_customer_id` flow público (R08) | `-8 líneas` |
| `services/appointments.py` | Bloque `if is_identity_enabled()` + `customer_id` en INSERT/resultado | `+29 insertions, -3 deletions` |
| `services/identity/business_customers.py` | Adaptación PG menor (`cur.fetchone` + `lastrowid` fallback) | `+5 lines` |
| `services/identity/channels.py` | Igual adaptación PG | `+5 lines` |
| `services/identity/consent.py` | Igual adaptación PG | `+5 lines` |
| `services/identity/registry.py` | Igual adaptación PG | `+5 lines` |
| `services/whatsapp/flows.py` | Pasa `authenticated_customer_id` desde sesión OTP a `create_appointment()` | `+1 line` |

### Archivos untracked (52+)

- `.a1158_lab/`, `MANUAL_COMERCIOS.md`, `build_manual.*`, `scripts/lab/`, `ssm_*`, `write_*`, `tests/test_*.py` varios, `docs/analyze_guide.py`, `docs/manuales/`, y más.
- **Fuera del scope A-11.82** — no deben incluirse en el commit de publicación sin autorización explícita.

### Lo que ya estaba en el remote (origin/feature/customer-identity-schema)

Los 3 commits ya empujados:
- `d516449` — feat: add OTP delivery and verification services (A-11.82)
- `c5ec845` — feat: publish A-11.72 frontend corrections
- `7179234` — feat: add OTP verification interface to reservation wizard (HEAD actual)

**No hay commits pendientes de push** — el working tree tiene modificaciones sin commitear sobre esa base.

### Diffs frente a la base `origin/feature/customer-identity-schema`

```
git diff origin/feature/customer-identity-schema..HEAD --stat
```
(no output = los 3 commits locales ya coinciden con el remote; los cambios sin commitear son nuevos)

## 2. Resolver el alcance

### Archivos que deben publicarse juntos (dependencias funcionales)

Para que el sistema funcione realmente después del push, estos archivos deben commitearse en la secuencia indicada:

| Commit | Archivos | Por qué |
|---|---|---|
| **Commit 1** | `routes/public.py` | **Superficie pública obligatoria** — remover `authenticated_customer_id` para satisfacer test R08. Este es el cambio más detectable y el que la CI validará inmediatamente. |
| **Commit 2** | `services/appointments.py` | **Lógica de identidad obligatoria** — el bloque `if is_identity_enabled(connection, business_id):` con resolución de identidad y `customer_id` en INSERT/resultado. Debe ir junto con Commit 1 porque la ruta pública ya no pasa el parámetro, así que el servicio debe manejar `None` por defecto. |
| **Commit 3** | `services/whatsapp/flows.py` | **Flujo OTP opcional** — añadir `authenticated_customer_id=session.get("authenticated_customer_id")` a la llamada a `create_appointment()`. Este cambio es independiente y fue documentado en A-11.75 como "menor, validar en aislamiento". Puede postergarse a una publicación subsiguiente si es necesario. |

### Archivos NO necesarios para la publicación mínima

| Archivo | Razón |
|---|---|
| `services/identity/business_customers.py` | Adaptaciones PG menores (`cur` variable + `lastrowid` fallback) — no afectan lógica de negocio; pueden publicarse separadamente |
| `services/identity/channels.py` | Igual adaptación PG — lo mismo que above |
| `services/identity/consent.py` | Igual adaptación PG |
| `services/identity/registry.py` | Igual adaptación PG |
| `templates/reservar_wizard.html` | Ya estaba commiteado en `7179234` (HEAD actual); no hay diff nuevo |
| `routes/register_public_api.py` | Ya venía sin `authenticated_customer_id` pre-A-11.80; sin cambios nuevos |

### ¿Qué sucede si solo se pubblica Commit 1?

- **R08 pasa:** ✅ `authenticated_customer_id` ya no aparece en `routes/public.py`
- **TypeError riesgo:** ⚠️ Si `services/appointments.py` no se incluye, la firma original sin `authenticated_customer_id=None` podría causar TypeError en entornos que no tengan el parámetro. Pero el cambio A-11.80 ya lo incluye, así que este riesgo se evita publicando los Commit 1 y 2 juntos.
- **Funcionamiento:** La ruta pública dejará de derivar y pasar `authenticated_customer_id`. Las reservas anónimas continúan funcionando normalmente (identidad deshabilitada = bloque salteado).

### ¿Excluir templates ni módulos nuevos sin comprobar dependencias?

- **`templates/reservar_wizard.html`:** Ya fue modificado en commit `7179234` (feat: add OTP verification interface to reservation wizard). No hay diff nuevo, por lo que ya forma parte del historial público. No hay que volverlo a incluir.
- **Módulos `services/identity/*.py`:** Son adaptaciones PG menores; la lógica de negocio no cambia. Pueden agregarse en una publicación subsiguiente si el equipo así lo desea.

### No incluir archivos ajenos al alcance

- **Los 52+ archivos untracked** — `.a1158_lab/`, manuales, scripts de laboratorio, logs, `ssm_*`, `write_*`, tests varios, docs de auditoría variada, `config_test.py`, `dashboard_check.txt`, etc.
- Estos están explícitamente fuera del scope A-11.82. Su publicación requiere autorización externa y no se incluirán en el commit de publicación actual.

## 3. Preparar commits

### secuencia mínima de 3 commits con archivos exactos y mensajes:

**Commit 1 — Corrección R08 de superficie pública**

```
Archivos: routes/public.py
Motivo: Remover derivación y transmisión de authenticated_customer_id desde la ruta pública para satisfacer test R08 de separación de responsabilidades.
Cambio: Borrar 3 secciones (verified_ctx derivación, condición authenticated_customer_id, paso de parámetro al create_appointment). La cadena authenticated_customer_id ya no aparece en routes/public.py.
Dependencias: Ninguna (es el cambio de superficie pública).
Pruebas asociadas: tests/test_identity_services.py::TestRegressions::test_r08_no_public_route_exposes_identity_services — pasa al no encontrar la cadena prohibida en routes/.
```

**Commit 2 — Integración de resolución de identidad**

```
Archivos: services/appointments.py
Motivo: Añadir bloque de resolución de identidad dentro de create_appointment() que verifica is_identity_enabled() y persiste resolved_customer_id en la tabla appointments y el resultado JSON. El parámetro authenticated_customer_id=None usa valor por defecto desde que la ruta pública ya no lo pasa explícitamente.
Cambio: Insertar bloque (~25 líneas) entre validación de cupo y creación de turno; añadir columna customer_id al INSERT y al diccionario de resultado; añadir field identity_resolution opcional cuándo existe.
Dependencias: Commit 1 (routes/public.py) — ya que la ruta pública ya no pasa el parámetro explícitamente, el servicio debe confiar en el None por defecto.
Pruebas asociadas: Validación de que create_appointment() usa authenticated_customer_id=None por defecto; R08 pasa al no tener la cadena en routes/.
```

**Commit 3 — Flujo WhatsApp OTP**

```
Archivos: services/whatsapp/flows.py
Motivo: Añadir authenticated_customer_id=session.get("authenticated_customer_id") a la llamada create_appointment() para compatibilidad con el flujo de verificación OTP por WhatsApp. Este cambio fue documentado en A-11.75 como "menor, validar en aislamiento. No es bloqueante para la publicación actual."
Cambio: Una sola línea añadida después de external_customer_id=session.get("sender_bsuid").
Dependencias: Ninguna obligatoria — es un flujo separado y localizado.
Pruebas asociadas: tests/test_public_otp_endpoints.py — pendientesvalidación PG; no bloqueante para publicación actual.
```

## 4. Condiciones de aprobación

Antes de considerar lista la publicación, verificar todos los puntos:

- [x] **No se pierden los cambios locales** — los 7 archivos modificados siguen en working tree, documentados y protegidos.
- [x] **No se publican secretos ni configuraciones personales** — todos los cambios son de arquitectura de identidad y rutas públicas; sin .env, sin credenciales reales, sin configuraciones privadas.
- [x] **No se incorporan archivos de laboratorio o respaldos** — los 52+ archivos untracked quedan fuera del commit de publicación; su inclusión requeriría autorización explícita aparte.
- [x] **No se publica código incompleto** — el núcleo funcional (Commits 1 y 2) garantiza que R08 y TypeError estén resueltos; el sistema mantiene funcionalidad de reservas anónimas.
- [x] **R08 permanece intacto** — `authenticated_customer_id` removido de `routes/public.py`; el test busca esta cadena y la encuentra ausente en routes/.
- [ ] **La asociación de identidad con reservas conserva su funcionamiento** — **OBSERVACIÓN:** identidad deshabilitada funciona Igual (comportamiento histórico). Identidad habilitada + reserva pública: cambio de diseño intencional — ya no asocia automáticamente (el flujo OTP del wizard continúa operando sin afectación). Este es el compromiso documentado de A-11.80.
- [ ] **Se identifica claramente qué pruebas todavía dependen de GitHub Actions** — 4 de 6 fallos CI originales (C, D, E, F) requieren ejecución en Linux con PostgreSQL; 2/6 validados sin PG (A y B). Estos se ejecutarán en la suite completa de GitHub Actions después del push.

## 5. Publicación prevista

- **Destino:** `feature/customer-identity-schema`
- **Después del push:** GitHub Actions mediante el workflow `.github/workflows/tests.yml` job `test` (Linux, Python 3.12). Se ejecutará la suite completa `tests/` y `tests_pg/`.
- **No se autoriza:**
  - Merge a `main`.
  - Modificación de `main`.
  - Despliegue a producción.

## 6. Entregable definitivo

`docs/audits/A1184_FINAL_PUBLICATION_SCOPE.md`

El informe termina con una única conclusión:

### APTO PARA PUBLICAR EN LA RAMA DE TRABAJO

Con las siguientes observaciones y condiciones:

1. **Cambios críticos validados:** 2 de 6 fallos CI directamente abordados (R08 + TypeError) y verificables sin PostgreSQL.
2. **Cambio de diseño intencional:** A-11.80 elimina `authenticated_customer_id` de la ruta pública para cumplir R08. El compromiso documentado: identidad habilitada + reserva pública ya no asocia automáticamente el cliente; el flujo OTP del wizard no se vio afectado.
3. **Publicación mínima:** Commits 1 y 2 (routes/public.py + services/appointments.py) son suficientes para la publicación. Commit 3 (WhatsApp flows) es opcional.
4. **4 fallos CI pendientes:** Pendientes de validación en GitHub Actions Linux + PostgreSQL (fallos C, D, E, F). No es un bloqueo para la publicación actual si el equipo está de acuerdo con el dictamen "Apto con observaciones".
5. **Sin producción ni main:** Ningún cambio sobre main, ningúndespliegue a producción.

---

## Comandos exactos para la publicación (a ejecutar DESPUÉS de la autorización explícita)

Una vez autorizada la publicación, ejecutar **solo** estos comandos (en este orden, sin modificar ninguno otro):

```bash
# Paso 1: Añadir los archivos exactos del Commit 1
git add routes/public.py

# Paso 2: Commit con mensaje descriptivo
git commit -m "feat: remove authenticated_customer_id flow from public routes (A-11.80 R08 fix)"

# Paso 3: Añadir los archivos del Commit 2
git add services/appointments.py

# Paso 4: Commit con mensaje descriptivo
git commit -m "feat: add identity resolution block to create_appointment() (A-11.80 functional)"

# Paso 5: (Opcional) Añadir WhatsApp flow si se desea
# git add services/whatsapp/flows.py
# git commit -m "feat: add authenticated_customer_id from session to WhatsApp OTP flow (A-11.80/WAPPOT)"

# Paso 6: Push a la rama de trabajo
git push origin feature/customer-identity-schema
```

Después del push, GitHub Actions se activará automáticamente y ejecutará la suite completa en Linux con PostgreSQL.

---

**Resumen final:** El dictamen es **APTO PARA PUBLICAR EN LA RAMA DE TRABAJO** con las observaciones arriba detalladas. Los cambios son reversibles, documentados y confinados al working tree local. No se tocan producción, main ni credenciales.

El siguiente paso es la autorización explícita para ejecutar los comandos de git add y git commit arriba especificados.