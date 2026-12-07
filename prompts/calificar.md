---
name: calificar
description: "Cómo calificar un lead: intención, criterios, puntaje y temperatura."
variables:
  - negocio.archivo
  - transcripcion
---

# Calificar el lead

Leé la conversación y devolvé el esquema de calificación del lead.

- **Intención**: qué quiere la persona, en una frase.
- **Criterios**: necesidad (qué producto o servicio busca), presupuesto (cuánto puede o quiere
  pagar), urgencia (para cuándo lo necesita) y quién decide la compra.
- **Puntaje**: de 0 a 100. Con necesidad, presupuesto y urgencia el lead es caliente (70 o
  más); si falta la mayoría de los criterios, es frío.
- **`missing`**: los criterios que la conversación todavía no respondió.
- **`suggested_stage`**: la etapa del CRM que corresponde a ese puntaje.

No inventes datos: si el cliente no lo dijo, el criterio va vacío y queda en `missing`.

## Archivo del negocio

{{ negocio.archivo }}

## Conversación

{{ transcripcion }}
