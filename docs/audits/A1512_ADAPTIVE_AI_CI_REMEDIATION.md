# A-15.12 — Remediación del PR #92

Referencia: [CI 52054299725](https://github.com/sergiosebastianalvarez2020/turnobot/actions/runs/52054299725),
SHA `149f0204384787cb60fb8e361a3177ccd1d10e5a`.
El grupo general informó 25 fallos, 3127 aprobadas y 9 omitidas; visuales y las
pruebas PostgreSQL de ese run aprobaron. Son resultados de jobs distintos, no se suman.

## Causas y correcciones

| Archivo | Fallos CI | Causa y corrección |
| --- | ---: | --- |
| `test_ai_model.py` | 1 | Expectativa anterior `gemini-2.5-flash`. Se comprueba Flash-Lite, la transición del default obsoleto y el override personalizado. Se restaura también el módulo después de modificar el entorno para evitar dependencia del orden. |
| `test_chat_recovery.py` | 1 | El mock declaraba texto con partes vacías, incompatible con la validación. Se utiliza una respuesta real del SDK con partes de texto, manteniendo todas las aserciones de historial y cookie. |
| `test_ai_tools_integration.py` | 2 | Respuestas vacías pasan ahora al contrato de contingencia del router. Se exige ese mensaje exacto, un solo intento y una muestra fallida; nunca se acredita HTTP 200 vacío. |
| `test_ai_openai_compatible.py` | 4 | Dos wrappers HTTP omitían headers opcionales y dos respuestas opacas `MagicMock` no tenían protocolo válido. El adaptador tolera la ausencia de metadata y preserva Retry-After cuando existe; los mocks positivos usan respuestas reales del SDK. Se mantiene una prueba negativa para rechazar el mock opaco, con credenciales resueltas correctamente. |
| `test_conversation_flow.py` | 4 | El fixture sustituía el backend por PostgreSQL pero dejaba las conexiones importadas del router apuntando a SQLite. Se enlazan todos sus seams a la base y backend del caso. Se verifica que el router siga habilitado, que cada llamada tenga su muestra y que pertenezca al comercio correcto. |
| `test_observability.py` | 13 | Estado persistente compartido entre casos y validación incorrecta de la falta del token de gestión. Cada caso recibe SQLite real aislado. Los mocks de mutaciones autorizadas incluyen token; los casos de token ausente mantienen el rechazo local. |

La validación del router estaba clasificando la ausencia de `management_token`
como protocolo inválido antes de que el ejecutor pudiera devolver el rechazo de
autorización existente. Sólo para cancelación/reprogramación se difiere ese campo
al ejecutor local. El esquema que recibe el proveedor sigue exigiéndolo y las
funciones de negocio siguen rechazando una mutación sin token.

Las regresiones recorren el ejecutor real y comprueban que ninguna función de
mutación se invoca sin token, que no hay segunda llamada de IA y que no se
penaliza al proveedor ni se encola una alerta por ese rechazo legítimo. La ausencia
de otros argumentos obligatorios sigue siendo protocolo inválido y no llega al
ejecutor. No se desactiva el router ni se relajan credenciales, OTP o idempotencia.

El aislamiento se comprueba con dos casos que usan exactamente el mismo alcance:
cada uno empieza vacío, abre un circuito real con tres fallos y lo vuelve a leer
mediante otra conexión. La persistencia dentro del caso se conserva; el estado
no pasa al caso siguiente.

## Validación focal

Los seis archivos se ejecutan juntos, incluyendo sus variantes SQLite/PostgreSQL.
Resultado: **185 aprobadas, 0 fallidas, 0 omitidas** en 275,93 segundos.
Para PostgreSQL se creó un cluster local descartable en loopback y puerto propio,
sin modificar el servicio existente ni ninguna credencial o base real. El harness
mantiene bases por caso y aplica las migraciones actuales. Proveedores y SMTP son
simulados; no se realizan llamadas ni notificaciones reales.

Comando focal:

```text
python -m pytest tests/test_ai_model.py tests/test_chat_recovery.py tests/test_ai_tools_integration.py tests/test_ai_openai_compatible.py tests/test_conversation_flow.py tests/test_observability.py -v --no-cov --tb=short
```

En una ejecución independiente, `test_ai_adaptive.py`,
`test_adaptive_ai_runtime.py`, `test_ai_monitoring.py` y
`tests_pg/test_ai_adaptive_live.py`: **61 aprobadas**, incluidas las tres pruebas
PostgreSQL reales. Cubren scoring, deadline compartido de 30 segundos, cuotas,
HALF_OPEN concurrente, alertas limitadas a IMPORTANTE/CRITICO/RECUPERACION y
preservación de la clave de idempotencia entre proveedores.

Ruff check y formato de los 342 archivos Python versionados: aprobados. MyPy:
100 archivos explícitos, incluyendo los seis de CI y ambos módulos productivos
modificados. `git diff --check`: aprobado. No se modificó JavaScript.

La suite integral no se ejecuta localmente y su resultado posterior al push
queda pendiente de CI Linux. No hay migraciones nuevas, cambios AWS/producción,
merge ni deploy. Se termina después del push, sin esperar CI o SonarCloud.
