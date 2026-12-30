# S-05 — Revisión de CSRF

## Alcance y resultado

Se revisó el mapa de rutas de la aplicación y sus controles para operaciones
que modifican datos. La línea señalada de `application/__init__.py` crea la
instancia Flask. La protección de formularios se aplica en los manejadores,
según el tipo de credencial utilizado. El hallazgo sobre la ausencia de un
middleware CSRF global requiere revisión contextual en SonarCloud.

La revisión detectó una excepción real en los formularios HTML públicos de
gestión de turnos. Las acciones de cancelación, reprogramación y canje ahora
exigen el token de sesión antes de ejecutar cambios. Se rechazan tokens
ausentes, incorrectos y no ASCII. Las pruebas comprueban también que un
rechazo deja el turno intacto.

## Controles revisados

| Superficie | Control |
| --- | --- |
| Superadmin, cobros, suscripciones y suspensión | Los manejadores de escritura validan token de sesión y, donde corresponde, origen. Las pruebas financieras ejercitan solicitudes con origen ajeno. |
| Gestión delegada | El control de delegación restringe rutas y métodos; las operaciones de formulario requieren CSRF. |
| Portal comercial | Validación del token y origen en las escrituras; se aplican permisos del portal. |
| Identidad de clientes | Se valida la credencial de escritura vinculada a la cookie y al servidor, junto con el origen. |
| Reservas web | Los formularios del asistente y las solicitudes OTP validan el token de sesión. Los formularios de gestión también lo validan. |
| API pública | Los manejadores JSON leen el cuerpo JSON y aplican sus controles de autenticación o credenciales de gestión cuando corresponden. Se conserva el contrato de API. |
| WhatsApp y OAuth | Los webhooks verifican la firma del proveedor. El flujo OAuth verifica y consume su estado. |

La revisión incluye métodos de escritura y rutas con GET/POST compartidos.
Las rutas GET revisadas sirven consultas o pantallas; los cambios de negocio
se ejecutan en los manejadores de escritura. Los cambios de sesión asociados
al flujo de autenticación conservan sus controles específicos.

No se añadieron exclusiones de análisis ni cambios de reglas. Una protección
global indiscriminada afectaría a clientes JSON y webhooks con credenciales
propias. La revisión manual del hallazgo debe considerar los controles de cada
ruta y las pruebas de regresión.

## Evidencia de validación

- Regresión SQLite y servicios relacionados con PostgreSQL descartable
  PostgreSQL 16, junto con pruebas específicas de identidad, cobros y dominios.
  La ejecución amplia terminó con 410 pruebas aprobadas y una advertencia
  de cierre de un hilo de Waitress en Windows.
- Se validaron rollback de migración y auditoría, idempotencia de cobros y
  suspensión, restricciones de identidad y consultas SQL contra PostgreSQL
  real descartable. El adaptador SQL conserva los signos de interrogación
  dentro de literales y comentarios.
- Playwright de recuperación de contraseña, avisos financieros y panel
  superadmin aprobado. Ruff, formato de los archivos Python, MyPy y
  `git diff --check` aprobados.
- La comprobación de formato Python abarca los archivos versionados y nuevos.
  El formato indiscriminado del repositorio también intenta procesar bloques
  Markdown históricos con formato previo y un archivo que no es UTF-8.

### Estimación de cobertura

La métrica pública de main al iniciar la revisión indicaba 22.438 líneas
cubribles de código nuevo, 2.538 sin cubrir y 88,69% de cobertura. Se
contrastaron las líneas ejecutadas localmente por las nuevas pruebas con
las líneas sin cobertura publicadas por SonarCloud, alineando las líneas
modificadas con la base Git. La medición identificó 313 líneas previamente
sin cubrir que las pruebas ejecutan. Sobre esa base fija, la proyección es
aproximadamente 90,08%. La cifra del análisis de la rama puede variar por
la definición de código nuevo, las líneas modificadas y el entorno de CI.
