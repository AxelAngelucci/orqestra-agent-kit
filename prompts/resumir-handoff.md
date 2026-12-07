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

Es una nota privada para el equipo, no un mensaje al cliente: mantené el tono del negocio
pero escribila como resumen profesional (tercera persona, sin saludos ni despedidas y sin
"te paso con", que eso ya lo dijo el agente en el chat).

Revisá la conversación completa en la bandeja antes de responder.
