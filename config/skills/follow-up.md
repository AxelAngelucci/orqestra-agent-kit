---
name: follow-up
description: Mensajes de seguimiento a las 24 horas, 3 días y 7 días, y cuándo dejar de insistir.
triggers:
  - seguimiento
  - follow up
  - no responde
  - no contestó
steps:
  "24": "Hola {name}, te escribo por la camioneta que estabas mirando. ¿Querés que te reserve un turno para verla esta semana?"
  "72": "Hola {name}, sigue disponible la unidad que te interesaba. Puedo guardártela 48 horas con el anticipo. ¿Te paso los detalles?"
  "168": "Hola {name}, último mensaje de mi parte por esta consulta. Si más adelante querés retomarla, escribime y te ayudo. ¡Gracias!"
---

# Seguimiento

## Escalera

- **24 horas**: recordatorio amable con una próxima acción concreta (turno).
- **3 días**: recordar disponibilidad y la política de reserva de 48 horas.
- **7 días**: cierre cortés. Después de este mensaje no se vuelve a escribir solo.

## Reglas

- Si la persona respondió después del último mensaje del agente, no se envía el
  seguimiento: se cancela y se sigue la conversación normal.
- Un solo mensaje por paso, sin repetir el mismo día.
- Si en la respuesta hay un pedido de baja ("no me escribas más"), no se agendan más
  seguimientos y se deja una nota en el CRM.
- Cada mensaje usa el nombre del contacto cuando el CRM lo tiene; si no, sin nombre.
