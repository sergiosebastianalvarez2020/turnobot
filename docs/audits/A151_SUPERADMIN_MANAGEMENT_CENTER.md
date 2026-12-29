# A-15.1 — Centro de gestión y ficha del comercio

Base de implementación: `8361e26e5a7a89b2047fde3af1919c56873e1b72` de origin/main. Se contrastaron las referencias de A-15.0 con las rutas, servicios y esquema vigentes. La ficha y las acciones de alta, aprobación, activación, suspensión, reinvitación e identidad visual ya existían. Los módulos comerciales, financieros y de soporte de esa auditoría se consideran alcance futuro. El trabajo del piloto A-16 conserva su propia rama.

## Criterios de aceptación

| Función | Criterio |
|---|---|
| Indicadores | Cada comercio cuenta en un único estado. Pendiente de aprobación tiene prioridad sobre activo/inactivo. Configuración incompleta puede coincidir con cualquier estado. Se cuentan invitaciones individuales vigentes, sin uso y sin revocación. Los totales se mantienen al filtrar el listado. |
| Directorio | Búsqueda por nombre o slug, filtros de estado y configuración, selección de orden y 20 registros por página. Búsqueda literal y valores de orden permitidos. |
| Configuración | Tres requisitos calculados con datos guardados: nombre, rubro y zona horaria; al menos un servicio activo; al menos un día abierto con un intervalo válido. Recursos e identidad visual se muestran como información adicional. |
| Ficha | Responsable, administradores, estados de invitaciones, servicios, horarios, recursos, tema y bloqueos, enlace público y QR local. La página pública se puede abrir desde la ficha cuando el comercio está activo y aprobado. |
| Actividad y auditoría | Cantidad de turnos registrados y fecha de la última reserva. Últimas 20 acciones de plataforma para el comercio, con detalle visual y campos bloqueados modificados, sin mostrar información de clientes. |
| Acceso | Las páginas requieren sesión de plataforma. Los POST existentes validan CSRF y usan el comercio de la ruta. La ficha consulta por ese mismo ID. La activación y el reenvío de invitaciones requieren aprobación previa. No se presentan hashes, tokens de invitación ni contraseñas. |
| Navegación | Comercios y operaciones de plataforma agrupan los accesos disponibles. Se reutilizan los formularios operativos y el editor visual autorizado. |

El centro usa las tablas actuales, sin cambios de esquema. Los indicadores cuentan el estado persistido al cargar la página. La ficha limita el historial a 20 acciones y las invitaciones a las 30 más recientes. El historial refleja auditoría de plataforma disponible, y no reconstruye operaciones históricas ausentes. No se agregan funciones de gestión financiera ni permisos de edición de tenant.

## Validación focal

- `tests/test_superadmin_management.py`: datos reales, búsqueda, filtros, paginación, permisos, CSRF y manipulación de ID en SQLite y PostgreSQL descartable.
- `tests/test_superadmin_visual_identity.py`: regresiones del editor y registro de cambios sobre opciones bloqueadas.
- `tests/visual/test_superadmin_management_browser.py`: inicio de sesión, filtros, ficha, QR y acceso al editor en Chrome a 375 y 1440 px, con axe WCAG 2.1 AA en listado y ficha.
- Ruff y formato sobre Python, MyPy sobre los archivos modificados y `git diff --check`.
