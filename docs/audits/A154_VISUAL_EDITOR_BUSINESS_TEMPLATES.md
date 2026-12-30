# A-15.4 — Editor visual y plantillas por rubro

## Alcance y arquitectura

El centro de gestión y la delegación A-15.3 enlazan al mismo editor visual por comercio. El editor conserva el servicio de identidad visual existente, sus validaciones de colores, contraste, tipografía, medios y bloqueos. La delegación sigue siendo temporal y queda limitada al comercio de la sesión de plataforma. Las rutas de la biblioteca global de plantillas requieren sesión de plataforma sin delegación.

Un borrador guarda identidad visual y presentación pública en `business_visual_drafts`. La vista previa renderiza la landing actual en un iframe sin scripts, sin caché y bajo autorización. El guardado no escribe la identidad pública. Publicar usa una transacción por comercio: valida de nuevo el borrador, comprueba bloqueos, actualiza la identidad visual y la presentación, registra una versión y la acción de auditoría y elimina el borrador. Un fallo revierte el conjunto. Restaurar una versión crea un borrador que requiere publicación explícita. Los archivos locales aún referenciados por borradores o versiones no se eliminan al reemplazar la imagen vigente.

`business_templates` ofrece ocho rubros y valores iniciales editables. La plantilla guarda apariencia, textos genéricos, servicios y recursos sugeridos, horarios y reglas compatibles. La captura desde un comercio conserva únicamente campos permitidos: usa la paleta genérica del preset, elimina medios, contacto, nombre e identidad comercial y anonimiza los nombres de servicios y recursos. No copia clientes, reservas, credenciales, sesiones, integraciones ni información financiera. Las plantillas con nombre repetido en el mismo rubro se rechazan con un mensaje seguro; otros errores de persistencia se propagan. La aplicación permite elegir componentes, exige confirmación, toma un bloqueo por comercio, conserva elementos existentes por defecto, registra una clave de idempotencia y auditoría y revierte todo ante error. Apariencia y textos propuestos se guardan como borrador; su publicación es separada. Servicios y recursos se agregan sin borrar los existentes.

La migración SQLite `048_visual_editor_templates.sql` y la PostgreSQL `026_visual_editor_templates.sql` crean las cinco tablas nuevas con claves y restricciones. Sus números siguen a A-15.5 (`047` y `025`), que debe integrarse antes de publicar este PR. No hay cambio de datos existentes ni de permisos del propietario. La configuración de un comercio inactivo se permite únicamente dentro de la delegación válida para ese mismo comercio; la página pública permanece inaccesible.

## Seguridad y aceptación

- Todas las operaciones de escritura requieren sesión platform, token CSRF y Origin propio cuando existe.
- Los endpoints delegados verifican el comercio de la sesión en cada petición. No habilitan rutas de clientes, reservas, finanzas, credenciales ni integraciones.
- Los medios locales deben pertenecer al comercio destino. La carga y validación de archivos sigue en el panel visual existente.
- Los bloqueos visuales se comprueban en publicación y el override explícito registra los campos afectados.
- La comparación precede a la aplicación y la confirmación se valida en el servidor. La clave única por comercio evita doble aplicación.
- La vista previa, la restauración y la aplicación de plantilla no publican cambios por sí solas.
- La landing refleja únicamente versiones publicadas; el borrador es privado.

## Validación y límites

Pruebas focales: `tests/test_visual_workspace.py` en SQLite y PostgreSQL local descartable, `tests/visual/test_visual_workspace_browser.py` en Chromium con axe y anchos 320, 375, 390, 768 y 1440 px. Además se ejecutan regresiones de A-15.1, A-15.2 y A-15.3, Ruff, formato, MyPy, `node --check` y `git diff --check`. La suite completa corresponde a CI.

Los horarios, servicios, recursos y reglas de una plantilla son sugerencias que el superadministrador debe revisar con el comercio. No se copian precios ni se activan integraciones. Una plantilla no publica automáticamente el comercio ni sustituye la aceptación y validación operativa de A-15.2.
