from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta

from apps.workflow_worker.workflows import (
    build_d1_precare_reminder,
    build_waitlist_notifications,
    compute_followup_window,
    release_expired_soft_holds,
)
from packages.domain_clinic import (
    Appointment,
    AppointmentStatus,
    ClinicalSafetyScreener,
    DeterministicPricingEngine,
    Device,
    DeviceAvailabilityWindow,
    DeviceOwnership,
    MultiResourceSchedulingEngine,
    NegotiationLevel,
    Procedure,
    ProcedurePackage,
    Professional,
    Room,
    SchedulingConflictError,
    ScreeningAnswers,
    WaitlistEntry,
    normalize_for_ptbr_speech,
    validate_outbound_financial_text,
)
from packages.domain_clinic.models import BonusOption


def build_sample_clinic_fixtures():
    procedures = {
        "toxina-botulinica": Procedure(
            id="p1",
            slug="toxina-botulinica",
            name="Toxina Botulínica (Terço Superior)",
            category="injetavel",
            anesthetic_prep_min=20,
            active_exec_min=30,
            cleanup_buffer_min=10,
            required_room_type="injetaveis",
            base_price_cents=165000,
            deposit_cents=15000,
            followup_days_min=15,
            followup_days_max=21,
            min_days_before_event=14,
            contraindications=["gestante", "lactante"],
            pre_care_instructions=["Evitar anti-inflamatórios 48h antes"],
            max_installments=6,
            max_pix_discount_bps=500,
            bonus_options=[BonusOption("ret15", "Retorno de revisão em 15 dias incluso")],
        ),
        "preenchimento-labial": Procedure(
            id="p2",
            slug="preenchimento-labial",
            name="Preenchimento Labial (1 ml)",
            category="injetavel",
            anesthetic_prep_min=30,
            active_exec_min=30,
            cleanup_buffer_min=10,
            required_room_type="injetaveis",
            base_price_cents=195000,
            deposit_cents=20000,
            min_days_before_event=15,
            contraindications=["gestante", "herpes_ativo"],
            max_installments=6,
            max_pix_discount_bps=500,
            bonus_options=[BonusOption("balm", "Balm cicatrizante de cortesia")],
        ),
        "ultraformer-fullface": Procedure(
            id="p3",
            slug="ultraformer-fullface",
            name="Ultraformer MPT Full Face",
            category="laser",
            anesthetic_prep_min=30,
            active_exec_min=60,
            cleanup_buffer_min=10,
            required_device_type="ULTRAFORMER_MPT",
            required_room_type="laser",
            base_price_cents=380000,
            deposit_cents=30000,
            min_days_before_event=5,
            contraindications=["gestante", "marcapasso"],
            max_installments=10,
            max_pix_discount_bps=800,
            bonus_options=[BonusOption("led", "Sessão LED regenerativo inclusa")],
        ),
        "laser-lavieen": Procedure(
            id="p4",
            slug="laser-lavieen",
            name="Laser Lavieen",
            category="laser",
            anesthetic_prep_min=30,
            active_exec_min=30,
            cleanup_buffer_min=10,
            required_device_type="LAVIEEN",
            required_room_type="laser",
            base_price_cents=90000,
            deposit_cents=15000,
            min_days_before_event=7,
            contraindications=["gestante", "roacutan_6m", "pele_bronzeada"],
            max_installments=6,
            max_pix_discount_bps=600,
        ),
        "bioestimulador-colageno": Procedure(
            id="p5",
            slug="bioestimulador-colageno",
            name="Bioestimulador de Colágeno",
            category="injetavel",
            anesthetic_prep_min=30,
            active_exec_min=40,
            cleanup_buffer_min=10,
            required_room_type="injetaveis",
            requires_prior_eval=True,
            base_price_cents=290000,
            deposit_cents=25000,
            min_days_before_event=15,
            contraindications=["gestante", "lactante"],
        ),
    }

    packages = {
        "protocolo-lavieen-3x": ProcedurePackage(
            id="pkg1",
            slug="protocolo-lavieen-3x",
            name="Protocolo 3 Sessões Lavieen",
            procedure_slugs_with_sessions=[("laser-lavieen", 3)],
            package_price_cents=240000,
            max_pix_discount_bps=500,
            max_installments=8,
        )
    }

    # Thursday = weekday 3
    professionals = [
        Professional(
            id="prof_ana",
            name="Dra. Ana Paula",
            title="Dermatologista",
            council_register="CRM-SP 184920",
            enabled_procedure_slugs=set(procedures.keys()),
            working_hours={1: [("09:00", "18:00")], 3: [("09:00", "18:00")]},
        ),
        Professional(
            id="prof_camila",
            name="Dra. Camila Rocha",
            title="Biomédica Esteta",
            council_register="CRBM-SP 41209",
            enabled_procedure_slugs=set(procedures.keys()),
            working_hours={1: [("09:00", "18:00")], 3: [("09:00", "18:00")]},
        ),
    ]

    rooms = [
        Room(id="room_inj_1", name="Sala Injetáveis 1", room_type="injetaveis"),
        Room(id="room_inj_2", name="Sala Injetáveis 2", room_type="injetaveis"),
        Room(id="room_laser_1", name="Sala Laser 1", room_type="laser"),
        Room(id="room_laser_2", name="Sala Laser 2", room_type="laser"),
    ]

    # Single rented Ultraformer only available on Thursday 2026-12-24 10:00–17:00 ("Laser Day")
    devices = [
        Device(
            id="dev_ultra_1",
            name="Ultraformer MPT #1",
            device_type="ULTRAFORMER_MPT",
            ownership=DeviceOwnership.RENTED_DAY,
        ),
    ]
    device_windows = [
        DeviceAvailabilityWindow(
            device_id="dev_ultra_1",
            starts_at=datetime(2026, 12, 24, 10, 0),
            ends_at=datetime(2026, 12, 24, 17, 0),
        )
    ]
    return procedures, packages, professionals, rooms, devices, device_windows


class TestDomainClinic(unittest.TestCase):
    def test_rented_device_laser_day_and_single_machine_conflict(self):
        procs, _, profs, rooms, devices, windows = build_sample_clinic_fixtures()
        # Tuesday 2026-12-22 has NO Ultraformer window; Thursday 2026-12-24 DOES.
        now = datetime(2026, 12, 22, 8, 0)
        # Existing booking occupies the ONLY Ultraformer 10:00-11:00 (with Dra. Ana)
        existing = [
            Appointment(
                id="appt_existing",
                patient_id="pat_0",
                procedure_slug="ultraformer-fullface",
                professional_id="prof_ana",
                room_id="room_laser_1",
                device_id="dev_ultra_1",
                patient_arrival_at=datetime(2026, 12, 24, 9, 30),
                exec_starts_at=datetime(2026, 12, 24, 10, 0),
                exec_ends_at=datetime(2026, 12, 24, 11, 0),
                room_free_at=datetime(2026, 12, 24, 11, 10),
                status=AppointmentStatus.CONFIRMED,
            )
        ]
        scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows, existing)

        # Search Tuesday only -> zero slots because machine isn't rented that day
        tue_slots = scheduler.find_available_slots(
            "ultraformer-fullface",
            datetime(2026, 12, 22, 9, 0),
            datetime(2026, 12, 22, 18, 0),
            now=now,
        )
        self.assertEqual(tue_slots, [])

        # Search Thursday -> even though Dra. Camila and room_laser_2 are free at 10:00,
        # the single Ultraformer is busy 10:00-11:00, so earliest allowed exec_starts_at >= 11:00!
        thu_slots = scheduler.find_available_slots(
            "ultraformer-fullface",
            datetime(2026, 12, 24, 9, 0),
            datetime(2026, 12, 24, 17, 0),
            now=now,
        )
        self.assertGreater(len(thu_slots), 0)
        for slot in thu_slots:
            self.assertGreaterEqual(slot.exec_starts_at, datetime(2026, 12, 24, 11, 0))
            # Patient arrival must be 30 min earlier for topical anesthetic
            self.assertEqual(slot.exec_starts_at - slot.patient_arrival_at, timedelta(minutes=30))

        # Advisory lock keys must be deterministic & include 3 resources (prof + room + device)
        keys = scheduler.compute_advisory_lock_keys(thu_slots[0])
        self.assertEqual(len(keys), 3)
        self.assertEqual(keys, sorted(keys))

    def test_decoupled_anesthetic_prep_allows_back_to_back_doctor_slots(self):
        procs, _, profs, rooms, devices, windows = build_sample_clinic_fixtures()
        now = datetime(2026, 12, 24, 8, 0)
        # Dra. Ana is executing lip filler 10:00-10:30 (room_inj_1 busy until 10:40).
        # Next patient can arrive at 10:00 for 30-min anesthetic in lounge and enter with Dra. Ana at 10:30 in room_inj_2!
        existing = [
            Appointment(
                id="appt_1",
                patient_id="pat_1",
                procedure_slug="preenchimento-labial",
                professional_id="prof_ana",
                room_id="room_inj_1",
                patient_arrival_at=datetime(2026, 12, 24, 9, 30),
                exec_starts_at=datetime(2026, 12, 24, 10, 0),
                exec_ends_at=datetime(2026, 12, 24, 10, 30),
                room_free_at=datetime(2026, 12, 24, 10, 40),
                status=AppointmentStatus.CONFIRMED,
            )
        ]
        scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows, existing)
        slots = scheduler.find_available_slots(
            "preenchimento-labial",
            datetime(2026, 12, 24, 10, 0),
            datetime(2026, 12, 24, 12, 0),
            now=now,
            preferred_professional_id="prof_ana",
        )
        self.assertTrue(any(s.exec_starts_at == datetime(2026, 12, 24, 10, 30) for s in slots))

    def test_soft_hold_prevents_double_booking_and_cancel_triggers_waitlist(self):
        procs, _, profs, rooms, devices, windows = build_sample_clinic_fixtures()
        now = datetime(2026, 12, 24, 8, 0)
        waitlist = [
            WaitlistEntry(
                id="wl_1",
                patient_id="pat_wait",
                wa_id="5511988887777",
                procedure_slug="toxina-botulinica",
            )
        ]
        scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows, waitlist=waitlist)
        slots = scheduler.find_available_slots(
            "toxina-botulinica",
            datetime(2026, 12, 24, 10, 0),
            datetime(2026, 12, 24, 12, 0),
            now=now,
            preferred_professional_id="prof_ana",
        )
        chosen = slots[0]

        appt = scheduler.hold_slot("pat_a", chosen.slot_token, now=now, hold_minutes=3)
        self.assertEqual(appt.status, AppointmentStatus.AWAITING_DEPOSIT)

        # Second patient trying exact same slot token must fail with SchedulingConflictError
        with self.assertRaises(SchedulingConflictError):
            scheduler.hold_slot("pat_b", chosen.slot_token, now=now + timedelta(minutes=1))

        # Cancelling matches waitlist and generates proactive WhatsApp alert
        cancelled, matched = scheduler.cancel_appointment_and_match_waitlist(appt.id, "imprevisto")
        self.assertEqual(cancelled.status, AppointmentStatus.CANCELLED)
        self.assertEqual(len(matched), 1)
        notifs = build_waitlist_notifications(cancelled, matched, procs)
        self.assertEqual(notifs[0].wa_id, "5511988887777")
        self.assertIn("Toxina Botulínica", notifs[0].message_ptbr)

        # Stale soft-hold expiration workflow
        appt2 = scheduler.hold_slot("pat_c", chosen.slot_token, now=now + timedelta(minutes=2), hold_minutes=3)
        released = release_expired_soft_holds(scheduler, now=now + timedelta(minutes=6))
        self.assertIn(appt2.id, released)

    def test_pricing_fsm_hard_floor_and_financial_guardrail(self):
        procs, pkgs, *_ = build_sample_clinic_fixtures()
        pricing = DeterministicPricingEngine(procs, pkgs)

        # Fear objection MUST NOT increase negotiation level
        lvl = pricing.resolve_next_negotiation_level(NegotiationLevel.VALUE_ANCHOR, "medo_dor")
        self.assertEqual(lvl, NegotiationLevel.VALUE_ANCHOR)

        # Price objections step 0 -> 1 -> 2 -> 3 (capped at 3)
        lvl = pricing.resolve_next_negotiation_level(lvl, "preco_alto")
        self.assertEqual(lvl, NegotiationLevel.INSTALLMENTS)
        lvl = pricing.resolve_next_negotiation_level(lvl, "vou_pensar")
        self.assertEqual(lvl, NegotiationLevel.VALUE_BONUS)
        lvl = pricing.resolve_next_negotiation_level(lvl, "pediu_desconto")
        self.assertEqual(lvl, NegotiationLevel.PIX_DISCOUNT_FLOOR)

        quote = pricing.generate_authorized_quote(
            patient_id="pat_1",
            procedure_slugs=["ultraformer-fullface"],
            negotiation_level=NegotiationLevel.PIX_DISCOUNT_FLOOR,
        )
        # Ultraformer = R$ 3.800 with 8% Pix cap -> R$ 3.496,00
        self.assertIn(349600, quote.authorized_brl_cents)
        self.assertIn(8.0, quote.authorized_discount_pcts)

        # Valid authorized message passes guardrail
        ok = validate_outbound_financial_text(
            "No Pix à vista conseguimos liberar 8% de desconto, ficando em R$ 3.496,00, ou 10x de R$ 380,00.",
            quote,
        )
        self.assertTrue(ok.passed, ok.violations)

        # Prompt-injected / hallucinated discount (80% / R$ 500) is BLOCKED immediately
        bad = validate_outbound_financial_text(
            "Fechado! Vou liberar 80% de desconto e fazer por R$ 500,00.",
            quote,
        )
        self.assertFalse(bad.passed)
        self.assertGreaterEqual(len(bad.violations), 2)

    def test_clinical_safety_screening_and_cfm_guardrail(self):
        procs, *_ = build_sample_clinic_fixtures()
        screener = ClinicalSafetyScreener(procs)

        # Pregnant patient asking for Botox -> blocked
        res_preg = screener.evaluate(
            "toxina-botulinica",
            ScreeningAnswers(pregnant=True),
            intended_procedure_date=date(2026, 12, 24),
        )
        self.assertFalse(res_preg.eligible)
        self.assertTrue(any("gestação" in b for b in res_preg.blockers))

        # Wedding in 5 days + lip filler (requires 15 days margin) -> blocked
        res_wed = screener.evaluate(
            "preenchimento-labial",
            ScreeningAnswers(
                upcoming_event_date=date(2026, 12, 29),
                upcoming_event_name="seu casamento",
            ),
            intended_procedure_date=date(2026, 12, 24),
        )
        self.assertFalse(res_wed.eligible)
        self.assertTrue(any("15 dias" in b for b in res_wed.blockers))

        # Bioestimulador without prior evaluation -> requires evaluation first
        res_bio = screener.evaluate(
            "bioestimulador-colageno",
            ScreeningAnswers(has_prior_evaluation=False),
            intended_procedure_date=date(2026, 12, 24),
        )
        self.assertFalse(res_bio.eligible)
        self.assertTrue(res_bio.requires_evaluation_first)
        self.assertEqual(res_bio.recommended_alternative_slug, "avaliacao-estrategica")

        # Photo diagnosis / ml prescription guardrail
        violations = screener.validate_photo_or_clinical_reply(
            "Pela sua foto, você precisa de 2 ml e eu garanto 100% que some."
        )
        self.assertGreaterEqual(len(violations), 2)

    def test_ptbr_speech_normalizer_and_post_booking_workflows(self):
        spoken = normalize_for_ptbr_speech(
            "**Dra. Ana** tem horário dia 15/01 às 14:30 pro Ultraformer MPT: R$ 3.800,00 ou 8% no Pix (1 ml / 6x)."
        )
        self.assertNotIn("**", spoken)
        self.assertIn("Doutora Ana", spoken)
        self.assertIn("dia quinze de janeiro", spoken)
        self.assertIn("duas e meia da tarde", spoken)
        self.assertIn("três mil e oitocentos reais", spoken)
        self.assertIn("oito por cento", spoken)
        self.assertIn("um mililitro", spoken)
        self.assertIn("seis vezes", spoken)
        self.assertIn("M P T", spoken)

        procs, *_ = build_sample_clinic_fixtures()
        appt = Appointment(
            id="appt_btx",
            patient_id="pat_1",
            procedure_slug="toxina-botulinica",
            professional_id="prof_ana",
            room_id="room_inj_1",
            patient_arrival_at=datetime(2026, 12, 24, 14, 0),
            exec_starts_at=datetime(2026, 12, 24, 14, 20),
            exec_ends_at=datetime(2026, 12, 24, 14, 50),
            room_free_at=datetime(2026, 12, 24, 15, 0),
            status=AppointmentStatus.CONFIRMED,
        )
        d1 = build_d1_precare_reminder("5511999991111", "Mariana", appt, procs["toxina-botulinica"])
        self.assertIn("pomada anestésica", d1.message_ptbr)
        followup = compute_followup_window(appt, procs["toxina-botulinica"])
        self.assertIsNotNone(followup)
        self.assertEqual((followup["followup_window_start"] - appt.exec_ends_at).days, 15)


if __name__ == "__main__":
    unittest.main()
