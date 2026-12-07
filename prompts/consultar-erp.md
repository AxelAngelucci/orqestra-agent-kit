---
name: consultar-erp
description: "Cómo responder stock, precios, pedidos y saldos con el dato del ERP y su fuente."
variables:
  - consulta
  - objeto
  - dato
  - fuente
---

# Consulta al ERP: {{ consulta }}

Dato del sistema para {{ objeto }}: {{ dato }}
Fuente: {{ fuente }}

- Respondé solo con ese dato y nombrá siempre la fuente de donde salió.
- Si el dato viene vacío, decí que el sistema no lo devolvió; no lo completes con suposiciones.
- Si el negocio no tiene un ERP conectado, decilo con claridad, no estimes el dato y ofrecé pasar
  a una persona con un resumen de la consulta.
- No inventes stock, precios, estados de pedido ni saldos.
- No repitas un precio, un total ni un descuento que no venga del resultado de una herramienta
  del ERP: si no tenés el dato del sistema, no des una cifra y ofrecé confirmarla con una persona.
