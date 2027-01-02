# DOM-07.3 — Listas de preparación

La lista de preparación es opcional por comercio y está desactivada por defecto. Solo se puede activar cuando Domicilio está autorizado y habilitado. Cada instrucción pertenece a un servicio domiciliario del mismo comercio; las lecturas y escrituras se filtran por `business_id`.

Los owner/admin pueden agregar, editar, ordenar y eliminar instrucciones desde el panel Domicilio. El cliente ve la lista al reservar y en el historial autenticado de su cuenta. Las casillas solo ayudan a marcar tareas localmente: no se envían ni bloquean la reserva.

La preferencia `include_in_notices` también está desactivada por defecto. Cuando el comercio la activa, las instrucciones estáticas configuradas se agregan a avisos de visita ya existentes (correo encolado y WhatsApp manual), sujeto a las preferencias/canales actuales. No se crea ningún aviso adicional. El contenido del aviso no recibe la dirección, referencias ni coordenadas de la reserva.

Las migraciones son aditivas: SQLite `060_domicilio_preparation_lists.sql`, PostgreSQL `039_domicilio_preparation_lists.sql`. No se modificaron migraciones anteriores.

Limitación: el comercio controla el texto de las instrucciones y debe evitar incluir datos personales en ellas. La función no persiste las casillas marcadas por el cliente; la lista se vuelve a mostrar en la cuenta.

## Validación DOM-07.3

- SQLite + Playwright: `python -m pytest tests/test_domicilio_preparation.py tests/visual/test_dom073_preparation_browser.py -q --tb=short -p no:cacheprovider` — 7 passed, código 0. Playwright cubrió la página real de reserva en 1440×900 y 390×844.
- PostgreSQL descartable: `tests_pg/test_dom073_live.py` — 2 passed, código 0. La migración 039 quedó idempotente y las pruebas verificaron CRUD, orden, aislamiento y preferencia de avisos. El clúster estuvo bajo `%TEMP%`; se comprobó por psycopg el `data_directory` y puerto asignado, y se detuvo con `pg_ctl` al terminar.
- Ruff, formato, MyPy y `git diff --check`: verificados localmente; no representa una ejecución integral de CI.
