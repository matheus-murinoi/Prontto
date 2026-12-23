from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum, IntEnum
from typing import Dict, List, Optional, Set, Tuple


class AppointmentStatus(str, Enum):
    SOFT_HOLD = "SOFT_HOLD"
    AWAITING_DEPOSIT = "AWAITING_DEPOSIT"
    CONFIRMED = "CONFIRMED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class DeviceOwnership(str, Enum):
    OWNED = "OWNED"
    RENTED_DAY = "RENTED_DAY"


class NegotiationLevel(IntEnum):
    VALUE_ANCHOR = 0       # Preço cheio + ancoragem de valor/segurança
    INSTALLMENTS = 1       # Flexibilização de parcelamento
    VALUE_BONUS = 2        # Bônus de baixo custo marginal (LED, kit, avaliação)
    PIX_DISCOUNT_FLOOR = 3 # Desconto Pix condicionado (travado em max_pix_discount_bps)


class BuyerProfile(str, Enum):
    UNDEFINED = "indefinido"
    NATURAL_AESTHETIC = "estetico_natural"
    ANALYTICAL_TECH = "analitico_tecnico"
    PRICE_SENSITIVE = "sensivel_preco"
    FAST_DECIDER = "apressado"


@dataclass
class BonusOption:
    id: str
    label: str
    cost_tier: int = 1


@dataclass
class Procedure:
    id: str
    slug: str
    name: str
    category: str
    anesthetic_prep_min: int
    active_exec_min: int
    cleanup_buffer_min: int
    required_room_type: str
    base_price_cents: int
    deposit_cents: int = 0
    required_device_type: Optional[str] = None
    requires_prior_eval: bool = False
    followup_days_min: Optional[int] = None
    followup_days_max: Optional[int] = None
    min_days_before_event: int = 0
    contraindications: List[str] = field(default_factory=list)
    pre_care_instructions: List[str] = field(default_factory=list)
    max_installments: int = 6
    max_pix_discount_bps: int = 500  # 500 bps = 5.00%
    bonus_options: List[BonusOption] = field(default_factory=list)
    is_active: bool = True
    version: int = 1


@dataclass
class ProcedurePackage:
    id: str
    slug: str
    name: str
    procedure_slugs_with_sessions: List[Tuple[str, int]]
    package_price_cents: int
    max_pix_discount_bps: int = 500
    max_installments: int = 10
    is_active: bool = True


@dataclass
class Professional:
    id: str
    name: str
    title: str
    council_register: str
    enabled_procedure_slugs: Set[str]
    # weekday 0=Mon..6=Sun -> list of ("HH:MM", "HH:MM")
    working_hours: Dict[int, List[Tuple[str, str]]]
    custom_exec_min: Dict[str, int] = field(default_factory=dict)
    is_active: bool = True


@dataclass
class Device:
    id: str
    name: str
    device_type: str
    ownership: DeviceOwnership
    is_active: bool = True


@dataclass
class DeviceAvailabilityWindow:
    device_id: str
    starts_at: datetime
    ends_at: datetime


@dataclass
class Room:
    id: str
    name: str
    room_type: str
    is_active: bool = True


@dataclass
class Appointment:
    id: str
    patient_id: str
    procedure_slug: str
    professional_id: str
    room_id: str
    patient_arrival_at: datetime
    exec_starts_at: datetime
    exec_ends_at: datetime
    room_free_at: datetime
    status: AppointmentStatus
    device_id: Optional[str] = None
    soft_hold_expires_at: Optional[datetime] = None
    deposit_payment_id: Optional[str] = None
    parent_appointment_id: Optional[str] = None
    cancellation_reason: Optional[str] = None


@dataclass
class TimeSlotCandidate:
    slot_token: str
    procedure_slug: str
    professional_id: str
    professional_name: str
    room_id: str
    device_id: Optional[str]
    patient_arrival_at: datetime
    exec_starts_at: datetime
    exec_ends_at: datetime
    room_free_at: datetime
    adjacency_score: float


@dataclass
class WaitlistEntry:
    id: str
    patient_id: str
    wa_id: str
    procedure_slug: str
    preferred_professional_id: Optional[str] = None
    status: str = "WAITING"


@dataclass
class PatientProfile:
    id: str
    wa_id: str
    full_name: Optional[str] = None
    buyer_profile: BuyerProfile = BuyerProfile.UNDEFINED
    known_fears: List[str] = field(default_factory=list)
    has_prior_evaluation: bool = False
    clinical_flags: Dict[str, object] = field(default_factory=dict)
    upcoming_event_date: Optional[date] = None
    upcoming_event_name: Optional[str] = None
    no_show_count: int = 0


@dataclass
class OfferOption:
    code: str
    label: str
    total_cents: int
    installments: int
    installment_cents: int
    discount_pct: float
    bonus_label: Optional[str] = None


@dataclass
class AuthorizedQuote:
    quote_id: str
    patient_id: str
    item_names: List[str]
    negotiation_level: NegotiationLevel
    base_total_cents: int
    deposit_cents: int
    offers: List[OfferOption]
    authorized_brl_cents: Set[int]
    authorized_discount_pcts: Set[float]
    valid_until: datetime


@dataclass
class StrategicStateVector:
    """Written asynchronously by System 2 (Reasoner) to Redis; read in <5ms by System 1 (Talker)."""

    conversation_id: str
    buyer_profile: BuyerProfile = BuyerProfile.UNDEFINED
    acoustic_emotion: str = "neutro"
    funnel_stage: str = "descoberta"
    detected_objection: Optional[str] = None
    trust_score: float = 0.5
    negotiation_level: NegotiationLevel = NegotiationLevel.VALUE_ANCHOR
    talker_directive: str = (
        "Acolher com naturalidade, descobrir o incômodo principal e evitar jogar preço seco antes de entender o objetivo."
    )
    tts_speed_multiplier: float = 1.0
    requires_human_handoff: bool = False
    updated_at: Optional[datetime] = None
