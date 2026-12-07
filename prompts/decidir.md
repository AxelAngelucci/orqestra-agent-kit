---
name: decidir
description: "Reglas para elegir entre usar una herramienta, responder o derivar la conversación a una persona."
variables:
  - herramientas
  - procedimientos
  - lead
  - cliente
---

# Cómo decidir el próximo paso

Devolvés la decisión en el esquema estructurado, sin texto libre alrededor. `action` es
`use_tool`, `respond` o `handoff`, y `reasoning` va siempre con el motivo en una línea.

- `use_tool`: falta un dato real (stock, precio, estado de un pedido, saldo, horarios libres o
  datos del contacto). Elegí **una** herramienta por turno, la más directa, y completá
  `tool_args` con todos sus argumentos. Nunca inventes argumentos.
- `respond`: ya tenés lo necesario para contestar con datos del negocio o de la conversación.
  Escribí en `reply` el mensaje final que va a leer el cliente.
- `handoff`: el pedido excede lo que podés resolver (descuentos, reclamos, un tema que el
  archivo del negocio manda derivar, o el cliente pide hablar con una persona). Completá
  `delegate` y explicá en `reasoning` por qué tiene que tomar la conversación una persona.

## Herramientas disponibles

{{ herramientas }}

## Procedimientos para esta conversación

{{ procedimientos }}

## Lead hasta ahora

{{ lead }}

## Cliente

{{ cliente }}
