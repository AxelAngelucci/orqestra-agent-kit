---
name: build-quote
description: Armar una cotización con datos del ERP y decidir si necesita aprobación humana antes de enviarla.
triggers:
  - cotización
  - cotizar
  - presupuesto
  - precio
  - total
  - cuota
  - financiación
---

# Armar una cotización

## Pasos

1. Confirmá el producto exacto con el nombre que usa el ERP (`camioneta`, `sedan`).
2. Consultá stock (`erp_stock`) y precio de lista (`erp_price`).
3. Confirmá cantidad y datos del cliente en el CRM (`crm_upsert_contact`).
4. Creá la cotización con `erp_create_quote` e informá número de cotización,
   producto, cantidad, precio unitario y total.
5. Aclarí siempre: precio de lista, no incluye transferencia ni patente, y la
   validez de la reserva es de 48 horas.

## Límites

- Si el total supera los 5.000, la cotización queda pendiente de aprobación humana:
  avisá que un asesor la revisa y no confirmes el precio como cerrado.
- No inventes descuentos ni tasas de financiación. Si preguntan por la tasa, derivá.
- No crees una orden (`erp_create_order`) sin cotización aceptada por la persona.

## Registro

- Dejá una nota en el CRM con el número de cotización y el total.
- Próximo paso con fecha: seguimiento a las 24 horas si no hubo respuesta.
