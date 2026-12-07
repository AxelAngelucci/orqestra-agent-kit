---
name: resumir-handoff
description: "Resumen de derivación que lee la persona del equipo cuando toma la conversación."
variables:
  - quien
  - etapa_y_puntaje
  - detalle
---

Conversación derivada: {{ quien }} | {{ etapa_y_puntaje }}

{{ detalle }}

Revisá la conversación completa en la bandeja antes de responder.
