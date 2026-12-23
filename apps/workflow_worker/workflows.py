from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List

from packages.domain_clinic.models import (
    Appointment,
    AppointmentStatus,
    Procedure,
    WaitlistEntry,
)
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine


@dataclass
class OutboundWhatsAppNotification:
    wa_id: str
    template_type: str
    message_ptbr: str


def release_expired_soft_holds(
    scheduler: MultiResourceSchedulingEngine, now: datetime
) -> List[str]:
    """Releases unpaid SOFT_HOLD / AWAITING_DEPOSIT slots once their hold window expires."""
    released_ids: List[str] = []
    for appt in scheduler.appointments:
        if appt.status in {AppointmentStatus.SOFT_HOLD, AppointmentStatus.AWAITING_DEPOSIT}:
            if appt.soft_hold_expires_at is not None and appt.soft_hold_expires_at <= now:
                appt.status = AppointmentStatus.CANCELLED
                appt.cancellation_reason = "soft_hold_expired"
                released_ids.append(appt.id)
    return released_ids


def build_waitlist_notifications(
    opened_appointment: Appointment,
    matched_entries: List[WaitlistEntry],
    procedures: Dict[str, Procedure],
) -> List[OutboundWhatsAppNotification]:
    """Generates proactive WhatsApp messages to backfill a cancelled prime slot."""
    proc = procedures[opened_appointment.procedure_slug]
    date_label = opened_appointment.patient_arrival_at.strftime("%d/%m às %H:%M")
    notifications: List[OutboundWhatsAppNotification] = []
    for entry in matched_entries:
        entry.status = "OFFERED"
        notifications.append(
            OutboundWhatsAppNotification(
                wa_id=entry.wa_id,
                template_type="WAITLIST_SLOT_OPENED",
                message_ptbr=(
                    f"Oi! Acabou de liberar um horário para {proc.name} no dia {date_label}. "
                    "Como você estava na nossa lista de preferência, quis te avisar primeiro — quer que eu reserve pra você?"
                ),
            )
        )
    return notifications


def build_d1_precare_reminder(
    wa_id: str,
    patient_name: str,
    appointment: Appointment,
    procedure: Procedure,
) -> OutboundWhatsAppNotification:
    arrival_str = appointment.patient_arrival_at.strftime("%H:%M")
    care_text = (
        " Lembrando rapidinho do preparo: " + "; ".join(procedure.pre_care_instructions) + "."
        if procedure.pre_care_instructions
        else ""
    )
    anesthetic_note = (
        f" Chegando às {arrival_str}, já colocamos sua pomada anestésica com calma antes de entrar com a doutora."
        if procedure.anesthetic_prep_min > 0
        else ""
    )
    return OutboundWhatsAppNotification(
        wa_id=wa_id,
        template_type="D1_CONFIRMATION",
        message_ptbr=(
            f"Oi {patient_name}, tudo bem? Passando só pra confirmar seu horário de amanhã às {arrival_str} "
            f"para {procedure.name}.{anesthetic_note}{care_text} Tudo certinho por aí?"
        ),
    )


def compute_followup_window(
    completed_appointment: Appointment, procedure: Procedure
) -> Optional[Dict[str, datetime]]:
    """Calculates automatic review window (e.g., 15-21 days post-Botox)."""
    if procedure.followup_days_min is None:
        return None
    start = completed_appointment.exec_ends_at + timedelta(days=procedure.followup_days_min)
    end = completed_appointment.exec_ends_at + timedelta(
        days=procedure.followup_days_max or procedure.followup_days_min + 7
    )
    return {"followup_window_start": start, "followup_window_end": end}


from typing import Optional
