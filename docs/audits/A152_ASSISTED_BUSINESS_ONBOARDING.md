# A-15.2 — Alta y configuración asistida de comercios

## Base y alcance

- Base: `origin/main` `ec975b05fd413de01367ef849026878be0b3d9f0`, con A-15.1 y PR #103 integrados.
- CI posterior al merge: [run 52459339411](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/52459339411), aprobado; SonarCloud Code Analysis aprobado para el mismo SHA.
- Se conserva el formulario anterior de solicitud y aprobación por compatibilidad. El acceso principal desde el centro de gestión usa el asistente.
- No se añaden impersonación, suscripciones, cobros ni conexiones de Calendar/WhatsApp en nombre del responsable.

## Arquitectura

El asistente vive en `/superadmin/negocios/nuevo` y `/superadmin/negocios/<id>/configurar`. Todas las rutas usan sesión platform, CSRF y el `business_id` de la URL se verifica contra la base. Las escrituras serializan por comercio, usan una transacción y registran auditoría en el mismo commit. La creación del comercio, owner inactivo, datos comerciales, clave de idempotencia y auditoría también forman una sola transacción. El slug y el email del owner siguen protegidos por las restricciones únicas existentes; una repetición con la misma clave devuelve el mismo borrador. Los errores de integridad ajenos a unicidad se propagan.

La tabla `business_onboarding` conserva modalidad, paso, preferencia de invitación y datos comerciales que no existían en `business_settings`. Se agregan `migrations/045_assisted_business_onboarding.sql` y `migrations_pg/023_assisted_business_onboarding.sql`, aditivas y compatibles con negocios existentes. La columna `services.description` agrega descripción sin cambiar servicios previos. Los comercios previos no reciben cambios de estado ni horarios al aplicar las migraciones. El directorio y la ficha muestran acceso para retomar, con progreso derivado de servicios, horarios y datos reales. El asistente nuevo cierra los horarios heredados de la provisión clásica dentro de la transacción inicial; así el owner de autogestión debe abrirlos explícitamente.

La edición visual reutiliza el editor de plataforma, su vista previa, validación de contraste, multimedia y auditoría de overrides de campos bloqueados. Los servicios, recursos y horarios se gestionan con formularios limitados al comercio; las bajas de elementos referenciados se convierten en desactivaciones para preservar turnos y relaciones de Calendar. La validación de horarios reutiliza la validación de lote existente. El paso 5 expone la duración base y el intervalo entre turnos. El paso 6 permite asignar a un comercio existente un owner nuevo inactivo e invitarlo, sin cambiar el estado operativo del comercio ni vincular implícitamente una cuenta existente. Las políticas de anticipación y cancelación del producto siguen siendo las existentes, ya que no hay configuración por comercio para esos parámetros.

La publicación es una operación separada que requiere casilla de confirmación. Para configuración asistida exige datos comerciales, servicio activo y al menos un día abierto revisado. Para autogestión permite publicar la página con servicio y agenda cerrados; el responsable acepta su invitación y completa la operación antes de poder recibir reservas. La invitación se almacena con token hasheado en el mismo commit que la publicación, y el correo se intenta enviar después. Si el envío falla, la ficha lo informa y permite regenerar el enlace; no se muestra el token ni se finge entrega. El responsable acepta personalmente términos y permisos en el flujo existente de invitación.

## Criterios de aceptación

1. Un comercio nuevo queda `pending=TRUE`, `active=FALSE`, sin horarios abiertos ni reservas públicas.
2. Dos POST con la misma clave producen un solo comercio y una sola acción de auditoría, incluso concurrentes.
3. Los siete pasos permiten avanzar, retroceder y guardar el paso para continuar. La ficha y el directorio enlazan el progreso.
4. Las operaciones sobre un servicio o recurso ajeno se rechazan sin modificarlo; los cambios propios quedan auditados.
5. La publicación asistida rechaza requisitos incompletos; la publicación autogestionada deja cerrada la capacidad de reservar hasta que el responsable configure servicio y agenda.
6. No se genera ni expone contraseña. La invitación se envía tras el commit y puede posponerse.
7. El asistente es usable en 320, 375, 390, 768 y 1440 px, sin scroll horizontal, con comprobación axe y protección desde la carga inicial.

## Validación local

Ejecutar con un PostgreSQL **local descartable** y `TURNOBOT_PG_URL` apuntando a su base administrativa. Las pruebas crean y eliminan sus propias bases de prueba. En Windows, establecer `PYTHON_DOTENV_DISABLED=1` y `--basetemp` dentro de `out/` para no leer el `.env` de otro checkout ni usar la carpeta temporal protegida.

```powershell
python -m pytest tests/test_business_onboarding.py tests/test_superadmin_management.py tests/test_application_factory.py tests/test_standalone_create_app.py tests/test_migration_window.py tests_pg/test_schema_live.py -q --tb=short --no-cov --basetemp out/pytest-a152
python -m pytest tests/visual/ -q --tb=short --no-cov -m no_pg --basetemp out/pytest-a152-visual
python -m ruff check .
python -m ruff format --check database routes services tests tests_pg scripts app.py
python -m mypy
node --check static/superadmin_onboarding.js
git diff --check
```

La suite general completa queda delegada a GitHub Actions en Linux. Las pruebas locales no demuestran entrega SMTP real ni aceptación del owner con un proveedor de correo; esos efectos dependen de infraestructura y consentimiento reales.

En esta rama se ejecutó la batería focal de onboarding, gestión, contratos de rutas, migraciones y esquema: **67 aprobadas y 4 subpruebas aprobadas**, sin fallos. La suite visual local completa registró 46 aprobadas y seis variantes PostgreSQL omitidas por el entorno visual. La prueba nueva de onboarding pasó en los cinco anchos después de esperar la carga efectiva del CSS para la comprobación axe. La batería funcional combinada con identidad persistente registró 150 aprobadas y un error de agotamiento del pool PostgreSQL en Windows; el único caso afectado pasó al repetirse aislado. Ruff, formato, MyPy (124 archivos configurados), JavaScript y `git diff --check` aprobaron. La suite integral de producto se ejecutará en CI.

## A-15.2.1 — Ajuste de CI visual

El job visual del run 52529317754 detectó una carrera en la navegación final: `wait_until="commit"` vuelve antes de que exista `document.documentElement`, mientras la aserción de ancho lee `scrollWidth`. La prueba ahora espera `domcontentloaded` y el título del asistente antes de medir. Conserva el control de ancho y axe en los cinco anchos, y avanza por los pasos 2, 3 y 4 mediante botones reales.

El error de pool PostgreSQL observado localmente ocurrió en el primer `getconn()` del fixture de un test tardío de identidad, antes de ejecutar ese caso. El fixture crea un pool propio y lo cierra; el caso pasó aislado. La evidencia no demuestra una fuga ni permite descartar interferencia temporal entre ejecuciones concurrentes. Queda como riesgo de validación en Windows; si reaparece en CI, se deben registrar estadísticas del pool y conexiones activas en ese mismo run.

## A-15.2.1 — Remediación de SonarCloud

Se atendieron las anotaciones originales del PR #104. Las complejidades informadas por SonarCloud antes del cambio eran 16, 26, 20, 17 y 22 en `business_onboarding.py`, 18 en `database.py` y 32 en la ruta de guardado. Se extrajeron la creación transaccional del borrador, lectura/creación del responsable, operaciones de servicios y recursos, validación de duración e intervalo, elegibilidad e invitación de publicación, y procesamiento de cada paso del formulario. La complejidad posterior queda pendiente de medición por SonarCloud; no se declara un número local equivalente sin el analizador. También se resolvieron el acceso nullable, la captura redundante, los literales repetidos y las aserciones compuestas señaladas.

Validación local: 50 pruebas de onboarding, migraciones y esquema en SQLite/PostgreSQL; 109 pruebas secuenciales de onboarding e identidad persistente; 37 pruebas focales de onboarding con cobertura combinada de `services.business_onboarding` y `routes.superadmin_onboarding` del **90 %** (422 sentencias, 41 no cubiertas). Esta cifra es cobertura local de esos dos módulos, no el porcentaje de código nuevo que calculará SonarCloud para el PR. Playwright pasó en 320, 375, 390, 768 y 1440 px con axe y control de desbordamiento.

El agotamiento del pool no se reprodujo en la batería secuencial: 109 pruebas aprobaron y PostgreSQL mostró una sola conexión cliente activa antes y después (la consulta de observación). El error previo ocurrió en la primera adquisición de un fixture tardío durante una ejecución local combinada. No hay evidencia de fuga confirmada; una interferencia temporal tampoco queda demostrada. Si reaparece, registrar métricas del pool y conexiones activas en el mismo run antes de modificar tamaños o timeouts.
