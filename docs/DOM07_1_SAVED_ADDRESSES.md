# DOM-07.1: domicilios frecuentes

La función está desactivada por defecto y se activa por comercio en el panel de Domicilio. La activación requiere Domicilio operativo, identidad de clientes habilitada y `DOMICILIO_LOCATION_KEY` configurada.

El cliente verificado puede guardar con consentimiento explícito, listar, editar, eliminar y elegir un predeterminado. Los registros se aíslan por `business_id` y `customer_id`. El domicilio se cifra con AES-GCM y datos asociados de comercio y cliente. El formulario ofrece seleccionar uno guardado o ingresar otro sin guardarlo. La selección copia la ubicación al formulario seguro; la cotización y la reserva usan el motor de Domicilio y recalculan cobertura y tarifa en el servidor. La reserva histórica conserva su propia instantánea, independiente del registro guardado.

Las rutas privadas usan la sesión verificada y CSRF del cliente. Los textos de ubicación no se incorporan al chat IA ni se escriben en logs de esta función. La prueba del formulario manual sin guardar sigue disponible. Las pruebas HTTP cubren autenticación, CSRF, consentimiento, CRUD, predeterminado, aislamiento entre comercios y desactivación en SQLite/PostgreSQL. Playwright verifica el selector y el consentimiento en 390 y 1440 px.

## Validación local de cierre (2027-01-01)

Rama `main`, HEAD `9270128eaaa0ca1e362be540cf2ae7eec8ec4539`; la validación incluye cambios locales sin commit.

- Playwright SQLite: `tests/visual/test_domicilio_browser.py::test_saved_address_otp_to_booking_sqlite_playwright[sqlite]` — 1 passed, 0 failed, 0 skipped, código 0. Usa OTP verificado por las rutas reales con entrega simulada desde el helper; Playwright cubre guardado con consentimiento, selección en una reserva nueva, recálculo de tarifa, confirmación y persistencia cifrada. El proveedor IA simulado no recibió llamadas.
- OTP incorrecto y vencido: `tests/test_identity_verification_flow.py::test_b_wrong_code_increments_attempts_and_locks` y `::test_c_expired_and_cross_tenant_rejected` — 2 passed, 0 failed, 0 skipped, código 0, SQLite.
- PostgreSQL descartable: `tests_pg/test_dom07_saved_addresses_live.py` y `tests/test_dom07_saved_addresses_http.py::test_customer_saved_address_lifecycle[postgresql]` — 2 passed, 0 failed, 0 skipped, código 0. Se verificaron `data_directory`, puerto y PID contra `postmaster.pid`; el clúster exclusivo de la ejecución se detuvo y sus archivos se eliminaron.

Estas son pruebas focales locales. No se ejecutó la suite general ni existe una validación integral nueva en GitHub Actions para los cambios locales. La prueba Playwright reutiliza el helper de OTP para la autenticación; no automatiza la entrada del código en la pantalla del navegador. El chat libre habitual conserva las limitaciones de privacidad descritas en `docs/DOM05_PRIVACY.md`.
