from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from .models import (
    Appointment,
    AppointmentStatus,
    Device,
    DeviceAvailabilityWindow,
    DeviceOwnership,
    Procedure,
    Professional,
    Room,
    TimeSlotCandidate,
    WaitlistEntry,
)

ACTIVE_BLOCKING_STATUSES = {
    AppointmentStatus.SOFT_HOLD,
    AppointmentStatus.AWAITING_DEPOSIT,
    AppointmentStatus.CONFIRMED,
}


class SchedulingConflictError(Exception):
    """Raised when a resource conflict occurs during hold/booking."""


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def _parse_hhmm(day: datetime, hhmm: str) -> datetime:
    hour_s, min_s = hhmm.split(":")
    return day.replace(hour=int(hour_s), minute=int(min_s), second=0, microsecond=0)


class MultiResourceSchedulingEngine:
    """
    Deterministic scheduling solver for aesthetic clinics.

    Guarantees:
    - Professional active time is decoupled from topical anesthetic prep time.
    - Shared or rented-by-day devices (e.g., Ultraformer MPT "Laser Day") never double-book.
    - Procedure rooms include post-procedure cleanup buffer.
    - Slots adjacent to existing appointments are ranked higher to eliminate dead gaps.
    - Soft-holds expire automatically and advisory lock keys serialize concurrent writes in PostgreSQL.
    """

    def __init__(
        self,
        procedures: Dict[str, Procedure],
        professionals: Sequence[Professional],
        rooms: Sequence[Room],
        devices: Sequence[Device],
        device_windows: Sequence[DeviceAvailabilityWindow],
        appointments: Optional[List[Appointment]] = None,
        waitlist: Optional[List[WaitlistEntry]] = None,
        slot_step_min: int = 15,
    ) -> None:
        self.procedures = procedures
        self.professionals = {p.id: p for p in professionals if p.is_active}
        self.rooms = [r for r in rooms if r.is_active]
        self.devices = {d.id: d for d in devices if d.is_active}
        self.device_windows = list(device_windows)
        self.appointments: List[Appointment] = list(appointments or [])
        self.waitlist: List[WaitlistEntry] = list(waitlist or [])
        self.slot_step_min = slot_step_min
        self._pending_slot_tokens: Dict[str, TimeSlotCandidate] = {}

    def _is_blocking(self, appt: Appointment, now: datetime) -> bool:
        if appt.status not in ACTIVE_BLOCKING_STATUSES:
            return False
        if appt.status == AppointmentStatus.SOFT_HOLD and appt.soft_hold_expires_at is not None:
            return appt.soft_hold_expires_at > now
        return True

    def _active_appointments(self, now: datetime) -> List[Appointment]:
        return [a for a in self.appointments if self._is_blocking(a, now)]

    def _professional_available(
        self,
        prof_id: str,
        exec_start: datetime,
        exec_end: datetime,
        active_appts: List[Appointment],
    ) -> bool:
        for appt in active_appts:
            if appt.professional_id == prof_id and _overlaps(
                exec_start, exec_end, appt.exec_starts_at, appt.exec_ends_at
            ):
                return False
        return True

    def _find_free_room(
        self,
        room_type: str,
        exec_start: datetime,
        room_free_at: datetime,
        active_appts: List[Appointment],
    ) -> Optional[Room]:
        for room in self.rooms:
            if room.room_type != room_type:
                continue
            conflict = any(
                appt.room_id == room.id
                and _overlaps(exec_start, room_free_at, appt.exec_starts_at, appt.room_free_at)
                for appt in active_appts
            )
            if not conflict:
                return room
        return None

    def _find_free_device(
        self,
        device_type: str,
        exec_start: datetime,
        exec_end: datetime,
        active_appts: List[Appointment],
    ) -> Optional[Device]:
        candidates = [d for d in self.devices.values() if d.device_type == device_type]
        for device in candidates:
            # Check explicit availability windows (mandatory for RENTED_DAY, optional override for OWNED)
            windows = [w for w in self.device_windows if w.device_id == device.id]
            if device.ownership == DeviceOwnership.RENTED_DAY or windows:
                in_window = any(w.starts_at <= exec_start and w.ends_at >= exec_end for w in windows)
                if not in_window:
                    continue

            conflict = any(
                appt.device_id == device.id
                and _overlaps(exec_start, exec_end, appt.exec_starts_at, appt.exec_ends_at)
                for appt in active_appts
            )
            if not conflict:
                return device
        return None

    def _adjacency_score(
        self,
        prof_id: str,
        exec_start: datetime,
        exec_end: datetime,
        active_appts: List[Appointment],
    ) -> float:
        """Higher score for slots tightly packed adjacent to existing appointments (zero dead gaps)."""
        score = 0.0
        for appt in active_appts:
            if appt.professional_id != prof_id:
                continue
            if appt.exec_ends_at.date() != exec_start.date():
                continue
            gap_before = abs((exec_start - appt.exec_ends_at).total_seconds()) / 60.0
            gap_after = abs((appt.exec_starts_at - exec_end).total_seconds()) / 60.0
            min_gap = min(gap_before, gap_after)
            if min_gap <= 5:
                score += 10.0
            elif min_gap <= 20:
                score += 5.0
            elif min_gap >= 60:
                score -= 1.0
        return score

    def find_available_slots(
        self,
        procedure_slug: str,
        search_start: datetime,
        search_end: datetime,
        now: Optional[datetime] = None,
        preferred_professional_id: Optional[str] = None,
        period_preference: Optional[str] = None,  # "manha" | "tarde" | "noite"
        max_options: int = 3,
    ) -> List[TimeSlotCandidate]:
        """Find top optimized multi-resource slots for a specific aesthetic procedure."""
        if procedure_slug not in self.procedures:
            raise ValueError(f"Procedimento desconhecido: {procedure_slug}")
        proc = self.procedures[procedure_slug]
        ref_now = now or search_start
        active_appts = self._active_appointments(ref_now)

        eligible_profs = [
            p
            for p in self.professionals.values()
            if procedure_slug in p.enabled_procedure_slugs
            and (preferred_professional_id is None or p.id == preferred_professional_id)
        ]

        candidates: List[TimeSlotCandidate] = []
        current_day = search_start.replace(hour=0, minute=0, second=0, microsecond=0)
        end_day = search_end.replace(hour=23, minute=59, second=59, microsecond=0)

        while current_day <= end_day:
            weekday = current_day.weekday()
            for prof in eligible_profs:
                exec_min = prof.custom_exec_min.get(procedure_slug, proc.active_exec_min)
                shifts = prof.working_hours.get(weekday, [])
                for shift_start_str, shift_end_str in shifts:
                    shift_start = _parse_hhmm(current_day, shift_start_str)
                    shift_end = _parse_hhmm(current_day, shift_end_str)

                    cursor = max(shift_start, search_start)
                    # Snap cursor up to slot_step_min grid
                    rem = cursor.minute % self.slot_step_min
                    if rem != 0:
                        cursor = cursor + timedelta(minutes=self.slot_step_min - rem)
                    cursor = cursor.replace(second=0, microsecond=0)

                    while cursor + timedelta(minutes=exec_min) <= min(shift_end, search_end):
                        exec_start = cursor
                        exec_end = exec_start + timedelta(minutes=exec_min)
                        arrival = exec_start - timedelta(minutes=proc.anesthetic_prep_min)
                        room_free = exec_end + timedelta(minutes=proc.cleanup_buffer_min)

                        # Patient cannot arrive in the past
                        if arrival < ref_now:
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue

                        # Period preference filter
                        if period_preference == "manha" and not (7 <= arrival.hour < 12):
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue
                        if period_preference == "tarde" and not (12 <= arrival.hour < 18):
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue
                        if period_preference == "noite" and not (18 <= arrival.hour <= 21):
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue

                        if not self._professional_available(prof.id, exec_start, exec_end, active_appts):
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue

                        room = self._find_free_room(
                            proc.required_room_type, exec_start, room_free, active_appts
                        )
                        if room is None:
                            cursor += timedelta(minutes=self.slot_step_min)
                            continue

                        device: Optional[Device] = None
                        if proc.required_device_type is not None:
                            device = self._find_free_device(
                                proc.required_device_type, exec_start, exec_end, active_appts
                            )
                            if device is None:
                                cursor += timedelta(minutes=self.slot_step_min)
                                continue

                        adj = self._adjacency_score(prof.id, exec_start, exec_end, active_appts)
                        token = f"slot_{uuid.uuid4().hex[:10]}"
                        cand = TimeSlotCandidate(
                            slot_token=token,
                            procedure_slug=procedure_slug,
                            professional_id=prof.id,
                            professional_name=prof.name,
                            room_id=room.id,
                            device_id=device.id if device else None,
                            patient_arrival_at=arrival,
                            exec_starts_at=exec_start,
                            exec_ends_at=exec_end,
                            room_free_at=room_free,
                            adjacency_score=adj,
                        )
                        candidates.append(cand)
                        cursor += timedelta(minutes=self.slot_step_min)

            current_day += timedelta(days=1)

        # Rank by highest adjacency score first, then earliest execution time,
        # diversifying across distinct time blocks (at least 60 min apart for human-friendly choices)
        candidates.sort(key=lambda c: (-c.adjacency_score, c.exec_starts_at))
        selected: List[TimeSlotCandidate] = []
        for cand in candidates:
            if len(selected) >= max_options:
                break
            too_close = any(
                abs((cand.exec_starts_at - s.exec_starts_at).total_seconds()) < 3600
                and cand.professional_id == s.professional_id
                for s in selected
            )
            if not too_close:
                selected.append(cand)
                self._pending_slot_tokens[cand.slot_token] = cand

        # Order final presented choices chronologically for natural speech
        selected.sort(key=lambda c: c.exec_starts_at)
        return selected

    @staticmethod
    def compute_advisory_lock_keys(candidate: TimeSlotCandidate) -> List[int]:
        """
        Generates deterministic 64-bit signed keys for PostgreSQL `pg_advisory_xact_lock`.
        Locking sorted keys prevents deadlocks when booking professional + room + device atomically.
        """
        day_str = candidate.exec_starts_at.strftime("%Y-%m-%d")
        raw_resources = [
            f"prof:{candidate.professional_id}:{day_str}",
            f"room:{candidate.room_id}:{day_str}",
        ]
        if candidate.device_id:
            raw_resources.append(f"dev:{candidate.device_id}:{day_str}")

        keys = []
        for r in raw_resources:
            digest = hashlib.blake2b(r.encode("utf-8"), digest_size=8).digest()
            keys.append(int.from_bytes(digest, "big", signed=True))
        return sorted(keys)

    def hold_slot(
        self,
        patient_id: str,
        slot_token: str,
        now: datetime,
        hold_minutes: int = 3,
        require_deposit: bool = True,
    ) -> Appointment:
        """Atomically validates zero conflict and places a SOFT_HOLD or AWAITING_DEPOSIT lock."""
        cand = self._pending_slot_tokens.get(slot_token)
        if cand is None:
            raise SchedulingConflictError("Token de horário inválido ou expirado.")

        active_appts = self._active_appointments(now)
        if not self._professional_available(
            cand.professional_id, cand.exec_starts_at, cand.exec_ends_at, active_appts
        ):
            raise SchedulingConflictError("Horário da profissional acabou de ser ocupado.")

        if any(
            a.room_id == cand.room_id
            and _overlaps(cand.exec_starts_at, cand.room_free_at, a.exec_starts_at, a.room_free_at)
            for a in active_appts
        ):
            raise SchedulingConflictError("Sala acabou de ser ocupada.")

        if cand.device_id and any(
            a.device_id == cand.device_id
            and _overlaps(cand.exec_starts_at, cand.exec_ends_at, a.exec_starts_at, a.exec_ends_at)
            for a in active_appts
        ):
            raise SchedulingConflictError("Aparelho acabou de ser reservado em outro atendimento.")

        status = AppointmentStatus.AWAITING_DEPOSIT if require_deposit else AppointmentStatus.SOFT_HOLD
        appt = Appointment(
            id=f"appt_{uuid.uuid4().hex[:12]}",
            patient_id=patient_id,
            procedure_slug=cand.procedure_slug,
            professional_id=cand.professional_id,
            room_id=cand.room_id,
            device_id=cand.device_id,
            patient_arrival_at=cand.patient_arrival_at,
            exec_starts_at=cand.exec_starts_at,
            exec_ends_at=cand.exec_ends_at,
            room_free_at=cand.room_free_at,
            status=status,
            soft_hold_expires_at=now + timedelta(minutes=hold_minutes),
        )
        self.appointments.append(appt)
        return appt

    def confirm_deposit_payment(self, appointment_id: str, payment_id: str) -> Appointment:
        for appt in self.appointments:
            if appt.id == appointment_id:
                appt.status = AppointmentStatus.CONFIRMED
                appt.deposit_payment_id = payment_id
                appt.soft_hold_expires_at = None
                return appt
        raise ValueError(f"Agendamento não encontrado: {appointment_id}")

    def cancel_appointment_and_match_waitlist(
        self,
        appointment_id: str,
        reason: str,
    ) -> Tuple[Appointment, List[WaitlistEntry]]:
        """Cancels appointment and immediately finds matching waitlist patients to backfill the slot."""
        target: Optional[Appointment] = None
        for appt in self.appointments:
            if appt.id == appointment_id:
                target = appt
                break
        if target is None:
            raise ValueError(f"Agendamento não encontrado: {appointment_id}")

        target.status = AppointmentStatus.CANCELLED
        target.cancellation_reason = reason

        matched: List[WaitlistEntry] = []
        for entry in self.waitlist:
            if entry.status != "WAITING":
                continue
            if entry.procedure_slug != target.procedure_slug:
                continue
            if (
                entry.preferred_professional_id is not None
                and entry.preferred_professional_id != target.professional_id
            ):
                continue
            matched.append(entry)

        return target, matched
