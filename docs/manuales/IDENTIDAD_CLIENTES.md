# Mis turnos e identidad de clientes

Complemento del manual de comercios. Esta función requiere activación explícita
de plataforma y comercio; no se activa al actualizar el código.

## Para clientes

Abrí **Verificar identidad y Mis turnos** desde la página del comercio. Elegí email
o un canal telefónico realmente habilitado, solicitá el código y confirmalo en el
mismo navegador. Nunca compartas el código. Autorizá el uso de tu identidad para
ese comercio. En un dispositivo personal podés marcar **Recordarme**; el plazo
absoluto máximo es 90 días, sujeto a inactividad y revocación.

En un equipo compartido dejá Recordarme desmarcado. Al terminar pulsá **Cerrar
sesión y olvidar dispositivo**. Cerrar una ventana puede no cerrar sesión si el
navegador restaura ventanas. No uses dispositivos públicos para sesiones duraderas.

En visitas posteriores verás tu identidad y los contactos verificados completos
automáticamente. Podés elegir servicio, fecha y hora sin otro OTP mientras la
sesión siga siendo válida. Los términos vigentes se aceptan en cada reserva.
Si visitás otro comercio se reconoce tu identidad en el mismo dominio, pero el
vínculo se autoriza por separado y se crea al reservar, nunca por visitar.

**Mis turnos** muestra únicamente tus reservas de ese comercio. Para cancelar o
reprogramar, elegí el turno y revisá la confirmación. El nuevo horario debe estar
disponible y respetar las políticas del negocio. Los enlaces seguros de gestión
que ya recibiste siguen disponibles como mecanismo alternativo.

El asistente puede mostrar **mis turnos**, proponer **cancelar turno 123** o
**reprogramar turno 123 2031-02-05 10:00** y pedir confirmación. No efectúa cambios
por la propuesta. Para una nueva reserva simple podés escribir
**reservar Consulta 2031-02-05 09:00**: confirmá solo después de revisar servicio,
fecha, hora y la versión de términos indicada. Cuando haga falta un recurso o
datos adicionales, el asistente abre el selector. Estas operaciones privadas se
resuelven en TurnoBot sin entregar tus turnos al proveedor de IA.

Desde **Dispositivos** podés olvidar uno, revocar otros o cerrar todas las
sesiones. **Usar otra identidad** cierra la actual y permite verificar otra.
Ante vencimiento, revocación o una acción de riesgo se solicita nuevamente OTP.
Una sesión de cliente no da acceso al panel administrativo.

## Para administradores del comercio

El panel existente enlaza **Identidad de clientes**. Solo owner/admin del comercio
puede cambiar su política o ver sus clientes vinculados. El nivel 2/3 con
**Exigir verificación** rechaza reservas anónimas por cualquier canal; permitir
reservas no verificadas debe ser una decisión explícita del comercio. No se
accede al historial de otros negocios ni a códigos o tokens.

## Para superadministración

En **Identidad de clientes**, revisar límites, estado de configuración OTP,
métricas agregadas y auditoría. La activación exige un secreto OTP y transporte
SMTP configurados; comprobar entrega real antes de habilitar un comercio de
prueba. La pantalla no genera secretos. La revocación administrativa usa el
identificador público del cliente. Desactivar globalmente revoca las sesiones
existentes; reactivar no las restaura.

WhatsApp telefónico sigue requiriendo completar su transporte Meta real. La
coincidencia de nombre o teléfono no prueba identidad. Si la función está
deshabilitada, el cliente conserva el flujo clásico y sus enlaces de gestión.

Los detalles de instalación, seguridad, retención y rollback se encuentran en
[la documentación técnica](../PERSISTENT_CUSTOMER_IDENTITY.md).
