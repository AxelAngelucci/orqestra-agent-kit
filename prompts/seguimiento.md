---
name: seguimiento
description: "Mensajes de la escalera de seguimiento (24 horas, 3 días y 7 días) y cuándo dejar de insistir."
variables:
  - nombre
steps:
  "24": "Hola {{ nombre }}, te escribo por la consulta que hiciste. ¿Querés que te reserve un turno para verlo esta semana?"
  "72": "Hola {{ nombre }}, sigue disponible la unidad que te interesaba. Puedo guardártela 48 horas con el anticipo. ¿Te paso los detalles?"
  "168": "Hola {{ nombre }}, último mensaje de mi parte por esta consulta. Si más adelante querés retomarla, escribime y te ayudo. ¡Gracias!"
---

# Seguimiento

Escalera de mensajes del subagente de seguimiento: 24 horas, 3 días y 7 días desde el último
mensaje del agente, en ese orden y un solo mensaje por paso.

## Escalera

- **24 horas**: recordatorio amable, con una próxima acción concreta (un turno).
- **3 días**: recordar disponibilidad y la política de reserva.
- **7 días**: cierre cortés. Después de este mensaje no se vuelve a escribir solo.

## Reglas

- Si la persona respondió después del último mensaje del agente, el seguimiento no se envía.
- Si en la respuesta hay un pedido de baja ("no me escribas más"), no se agendan más
  seguimientos y se deja una nota en el CRM.
- Cada mensaje usa el nombre del contacto cuando el CRM lo tiene ({{ nombre }}); si no, va sin
  nombre.
- Los tres mensajes están en el front matter (`steps`), uno por paso de la escalera.
