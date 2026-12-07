# AWS_TURNOBOT_AGENTS.md — Instrucciones Compartidas para Agentes TurnoBot

## Fuente Canónica

Este es el documento único y autorizado que define las instrucciones AWS para todos los agentes (OpenCode, Codex, Kilo, Antigravity/Gemini). Todas las instancias deben sincronizarse con este archivo.

## Perfil Operativo AWS

### Perfil habitual

- **Nombre**: `turnobot-operator`
- **Identidad**: `arn:aws:iam::528120377808:user/turnobot-agent-operator`
- **Región**: `us-east-2`
- **Uso**: Trabajos normales de TurnoBot, operaciones de agentes, comandos remotos, despliegues.

### Perfil alternativo de solo lectura

- **Nombre**: `turnobot-readonly`
- **Uso**: Auditorías expresamente de solo lectura, inspección, consulta de estado.
- **Restricción**: **NO** utilizar como sustituto cuando se necesiten permisos operativos (SendCommand, ejecución de SSM, modificaciones en producción).

### Validación de identidad

Antes de comenzar cualquier operación AWS, validar la identidad:

```bash
aws sts get-caller-identity --profile turnobot-operator --region us-east-2
```

**Resultado esperado**:
```
{
    "UserId": "AIDAXV5TNOHIP6A6WELBW",
    "Account": "528120377808",
    "Arn": "arn:aws:iam::528120377808:user/turnobot-agent-operator"
}
```

Si la identidad no coincide, **no proceder** con operaciones operativas y diagnosticar la causa antes de cambiar de perfil.

### No cambiar perfiles automáticamente

Ante un error o operación fallida:
1. **No cambiar** automáticamente de perfil (`turnobot-operator` → `turnobot-readonly`).
2. **Identificar primero** la causa del error (permisos insuficientes, recurso no disponible, configuración incorrecta).
3. **Solicitar autorización** si se requieren permisos adicionales para el perfil operativo.
4. **Conservar `turnobot-readonly`** exclusivamente para auditorías de solo lectura verificadas.

### Operaciones permitidas con `turnobot-operator`

Cuando la tarea solicitada lo requiera, los agentes pueden realizar normalmente:

- Conexión remota mediante SSM.
- Ejecución de comandos remotos (`ssm:SendCommand`).
- Inspección y modificación de archivos en el proyecto.
- Cambios de código.
- Operaciones Git y sincronización con GitHub.
- Despliegues solicitados.
- Instalación y actualización de dependencias.
- Administración de servicios systemd.
- Reinicio de `turnobot.service` cuando corresponda.
- Diagnóstico y mantenimiento de PostgreSQL.
- Consultas y mantenimiento ordinario de datos.
- Lectura, creación y escritura de backups S3.
- Inspección y administración operativa de CloudWatch.
- Diagnóstico de disco, red, procesos y recursos de EC2.

**No pedir autorización para cada comando individual** que forme parte de una tarea solicitada.

### Operaciones que sí requieren autorización explícita

Las siguientes operaciones deben tener autorización explícita del usuario antes de ejecutarse:

- Eliminar bases de datos o tablas.
- Borrar datos de producción de forma irreversible.
- Eliminar backups o versiones históricas.
- Destruir buckets o recursos AWS.
- Terminar instancias EC2.
- Modificar políticas IAM, roles o credenciales fuera de una autorización específica.
- Modificar reglas críticas de red y seguridad.
- Ejecutar operaciones destructivas o irreversibles.

**La protección de estas operaciones no debe bloquear diagnósticos ni tareas normales.**

### Restricciones artificiales a eliminar

Buscar y corregir reglas que:

- Obligan a utilizar exclusivamente `turnobot-readonly`.
- Prohíben todas las sesiones SSM.
- Prohíben `SendCommand` o `ssm:SendCommand`.
- Prohíben las operaciones de escritura en AWS.
- Prohíben los despliegues a producción.
- Exigen autorización para cualquier cambio ordinario.
- Impiden administrar TurnoBot aunque el perfil operativo (`turnobot-operator`) tenga permisos.

**Importante:** conservar restricciones ajenas a este flujo AWS y las protecciones reales contra operaciones destructivas.

## Instalación y Distribución Compartida

### Fuente canónica única

- `AWS_TURNOBOT_AGENTS.md` es la única fuente canónica.
- Todos los agentes deben sincronizarse con esta versión.
- No duplicar contenido entre múltiples archivos de configuración.

### Distribución a los cuatro agentes

Las nuevas reglas deben distribuirse a:

1. **OpenCode**: `~/.config/opencode/AGENTS.md` (o crear si no existe)
2. **Codex**: `~/.codex/AGENTS.md` (o crear si no existe)
3. **Kilo**: `~/.config/kilo/AGENTS.md` (o crear si no existe)
4. **Antigravity/Gemini**: `~/.gemini/AGENTS.md` (o crear si no existe)

### Pasos de instalación compartida

1. Utilizar `AWS_TURNOBOT_AGENTS.md` como única fuente canónica.
2. Distribuir las nuevas reglas a los cuatro agentes.
3. Actualizar el bloque delimitado por los marcadores existentes en cada agente.
4. Evitar duplicar instrucciones en ejecuciones repetidas.
5. Generar una copia de seguridad de los archivos existentes antes de modificar.
6. Preservar las demás instrucciones propias de cada agente.
7. Actualizar también el `AGENTS.md` del proyecto (`C:\Proyectos\turnobot\AGENTS.md`).

### Ejecutar el instalador

Después de validar los cambios, ejecutar el instalador compartido para aplicar las reglas actualizadas. El instalador debe verificar que:

- Los cuatro agentes tienen las nuevas instrucciones.
- Todos utilizan `turnobot-operator` como perfil AWS habitual.
- Ninguno conserva la regla anterior que obliga a utilizar `turnobot-readonly`.
- Ninguno tiene prohibiciones generales de SSM, SendCommand o despliegues.
- Las reglas destructivas continúan protegidas.
- El instalador puede ejecutarse nuevamente sin duplicar contenido.

**Comando de verificación**:

```bash
aws sts get-caller-identity --profile turnobot-operator --region us-east-2
```

**Resultado esperado**: `arn:aws:iam::528120377808:user/turnobot-agent-operator`

**No imprimir** archivos de credenciales ni secretos en respuestas, logs o commits.

## Historial de Cambios

| Fecha | Cambio | Autor |
|---|---|---|
| 2026-12-07 | Migración de perfil `turnobot-readonly` → `turnobot-operator` para operaciones agente | OpenCode |

## Verificación Rápida

Para verificar que la configuración está correcta, ejecutar:

```bash
aws sts get-caller-identity --profile turnobot-operator --region us-east-2
```

Si el resultado es `arn:aws:iam::528120377808:user/turnobot-agent-operator`, la configuración es correcta y los agentes pueden proceder con operaciones operativas utilizando `turnobot-operator`.

Si se utiliza `turnobot-readonly` y se intentan operaciones que requieren permisos completos (SendCommand, modificaciones en producción), la operación fallará con `AccessDeniedException`. En ese caso, **cambiar al perfil `turnobot-operator`** y volver a ejecutar.

---

**Esta es la versión 1.0 de AWS_TURNOBOT_AGENTS.md.** Las actualizaciones futuras deben incrementar el número de versión y registrar los cambios en la tabla de historial.