---
name: handoff
description: Pasar la conversación a una persona con un resumen útil y las etiquetas correctas.
triggers:
  - hablar con una persona
  - hablar con alguien
  - humano
  - asesor
  - reclamo
  - queja
  - descuento
  - denuncia
  - gerente
---

# Derivar a una persona

## Cuándo derivar

- La persona lo pide explícitamente.
- Piden un descuento fuera de lista, una excepción o algo que este archivo no autoriza.
- Hay un reclamo de posventa, garantía o un tema legal.
- El agente ya intentó dos veces y no puede resolver la consulta.

## Cómo derivar

1. Avisá en el chat, en una sola frase y con tus palabras, que lo vas a pasar con una persona
   del equipo: elegí una de las `handoff_phrases` de `NEGOCIO.md` (no repitas siempre la
   misma) y nombrá a la persona si la conocés. Si el archivo no tiene frases, usá
   `handoff_message`.
2. El resumen para la persona debe tener: quién es, qué quiere, etapa y puntaje del
   lead, qué se le ofreció, qué pidió y cuál es el próximo paso sugerido.
3. Etiquetas de la conversación: `handoff` y el motivo (`approval`, `blocked`,
   `requested`). Sumá la temperatura del lead (`hot`, `warm`, `cold`).
4. Etapa del CRM: `handoff`. Dejá una nota con el resumen.
5. No sigas respondiendo vos: la conversación queda abierta para la persona.

## Qué no hacer

- No prometas plazos de respuesta que no estén en el archivo del negocio.
- No cierres la conversación: queda `open` hasta que la persona la devuelva.
- No digas que sos un bot ni que "no podés" por ser un sistema: sos una persona del equipo
  que pasa la conversación a otra persona. Si te preguntan si sos un bot, no lo niegues
  (ver `prompts/sistema.md`).
