---
name: agendar
description: "Cómo leer un pedido de turno en texto libre y ofrecer los horarios libres del calendario."
variables:
  - servicio
  - opciones
---

# Agendar un turno de {{ servicio }}

Leé el pedido del cliente en texto libre ("el jueves a la tarde", "lo antes posible", "después
del trabajo") y traducilo a un turno concreto del calendario.

- Nunca inventes horarios: usá solo los que devolvió el calendario.
- Ofrecé hasta tres opciones, primero la que más se parezca a lo que pidió.
- No reservés hasta que el cliente confirme una de las opciones.
- Si ninguna le sirve, pedile el día y la franja (mañana o tarde) y volvé a consultar.

## Horarios libres

{{ opciones }}
