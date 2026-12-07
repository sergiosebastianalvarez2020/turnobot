# Plan de Habilitación de AWS Systems Manager para TurnoBot

## Propósito
Habilitar AWS Systems Manager Session Manager para la instancia EC2 de TurnoBot (`i-008fce10e17156007`) concediendo al usuario IAM `turnobot-agent-readonly` los permisos mínimos necesarios, sin otorgar AdministratorAccess ni permisos generales de ejecución remota.

## Estado Actual de la Instancia

| Componente | Valor |
|---|---|
| **Account ID** | 528120377808 |
| **Región** | us-east-2 |
| **Instance ID** | i-008fce10e17156007 |
| **Instance Role** | instanceRole (tiene AmazonSSMManagedInstanceCore) |
| **Usuario IAM objetivo** | turnobot-agent-readonly |

## Política IAM a Aplicar

**Archivo de política:** `ssm_permission_policy.json`

La siguiente política JSON debe attacharse al usuario `turnobot-agent-readonly`. **No modificar** ni conceder permisos adicionales.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SSMDescribeInstanceInformation",
      "Effect": "Allow",
      "Action": [
        "ssm:DescribeInstanceInformation"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:instance/*"
    },
    {
      "Sid": "SSMDescribeSessions",
      "Effect": "Allow",
      "Action": [
        "ssm:DescribeSessions"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:session/*"
    },
    {
      "Sid": "SSMGetConnectionStatus",
      "Effect": "Allow",
      "Action": [
        "ssm:GetConnectionStatus"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:instance/*"
    },
    {
      "Sid": "SSMStartSessionOwnInstance",
      "Effect": "Allow",
      "Action": [
        "ssm:StartSession"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:session/${aws:username}"
    },
    {
      "Sid": "SSMStartSessionSSMDocument",
      "Effect": "Allow",
      "Action": [
        "ssm:StartSession"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:document/AWS-StartInteractiveSession"
    },
    {
      "Sid": "SSMTerminateResumeSessionOwn",
      "Effect": "Allow",
      "Action": [
        "ssm:TerminateSession",
        "ssm:ResumeSession"
      ],
      "Resource": "arn:aws:ssm:us-east-2:528120377808:session/${aws:username}"
    },
    {
      "Sid": "SSMMessagesOpenDataChannel",
      "Effect": "Allow",
      "Action": [
        "ssmmessages:OpenDataChannel"
      ],
      "Resource": "arn:aws:ssmmessages:us-east-2:528120377808:channel/*"
    }
  ]
}
```

## Pasos Exactos para el Administrador IAM

Un administrador con permisos `iam:AttachUserPolicy` o `iam:PutUserPolicy` debe ejecutar **uno** de los siguientes comandes (solo lectura, sin modificar recursos hasta la ejecución):

### Opción 1 — Adjuntar política IAM gestionada (recomendado)

```bash
aws iam attach-user-policy \
    --user-name turnobot-agent-readonly \
    --policy-arn arn:aws:iam::528120377808:policy/SSMTurnoBotSessionManager \
    --region us-east-2
```

*O crear la política gestionada con el JSON guardado en `ssm_permission_policy.json`.*

### Opción 2 — Adjuntar política inline

```bash
aws iam put-user-policy \
    --user-name turnobot-agent-readonly \
    --policy-name SSMTurnoBotSessionManager \
    --policy-document file://ssm_permission_policy.json \
    --region us-east-2
```

## Qué Permisos se Otorgan (y qué NO)

| Acción | Efecto | Restricción |
|---|---|---|
| `ssm:DescribeInstanceInformation` | ✅ Allow | Recursos: `arn:aws:ssm:us-east-2:528120377808:instance/*` |
| `ssm:DescribeSessions` | ✅ Allow | Recursos: `arn:aws:ssm:us-east-2:528120377808:session/*` |
| `ssm:GetConnectionStatus` | ✅ Allow | Recursos: `arn:aws:ssm:us-east-2:528120377808:instance/*` |
| `ssm:StartSession` | ✅ Allow | Recursos: sesión propia (`${aws:username}`) + documento `AWS-StartInteractiveSession` |
| `ssm:TerminateSession` | ✅ Allow | Recursos: sesión propia (`${aws:username}`) |
| `ssm:ResumeSession` | ✅ Allow | Recursos: sesión propia (`${aws:username}`) |
| `ssmmessages:OpenDataChannel` | ✅ Allow | Recursos: canal `*` (sesión activa) |
| `ssm:SendCommand` | ❌ Denegado | No incluido en la política |
| `ssm:*` (todos los permisos SSM) | ❌ Denegado | No incluido |
| `AdministratorAccess` | ❌ Denegado | No incluido |
| Permisos EC2, S3, general | ❌ Denegados | No incluidos |

## Qué Permite Hacer el Usuario `turnobot-agent-readonly` Después de Aplicado

Una vez que el administrador aplique la política, el usuario podrá:

1. **Iniciar sesiones SSM** en la instancia `i-008fce10e17156007` mediante:
   - La consola web de AWS (Systems Manager > Session Manager)
   - El CLI de AWS con `aws ssm start-session --target i-008fce10e17156007`
2. **Ver sesiones activas** y su estado mediante `aws ssm describe-sessions`
3. **Ver el estado de conexión** de la instancia mediante `aws ssm get-connection-status`
4. **Ejecutar comandos interactivos** sin abrir puerto SSH en el Security Group
5. **Resolver y reanudar sesiones** según sea necesario

**La aplicación TurnoBot no requiere modificaciones** - Session Manager opera a nivel de instancia y no interactúa con el código ni la funcionalidad de TurnoBot.

## Comprobación Post- habilitación

Después de aplicar la política, el administrador puede verificar:

```bash
# Verificar que el usuario tiene los permisos
aws iam simulate-principal-policy \
    --policy-source-arn arn:aws:iam::528120377808:user/turnobot-agent-readonly \
    --action-names ssm:StartSession ssm:DescribeInstanceInformation \
    --region us-east-2

# Probar inicio de sesión (desde la consola AWS o CLI)
aws ssm start-session --target i-008fce10e17156007
```

## Archivos Generados (Solo Lectura, Sin Aplicar)

1. `ssm_permission_policy.json` - Política IAM propuesta lista para ser revisada y aplicada por un administrador
2. `ssm_implementation_plan.md` - Plan completo de habilitación

**Nota Importante:** Esta preparación **no modifica ningún recurso AWS**. Queda pendiente la autorización humana de un administrador IAM con permisos `iam:AttachUserPolicy` o `iam:PutUserPolicy` para aplicar la política al usuario `turnobot-agent-readonly`. La aplicación TurnoBot no requiere ninguna modificación.

## Verificación del Session Manager Plugin en la Estación de Trabajo

| Verificación | Resultado |
|---|---|
| `where session-manager-plugin` | ❌ No encontrado (normal en esta estación) |
| Instalación requerida | ❌ No es obligatoria para SSM browser-based access |
| Recomendación | ⚠️ Opcional para experiencia local mejorada |

**Nota:** AWS Session Manager se puede usar plenamente mediante la consola web de AWS sin necesidad de instalar el plugin en la estación de trabajo del administrador. El plugin es necesario solo para sesiones SSM locales directas desde una terminal.

## Pasos Siguientes para Habilitar Conexión

1. **Administrador IAM ejecuta** una de las dos opciones de comando arriba para adjuntar la política al usuario `turnobot-agent-readonly`.
2. **Usuario prueba Session Manager** mediante la consola de AWS o el CLI.
3. **Verificar acceso** - El usuario debería poder iniciar sesiones en `i-008fce10e17156007` sin abrir puerto SSH.
4. **Sin cambios en la aplicación** - TurnoBot continúa operando normalmente.

**Tiempo estimado:** 5-10 minutos después de que el administrador ejecute el comando de política.