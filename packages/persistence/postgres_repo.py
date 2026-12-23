from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.domain_clinic.models import (
    Appointment,
    AppointmentStatus,
    AuthorizedQuote,
    BonusOption,
    BuyerProfile,
    Device,
    DeviceAvailabilityWindow,
    DeviceOwnership,
    PatientProfile,
    Procedure,
    ProcedurePackage,
    Professional,
    Room,
    TimeSlotCandidate,
    WaitlistEntry,
)
from packages.domain_clinic.scheduling_engine import (
    MultiResourceSchedulingEngine,
    SchedulingConflictError,
)
from packages.niches import TenantConfig


def create_postgres_pool_kwargs(database_url: str) -> Dict[str, Any]:
    """
    Returns safe psycopg3 connection kwargs for Supabase Transaction Pooler (port 6543).
    `prepare_threshold=None` disables server-side prepared statements, which is REQUIRED
    when running behind PgBouncer in transaction pooling mode.
    """
    return {
        "conninfo": database_url,
        "min_size": 2,
        "max_size": 15,
        "kwargs": {
            "autocommit": False,
            "prepare_threshold": None,
        },
    }


class PostgresClinicRepository:
    """
    Production PostgreSQL 16 repository (Supabase `sa-east-1`).
    Accepts any async psycopg3 pool/connection factory implementing `async with pool.connection() as conn`.
    """

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def load_scheduling_engine(
        self, window_start: datetime, window_end: datetime
    ) -> Tuple[MultiResourceSchedulingEngine, Dict[str, Procedure], Dict[str, ProcedurePackage]]:
        """Loads clinic resources + active blocking appointments for deterministic slot solving."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                # 1. Procedures
                await cur.execute(
                    """
                    SELECT id, slug, name, category, anesthetic_prep_min, active_exec_min,
                           cleanup_buffer_min, required_device_type, required_room_type,
                           requires_prior_eval, followup_days_min, followup_days_max,
                           min_days_before_event, contraindications, pre_care_instructions,
                           base_price_cents, deposit_cents, max_installments,
                           max_pix_discount_bps, bonus_options, is_active, version
                    FROM procedures
                    WHERE is_active = TRUE
                    """
                )
                proc_rows = await cur.fetchall()
                procedures: Dict[str, Procedure] = {}
                proc_id_to_slug: Dict[str, str] = {}
                for row in proc_rows:
                    bonuses_raw = row[19] if isinstance(row[19], list) else json.loads(row[19] or "[]")
                    proc = Procedure(
                        id=str(row[0]),
                        slug=row[1],
                        name=row[2],
                        category=row[3],
                        anesthetic_prep_min=row[4],
                        active_exec_min=row[5],
                        cleanup_buffer_min=row[6],
                        required_device_type=row[7],
                        required_room_type=row[8],
                        requires_prior_eval=bool(row[9]),
                        followup_days_min=row[10],
                        followup_days_max=row[11],
                        min_days_before_event=row[12],
                        contraindications=list(row[13] or []),
                        pre_care_instructions=list(row[14] or []),
                        base_price_cents=row[15],
                        deposit_cents=row[16],
                        max_installments=row[17],
                        max_pix_discount_bps=row[18],
                        bonus_options=[
                            BonusOption(
                                id=b["id"], label=b["label"], cost_tier=b.get("cost_tier", 1)
                            )
                            for b in bonuses_raw
                        ],
                        is_active=bool(row[20]),
                        version=row[21],
                    )
                    procedures[proc.slug] = proc
                    proc_id_to_slug[proc.id] = proc.slug

                # 2. Packages
                await cur.execute(
                    """
                    SELECT id, slug, name, items, package_price_cents,
                           max_pix_discount_bps, max_installments, is_active
                    FROM procedure_packages
                    WHERE is_active = TRUE
                    """
                )
                packages: Dict[str, ProcedurePackage] = {}
                for row in await cur.fetchall():
                    items_raw = row[3] if isinstance(row[3], list) else json.loads(row[3] or "[]")
                    pkg = ProcedurePackage(
                        id=str(row[0]),
                        slug=row[1],
                        name=row[2],
                        procedure_slugs_with_sessions=[
                            (it["procedure_slug"], int(it.get("sessions", 1))) for it in items_raw
                        ],
                        package_price_cents=row[4],
                        max_pix_discount_bps=row[5],
                        max_installments=row[6],
                        is_active=bool(row[7]),
                    )
                    packages[pkg.slug] = pkg

                # 3. Professionals & procedure bindings
                await cur.execute(
                    """
                    SELECT id, name, title, council_register, working_hours, is_active
                    FROM professionals
                    WHERE is_active = TRUE
                    """
                )
                prof_rows = await cur.fetchall()
                await cur.execute(
                    "SELECT professional_id, procedure_id, custom_exec_min FROM professional_procedures"
                )
                prof_proc_rows = await cur.fetchall()
                enabled_map: Dict[str, set] = {}
                custom_min_map: Dict[str, Dict[str, int]] = {}
                for p_id, proc_id, c_min in prof_proc_rows:
                    p_key = str(p_id)
                    slug = proc_id_to_slug.get(str(proc_id))
                    if slug:
                        enabled_map.setdefault(p_key, set()).add(slug)
                        if c_min is not None:
                            custom_min_map.setdefault(p_key, {})[slug] = int(c_min)

                day_map = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
                professionals: List[Professional] = []
                for row in prof_rows:
                    p_id = str(row[0])
                    wh_raw = row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}")
                    wh_parsed = {
                        day_map[k]: [(pair[0], pair[1]) for pair in v]
                        for k, v in wh_raw.items()
                        if k in day_map
                    }
                    professionals.append(
                        Professional(
                            id=p_id,
                            name=row[1],
                            title=row[2],
                            council_register=row[3] or "",
                            enabled_procedure_slugs=enabled_map.get(p_id, set(procedures.keys())),
                            working_hours=wh_parsed,
                            custom_exec_min=custom_min_map.get(p_id, {}),
                            is_active=bool(row[5]),
                        )
                    )

                # 4. Rooms & Devices
                await cur.execute("SELECT id, name, room_type, is_active FROM rooms WHERE is_active = TRUE")
                rooms = [
                    Room(id=str(r[0]), name=r[1], room_type=r[2], is_active=bool(r[3]))
                    for r in await cur.fetchall()
                ]

                await cur.execute(
                    "SELECT id, name, device_type, ownership, is_active FROM devices WHERE is_active = TRUE"
                )
                devices = [
                    Device(
                        id=str(d[0]),
                        name=d[1],
                        device_type=d[2],
                        ownership=DeviceOwnership(d[3]),
                        is_active=bool(d[4]),
                    )
                    for d in await cur.fetchall()
                ]

                await cur.execute(
                    """
                    SELECT device_id, starts_at, ends_at
                    FROM device_availability_windows
                    WHERE ends_at >= %s AND starts_at <= %s
                    """,
                    (window_start, window_end),
                )
                device_windows = [
                    DeviceAvailabilityWindow(device_id=str(w[0]), starts_at=w[1], ends_at=w[2])
                    for w in await cur.fetchall()
                ]

                # 5. Blocking appointments in window
                await cur.execute(
                    """
                    SELECT id, patient_id, procedure_id, professional_id, room_id, device_id,
                           patient_arrival_at, exec_starts_at, exec_ends_at, room_free_at,
                           status, soft_hold_expires_at, deposit_payment_id
                    FROM appointments
                    WHERE status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED')
                      AND room_free_at >= %s AND patient_arrival_at <= %s
                    """,
                    (window_start, window_end),
                )
                appointments = [
                    Appointment(
                        id=str(a[0]),
                        patient_id=str(a[1]),
                        procedure_slug=proc_id_to_slug.get(str(a[2]), ""),
                        professional_id=str(a[3]),
                        room_id=str(a[4]),
                        device_id=str(a[5]) if a[5] else None,
                        patient_arrival_at=a[6],
                        exec_starts_at=a[7],
                        exec_ends_at=a[8],
                        room_free_at=a[9],
                        status=AppointmentStatus(a[10]),
                        soft_hold_expires_at=a[11],
                        deposit_payment_id=a[12],
                    )
                    for a in await cur.fetchall()
                ]

        engine = MultiResourceSchedulingEngine(
            procedures=procedures,
            professionals=professionals,
            rooms=rooms,
            devices=devices,
            device_windows=device_windows,
            appointments=appointments,
        )
        return engine, procedures, packages

    async def atomic_hold_slot(
        self,
        patient_id: str,
        procedure_id: str,
        candidate: TimeSlotCandidate,
        now: datetime,
        hold_minutes: int = 30,
        require_deposit: bool = True,
    ) -> Appointment:
        """
        Concurrency-safe booking using sorted `pg_advisory_xact_lock` keys.
        Zero double-booking even if two patients confirm the exact same millisecond.
        """
        lock_keys = MultiResourceSchedulingEngine.compute_advisory_lock_keys(candidate)
        status = AppointmentStatus.AWAITING_DEPOSIT if require_deposit else AppointmentStatus.SOFT_HOLD
        expires_at = now + timedelta(minutes=hold_minutes)
        appt_id = str(uuid.uuid4())

        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    # 1. Acquire sorted transaction-scoped advisory locks (deadlock-free + PgBouncer safe!)
                    for key in lock_keys:
                        await cur.execute("SELECT pg_advisory_xact_lock(%s)", (key,))

                    # 2. Re-check conflicts inside the critical section
                    await cur.execute(
                        """
                        SELECT id FROM appointments
                        WHERE status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT', 'CONFIRMED')
                          AND (soft_hold_expires_at IS NULL OR soft_hold_expires_at > %s)
                          AND (
                              (professional_id = %s AND exec_starts_at < %s AND exec_ends_at > %s)
                              OR (room_id = %s AND exec_starts_at < %s AND room_free_at > %s)
                              OR (%s::uuid IS NOT NULL AND device_id = %s::uuid AND exec_starts_at < %s AND exec_ends_at > %s)
                          )
                        LIMIT 1
                        """,
                        (
                            now,
                            candidate.professional_id,
                            candidate.exec_ends_at,
                            candidate.exec_starts_at,
                            candidate.room_id,
                            candidate.room_free_at,
                            candidate.exec_starts_at,
                            candidate.device_id,
                            candidate.device_id,
                            candidate.exec_ends_at,
                            candidate.exec_starts_at,
                        ),
                    )
                    if await cur.fetchone() is not None:
                        raise SchedulingConflictError(
                            "Conflito detectado sob lock transacional: horário recém-ocupado."
                        )

                    # 3. Insert hold atomically
                    await cur.execute(
                        """
                        INSERT INTO appointments (
                            id, patient_id, procedure_id, professional_id, room_id, device_id,
                            patient_arrival_at, exec_starts_at, exec_ends_at, room_free_at,
                            status, soft_hold_expires_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            appt_id,
                            patient_id,
                            procedure_id,
                            candidate.professional_id,
                            candidate.room_id,
                            candidate.device_id,
                            candidate.patient_arrival_at,
                            candidate.exec_starts_at,
                            candidate.exec_ends_at,
                            candidate.room_free_at,
                            status.value,
                            expires_at,
                        ),
                    )

        return Appointment(
            id=appt_id,
            patient_id=patient_id,
            procedure_slug=candidate.procedure_slug,
            professional_id=candidate.professional_id,
            room_id=candidate.room_id,
            device_id=candidate.device_id,
            patient_arrival_at=candidate.patient_arrival_at,
            exec_starts_at=candidate.exec_starts_at,
            exec_ends_at=candidate.exec_ends_at,
            room_free_at=candidate.room_free_at,
            status=status,
            soft_hold_expires_at=expires_at,
        )

    async def confirm_deposit_payment(self, appointment_id: str, payment_id: str) -> bool:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        UPDATE appointments
                        SET status = 'CONFIRMED',
                            deposit_payment_id = %s,
                            soft_hold_expires_at = NULL,
                            updated_at = NOW()
                        WHERE id = %s
                          AND status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT')
                        RETURNING id
                        """,
                        (payment_id, appointment_id),
                    )
                    return (await cur.fetchone()) is not None

    async def release_expired_soft_holds(self, now: datetime) -> List[str]:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        UPDATE appointments
                        SET status = 'CANCELLED',
                            cancellation_reason = 'soft_hold_expired',
                            updated_at = NOW()
                        WHERE status IN ('SOFT_HOLD', 'AWAITING_DEPOSIT')
                          AND soft_hold_expires_at IS NOT NULL
                          AND soft_hold_expires_at <= %s
                        RETURNING id
                        """,
                        (now,),
                    )
                    return [str(r[0]) for r in await cur.fetchall()]

    async def get_or_create_patient(self, wa_id: str) -> PatientProfile:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO patients (wa_id) VALUES (%s)
                        ON CONFLICT (wa_id) DO UPDATE SET updated_at = NOW()
                        RETURNING id, wa_id, full_name, buyer_profile, known_fears,
                                  clinical_flags, no_show_count
                        """,
                        (wa_id,),
                    )
                    row = await cur.fetchone()
                    return PatientProfile(
                        id=str(row[0]),
                        wa_id=row[1],
                        full_name=row[2],
                        buyer_profile=BuyerProfile(row[3] or "indefinido"),
                        known_fears=list(row[4] or []),
                        clinical_flags=dict(row[5] or {}),
                        no_show_count=int(row[6] or 0),
                    )

    async def save_authorized_quote(
        self, conversation_id: str, quote: AuthorizedQuote
    ) -> None:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO quotes (
                            id, patient_id, conversation_id, items,
                            negotiation_level_reached, authorized_offers,
                            status, expires_at
                        ) VALUES (%s, %s, %s, %s::jsonb, %s, %s::jsonb, 'SENT', %s)
                        """,
                        (
                            str(uuid.uuid4()),
                            quote.patient_id,
                            conversation_id,
                            json.dumps(quote.item_names),
                            int(quote.negotiation_level),
                            json.dumps(
                                {
                                    "brl_cents": sorted(quote.authorized_brl_cents),
                                    "discount_pcts": sorted(quote.authorized_discount_pcts),
                                }
                            ),
                            quote.valid_until,
                        ),
                    )

    async def fetch_waitlist_for_procedure(
        self, procedure_id: str, professional_id: Optional[str] = None
    ) -> List[WaitlistEntry]:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT w.id, w.patient_id, p.wa_id, pr.slug, w.preferred_professional_id, w.status
                    FROM waitlist w
                    JOIN patients p ON p.id = w.patient_id
                    JOIN procedures pr ON pr.id = w.procedure_id
                    WHERE w.procedure_id = %s
                      AND w.status = 'WAITING'
                      AND (w.preferred_professional_id IS NULL OR w.preferred_professional_id = %s)
                    ORDER BY w.created_at ASC
                    LIMIT 5
                    """,
                    (procedure_id, professional_id),
                )
                return [
                    WaitlistEntry(
                        id=str(r[0]),
                        patient_id=str(r[1]),
                        wa_id=r[2],
                        procedure_slug=r[3],
                        preferred_professional_id=str(r[4]) if r[4] else None,
                        status=r[5],
                    )
                    for r in await cur.fetchall()
                ]

    async def upsert_tenant(self, tenant: TenantConfig) -> None:
        """Persists or updates a Prontto multi-niche SaaS tenant in Supabase (token encrypted at rest)."""
        from packages.integrations.whatsapp_onboarding import seal_secret

        sealed_token = seal_secret(tenant.whatsapp_access_token) if tenant.whatsapp_access_token else ""
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO tenants (
                            id, business_name, niche_slug, whatsapp_phone_number_id,
                            whatsapp_display_number, whatsapp_waba_id, whatsapp_access_token_enc, store_url,
                            persona_name, tone_of_voice, owner_whitelist_wa_ids,
                            elevenlabs_voice_id, erp_provider, custom_instructions, is_active
                        ) VALUES (%s, %s, %s, NULLIF(%s, ''), %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                        ON CONFLICT (id) DO UPDATE SET
                            business_name = EXCLUDED.business_name,
                            niche_slug = EXCLUDED.niche_slug,
                            whatsapp_phone_number_id = EXCLUDED.whatsapp_phone_number_id,
                            whatsapp_display_number = CASE WHEN EXCLUDED.whatsapp_display_number <> '' THEN EXCLUDED.whatsapp_display_number ELSE tenants.whatsapp_display_number END,
                            whatsapp_waba_id = CASE WHEN EXCLUDED.whatsapp_waba_id <> '' THEN EXCLUDED.whatsapp_waba_id ELSE tenants.whatsapp_waba_id END,
                            whatsapp_access_token_enc = CASE WHEN EXCLUDED.whatsapp_access_token_enc <> '' THEN EXCLUDED.whatsapp_access_token_enc ELSE tenants.whatsapp_access_token_enc END,
                            store_url = CASE WHEN EXCLUDED.store_url <> '' THEN EXCLUDED.store_url ELSE tenants.store_url END,
                            persona_name = EXCLUDED.persona_name,
                            tone_of_voice = EXCLUDED.tone_of_voice,
                            owner_whitelist_wa_ids = EXCLUDED.owner_whitelist_wa_ids,
                            elevenlabs_voice_id = EXCLUDED.elevenlabs_voice_id,
                            erp_provider = EXCLUDED.erp_provider,
                            custom_instructions = EXCLUDED.custom_instructions,
                            is_active = EXCLUDED.is_active,
                            updated_at = NOW()
                        """,
                        (
                            tenant.tenant_id,
                            tenant.business_name,
                            tenant.niche_slug,
                            tenant.whatsapp_phone_number_id,
                            tenant.whatsapp_display_number,
                            tenant.whatsapp_waba_id,
                            sealed_token,
                            tenant.store_url,
                            tenant.persona_name,
                            tenant.tone_of_voice,
                            json.dumps(tenant.owner_whitelist_wa_ids),
                            tenant.elevenlabs_voice_id,
                            tenant.erp_provider,
                            tenant.custom_instructions,
                            tenant.is_active,
                        ),
                    )

    async def load_active_tenants(self) -> List[TenantConfig]:
        """Loads all active Prontto multi-niche tenants from Supabase."""
        from packages.integrations.whatsapp_onboarding import open_secret

        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                try:
                    await cur.execute(
                        """
                        SELECT id, business_name, niche_slug, whatsapp_phone_number_id,
                               persona_name, tone_of_voice, owner_whitelist_wa_ids,
                               elevenlabs_voice_id, erp_provider, custom_instructions, is_active,
                               whatsapp_display_number, whatsapp_waba_id, whatsapp_access_token_enc, store_url
                        FROM tenants
                        WHERE is_active = TRUE
                        """
                    )
                    extended = True
                except Exception:
                    await conn.rollback()
                    await cur.execute(
                        """
                        SELECT id, business_name, niche_slug, whatsapp_phone_number_id,
                               persona_name, tone_of_voice, owner_whitelist_wa_ids,
                               elevenlabs_voice_id, erp_provider, custom_instructions, is_active
                        FROM tenants
                        WHERE is_active = TRUE
                        """
                    )
                    extended = False
                rows = await cur.fetchall()
                tenants: List[TenantConfig] = []
                for r in rows:
                    wl = r[6] if isinstance(r[6], list) else json.loads(r[6] or "[]")
                    tenants.append(
                        TenantConfig(
                            tenant_id=str(r[0]),
                            business_name=r[1],
                            niche_slug=r[2],
                            whatsapp_phone_number_id=r[3] or "",
                            whatsapp_display_number=(r[11] or "") if extended else "",
                            whatsapp_waba_id=(r[12] or "") if extended else "",
                            whatsapp_access_token=open_secret(r[13] or "") if extended else "",
                            store_url=(r[14] or "") if extended else "",
                            persona_name=r[4] or "Assistente",
                            tone_of_voice=r[5] or "acolhedor, seguro e natural",
                            owner_whitelist_wa_ids=list(wl),
                            elevenlabs_voice_id=r[7] or "",
                            erp_provider=r[8] or "noop",
                            custom_instructions=r[9] or "",
                            is_active=bool(r[10]),
                        )
                    )
                return tenants

    async def has_any_tenants(self) -> bool:
        """Returns True if the tenants table has at least one row (active or inactive)."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT EXISTS (SELECT 1 FROM tenants)")
                row = await cur.fetchone()
                return bool(row and row[0])

    async def disconnect_tenant_whatsapp(self, tenant_id: str, deactivate: bool = False) -> None:
        """Clears WhatsApp credentials/binding for a tenant in Supabase (and optionally deactivates it)."""
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        UPDATE tenants
                        SET whatsapp_phone_number_id = NULL,
                            whatsapp_display_number = '',
                            whatsapp_waba_id = '',
                            whatsapp_access_token_enc = '',
                            is_active = CASE WHEN %s THEN FALSE ELSE is_active END,
                            updated_at = NOW()
                        WHERE id = %s
                        """,
                        (deactivate, tenant_id),
                    )
