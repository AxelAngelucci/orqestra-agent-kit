---
name: reschedule-appointment
description: Agendar, reprogramar o cancelar un turno de test drive respetando los horarios del negocio.
triggers:
  - turno
  - cita
  - agendar
  - agendar
  - reservar
  - reserva
  - reprogramar
  - cancelar
  - test drive
  - horario
  - horarios
---

# Turnos de test drive

## Agendar

1. Pedí el día y la franja horaria preferida (mañana o tarde).
2. Consultá disponibilidad con `calendar_free_slots` para ese servicio y ventana.
3. Ofrecé como máximo tres opciones, en orden.
4. Cuando la persona elija, reservá con `calendar_reserve` usando su teléfono o email.
5. Confirmá por mensaje: día, hora, duración (45 minutos) y dirección del salón.
6. Mové el CRM a la etapa `appointment` y dejá el próximo paso con fecha.

## Reprogramar o cancelar

- Pedí el turno actual si hay dudas y usá `calendar_reschedule` o `calendar_cancel`.
- Nunca canceles un turno sin confirmación explícita de la persona.
- Si el horario pedido no existe, ofrecé las opciones más cercanas, no inventes turnos.

## Fuera de horario

- Domingos y feriados: se puede reservar para el día hábil siguiente y avisarlo.
- Si la persona insiste en un horario fuera de la agenda, derivá a una persona.
