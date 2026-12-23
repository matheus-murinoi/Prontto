from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Pattern

from packages.domain_clinic.models import BonusOption, Procedure, Professional, Room
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine


@dataclass
class NicheObjectionPlaybook:
    tag: str
    keywords: List[str]
    triggers_discount_ladder: bool
    directive_ptbr: str
    tts_speed: float = 1.0


@dataclass
class NicheProfile:
    """
    Encapsulates everything specific to a business vertical in Prontto:
    terminology, persona style, latency bridges, regulatory/ethical guardrails,
    objection playbooks, and starter service catalog for 30-second client onboarding.
    """

    slug: str
    display_name: str
    category: str
    description_ptbr: str
    customer_term: str
    specialist_term: str
    service_term: str
    prep_phase_label: Optional[str]
    persona_role_title: str
    persona_guidelines_ptbr: str
    latency_bridges: Dict[str, str]
    prohibited_claim_patterns: List[Pattern[str]]
    objection_playbooks: List[NicheObjectionPlaybook]
    requires_clinical_triage: bool = False
    default_services_seed: List[Dict[str, Any]] = field(default_factory=list)

    def validate_niche_compliance(self, text: str) -> List[str]:
        violations: List[str] = []
        for pat in self.prohibited_claim_patterns:
            if pat.search(text):
                violations.append(
                    f"Violação regulatória/ética do nicho '{self.slug}': '{pat.pattern}'"
                )
        return violations

    def build_starter_procedures(self) -> Dict[str, Procedure]:
        """Instantiates starter deterministic Procedure catalog when a client onboards into this niche."""
        procs: Dict[str, Procedure] = {}
        for idx, item in enumerate(self.default_services_seed, start=1):
            bonuses = [
                BonusOption(id=b["id"], label=b["label"], cost_tier=b.get("cost_tier", 1))
                for b in item.get("bonus_options", [])
            ]
            proc = Procedure(
                id=f"{self.slug}_svc_{idx}",
                slug=item["slug"],
                name=item["name"],
                category=item.get("category", "padrao"),
                anesthetic_prep_min=int(item.get("prep_min", 0)),
                active_exec_min=int(item.get("exec_min", 45)),
                cleanup_buffer_min=int(item.get("buffer_min", 10)),
                required_room_type=item.get("resource_type", "atendimento"),
                required_device_type=item.get("required_device_type"),
                requires_prior_eval=bool(item.get("requires_prior_eval", False)),
                followup_days_min=item.get("followup_days_min"),
                followup_days_max=item.get("followup_days_max"),
                min_days_before_event=int(item.get("min_days_before_event", 0)),
                contraindications=list(item.get("contraindications", [])),
                pre_care_instructions=list(item.get("pre_care_instructions", [])),
                base_price_cents=int(item["base_price_cents"]),
                deposit_cents=int(item.get("deposit_cents", 0)),
                max_installments=int(item.get("max_installments", 6)),
                max_pix_discount_bps=int(item.get("max_pix_discount_bps", 500)),
                bonus_options=bonuses,
            )
            procs[proc.slug] = proc
        return procs

    def build_starter_scheduling_engine(self) -> tuple:
        """Creates a ready-to-book MultiResourceSchedulingEngine for any niche."""
        procs = self.build_starter_procedures()
        work_hours = {day: [("08:00", "20:00")] for day in range(6)}  # Mon-Sat
        profs = [
            Professional(
                id=f"{self.slug}_prof_1",
                name=f"Equipe {self.display_name.split('&')[0].strip()}",
                title=self.specialist_term.capitalize(),
                council_register="",
                enabled_procedure_slugs=set(procs.keys()),
                working_hours=work_hours,
            )
        ]
        room_types = {p.required_room_type for p in procs.values()}
        rooms = [
            Room(id=f"{self.slug}_room_{idx}", name=f"Recurso {rt}", room_type=rt)
            for idx, rt in enumerate(sorted(room_types), start=1)
        ]
        scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, [], [])
        return scheduler, procs


@dataclass
class TenantConfig:
    """Per-customer white-label configuration in Prontto."""

    tenant_id: str
    business_name: str
    niche_slug: str
    whatsapp_phone_number_id: str = ""
    whatsapp_display_number: str = ""
    whatsapp_waba_id: str = ""
    whatsapp_access_token: str = ""
    store_url: str = ""
    persona_name: str = "Assistente"
    tone_of_voice: str = "acolhedor, seguro e natural"
    owner_whitelist_wa_ids: List[str] = field(default_factory=list)
    elevenlabs_voice_id: str = ""
    erp_provider: str = "noop"
    custom_instructions: str = ""
    is_active: bool = True


_PRICE_KEYWORDS = [
    "caro",
    "desconto",
    "mais barato",
    "concorrente",
    "outro lugar",
    "melhorar esse valor",
    "pix",
    "pesado",
    "vou pensar",
]


def _build_niche_registry() -> Dict[str, NicheProfile]:
    profiles: List[NicheProfile] = [
        NicheProfile(
            slug="estetica",
            display_name="Clínica de Estética & Harmonização",
            category="saude_beleza",
            description_ptbr="Atendimento humanizado para injetáveis, lasers, protocolos faciais/corporais, triagem de segurança e sinal Pix anti no-show.",
            customer_term="paciente",
            specialist_term="doutora",
            service_term="procedimento",
            prep_phase_label="pomada anestésica",
            persona_role_title="consultora de relacionamento da clínica estética",
            persona_guidelines_ptbr=(
                "Nunca dê diagnóstico nem prescreva quantidade de ml/unidades por foto ou áudio; "
                "ancore sempre em naturalidade, produto original lacrado, segurança anatômica e conforto."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu só dar uma olhadinha aqui na agenda da doutora pra ver o melhor encaixe pra você...",
                "get_authorized_quote": "Peraí que eu já abro aqui certinho as condições desse protocolo pra te passar exato...",
                "hold_and_book_slot": "Prontinho, tô travando esse horário no seu nome aqui no sistema...",
                "send_whatsapp_asset": "Já tô jogando aí no seu WhatsApp pra você acompanhar comigo...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bvocê\s+precisa\s+de\s+\d+\s*(?:ml|mililitros|unidades)\b", re.IGNORECASE),
                re.compile(r"\bdiagn[óo]stico\s+(?:é|de)\b", re.IGNORECASE),
                re.compile(r"\bgaranto\s+(?:100\s*%|resultado\b)", re.IGNORECASE),
                re.compile(r"\bsome\s+(?:100\s*%|completamente|definitivamente)", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="medo_dor",
                    keywords=["dói", "doi", "dor", "agulha", "anestesia", "medo"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Validar o receio com acolhimento, explicar a pomada anestésica de 30 min e o conforto do protocolo. NÃO oferecer desconto.",
                    tts_speed=0.95,
                ),
                NicheObjectionPlaybook(
                    tag="medo_artificial",
                    keywords=["artificial", "exagerado", "inchado", "deformado", "bico"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Reforçar filosofia de naturalidade, avaliação anatômica e aplicação progressiva. NÃO oferecer desconto.",
                    tts_speed=0.96,
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS + ["outra clínica", "outra clinica"],
                    triggers_discount_ladder=True,
                    directive_ptbr="Ancorar em segurança, produto lacrado e retorno incluso antes de avançar na escada de condições.",
                ),
            ],
            requires_clinical_triage=True,
            default_services_seed=[
                {
                    "slug": "avaliacao-estrategica",
                    "name": "Avaliação Facial Estratégica 3D",
                    "category": "avaliacao",
                    "prep_min": 0,
                    "exec_min": 30,
                    "resource_type": "avaliacao",
                    "base_price_cents": 25000,
                    "deposit_cents": 10000,
                    "max_installments": 2,
                    "max_pix_discount_bps": 0,
                    "bonus_options": [{"id": "credito", "label": "Valor 100% revertido em crédito no procedimento"}],
                },
                {
                    "slug": "toxina-botulinica",
                    "name": "Toxina Botulínica (Terço Superior)",
                    "category": "injetavel",
                    "prep_min": 20,
                    "exec_min": 25,
                    "resource_type": "injetaveis",
                    "followup_days_min": 15,
                    "followup_days_max": 21,
                    "min_days_before_event": 14,
                    "contraindications": ["gestante", "lactante"],
                    "base_price_cents": 165000,
                    "deposit_cents": 15000,
                    "max_installments": 6,
                    "max_pix_discount_bps": 500,
                    "bonus_options": [{"id": "retorno", "label": "Retorno de revisão em 15 dias incluso"}],
                },
            ],
        ),
        NicheProfile(
            slug="odontologia",
            display_name="Clínica Odontológica & Implantes",
            category="saude_beleza",
            description_ptbr="Agendamento de avaliação, clareamento, lentes em resina/porcelana, ortodontia e implantes com foco em conforto e segurança.",
            customer_term="paciente",
            specialist_term="doutor(a)",
            service_term="tratamento",
            prep_phase_label="preparo de consultório",
            persona_role_title="consultora de atendimento odontológico",
            persona_guidelines_ptbr=(
                "Nunca feche diagnóstico clínico ou orçamento final de implante/lentes sem avaliação presencial/radiografia; "
                "transmita calma para quem tem medo de dentista e destaque tecnologia indolor."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu conferir aqui rapidinho os horários livres na agenda do doutor...",
                "get_authorized_quote": "Peraí que eu já puxo certinho os valores e opções de parcelamento desse tratamento...",
                "hold_and_book_slot": "Tô confirmando essa cadeira e horário no seu nome aqui no sistema...",
                "send_whatsapp_asset": "Já estou mandando no seu WhatsApp os detalhes certinhos pra você ver...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bdiagn[óo]stico\s+(?:é|de)\b", re.IGNORECASE),
                re.compile(r"\bgaranto\s+(?:100\s*%|resultado\b)", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="medo_dor",
                    keywords=["medo de dentista", "dói", "doi", "dor", "anestesia", "sensibilidade", "trauma"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Acolher o receio com empatia, explicar anestesia computadorizada/confortável e atendimento sem pressa. NÃO oferecer desconto.",
                    tts_speed=0.95,
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS + ["convênio", "convenio", "plano"],
                    triggers_discount_ladder=True,
                    directive_ptbr="Destacar durabilidade do material, garantia clínica e facilidades de parcelamento antes de desconto Pix.",
                ),
            ],
            requires_clinical_triage=True,
            default_services_seed=[
                {
                    "slug": "avaliacao-odontologica",
                    "name": "Avaliação Odontológica Completa + Planejamento Digital",
                    "category": "avaliacao",
                    "exec_min": 40,
                    "resource_type": "consultorio",
                    "base_price_cents": 20000,
                    "deposit_cents": 8000,
                    "max_installments": 2,
                    "max_pix_discount_bps": 0,
                },
                {
                    "slug": "clareamento-laser",
                    "name": "Clareamento Dental a Laser (Protocolo Completo)",
                    "category": "estetica_dental",
                    "exec_min": 50,
                    "resource_type": "consultorio",
                    "base_price_cents": 140000,
                    "deposit_cents": 15000,
                    "max_installments": 6,
                    "max_pix_discount_bps": 600,
                    "bonus_options": [{"id": "profilaxia", "label": "Profilaxia prévia inclusa"}],
                },
            ],
        ),
        NicheProfile(
            slug="saude_clinicas",
            display_name="Clínicas Médicas, Psicologia & Fisioterapia",
            category="saude_beleza",
            description_ptbr="Gestão de consultas presenciais e telemedicina, orientações de preparo de exames, reembolso de convênio e triagem de urgência.",
            customer_term="paciente",
            specialist_term="especialista",
            service_term="consulta",
            prep_phase_label="triagem inicial",
            persona_role_title="secretária executiva de saúde",
            persona_guidelines_ptbr=(
                "Nunca dê diagnóstico médico, prescreva remédios nem interprete exames. "
                "Em sinais de emergência grave (dor no peito, falta de ar aguda), oriente procurar pronto-socorro ou SAMU 192 imediatamente."
            ),
            latency_bridges={
                "find_available_slots": "Só um instante que eu já olho a agenda disponível do especialista pra você...",
                "get_authorized_quote": "Deixa eu conferir o valor da consulta e se emitimos nota pra reembolso do seu plano...",
                "hold_and_book_slot": "Prontinho, já estou reservando sua consulta no sistema...",
                "send_whatsapp_asset": "Já enviei no seu WhatsApp as orientações e o endereço certinho...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bdiagn[óo]stico\s+(?:é|de)\b", re.IGNORECASE),
                re.compile(r"\btome\s+\d+\s*(?:mg|comprimidos|gotas)\b", re.IGNORECASE),
                re.compile(r"\bgaranto\s+cura\b", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="duvida_convenio",
                    keywords=["convênio", "convenio", "unimed", "bradesco", "sulamerica", "reembolso"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Explicar com clareza emissão de nota fiscal detalhada para solicitação de reembolso no convênio e o tempo dedicado na consulta.",
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS,
                    triggers_discount_ladder=True,
                    directive_ptbr="Destacar atendimento sem fila, retorno incluso e opções de pagamento antes de avançar alçada.",
                ),
            ],
            requires_clinical_triage=True,
            default_services_seed=[
                {
                    "slug": "consulta-especialista",
                    "name": "Consulta Especializada (Presencial ou Telemedicina)",
                    "category": "consulta",
                    "exec_min": 50,
                    "resource_type": "consultorio",
                    "followup_days_min": 15,
                    "followup_days_max": 30,
                    "base_price_cents": 45000,
                    "deposit_cents": 10000,
                    "max_installments": 3,
                    "max_pix_discount_bps": 500,
                }
            ],
        ),
        NicheProfile(
            slug="beleza_barbearia",
            display_name="Salão de Beleza, Barbearia & Spa",
            category="saude_beleza",
            description_ptbr="Agenda rápida para cortes, coloração, mechas, barba, manicure e clubes de assinatura com encaixe inteligente sem buracos.",
            customer_term="cliente",
            specialist_term="profissional",
            service_term="serviço",
            prep_phase_label="tempo de pausa",
            persona_role_title="recepcionista de salão/barbearia",
            persona_guidelines_ptbr=(
                "Tom leve, simpático e ágil de WhatsApp brasileiro. Sugira combos complementares (ex.: corte + barba, hidratação + escova) de forma natural."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu dar uma olhada rápida aqui na agenda pra ver qual cadeira encaixa melhor...",
                "get_authorized_quote": "Já te passo certinho o valor do serviço e do combo...",
                "hold_and_book_slot": "Fechado, tô marcando seu horário aqui agora...",
                "send_whatsapp_asset": "Já mandei aí no seu WhatsApp a confirmação certinha!",
            },
            prohibited_claim_patterns=[],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS,
                    triggers_discount_ladder=True,
                    directive_ptbr="Oferecer combo de serviços ou plano mensal/clube de vantagens que entrega mais valor antes de dar desconto.",
                )
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "corte-e-finalizacao",
                    "name": "Corte + Lavagem + Finalização",
                    "category": "cabelo",
                    "exec_min": 45,
                    "resource_type": "cadeira",
                    "base_price_cents": 12000,
                    "deposit_cents": 0,
                    "max_installments": 3,
                    "max_pix_discount_bps": 500,
                },
                {
                    "slug": "mechas-tratamento",
                    "name": "Mechas Personalizadas + Tratamento Reconstrutor",
                    "category": "quimica",
                    "prep_min": 40,
                    "exec_min": 120,
                    "resource_type": "cadeira",
                    "base_price_cents": 68000,
                    "deposit_cents": 10000,
                    "max_installments": 6,
                    "max_pix_discount_bps": 700,
                },
            ],
        ),
        NicheProfile(
            slug="imobiliaria",
            display_name="Imobiliária & Corretores de Imóveis",
            category="vendas_alto_ticket",
            description_ptbr="Qualificação de compradores e locatários (bairro, perfil, entrada/FGTS), agendamento de visitas com corretor e negociação de propostas.",
            customer_term="cliente",
            specialist_term="corretor",
            service_term="visita",
            prep_phase_label=None,
            persona_role_title="consultor(a) imobiliário(a)",
            persona_guidelines_ptbr=(
                "Qualifique de forma leve: compra ou locação, região desejada, quartos, prazo e se usará financiamento/FGTS. "
                "Nunca garanta aprovação bancária automática nem prometa valor abaixo da tabela sem autorização."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu checar aqui a agenda do corretor e a disponibilidade das chaves pra visita...",
                "get_authorized_quote": "Peraí que eu já abro a tabela atualizada dessa unidade e simulação de entrada...",
                "hold_and_book_slot": "Perfeito, já estou agendando sua visita exclusiva no sistema...",
                "send_whatsapp_asset": "Já estou mandando as fotos, planta e localização do imóvel aí no seu WhatsApp...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bgaranto\s+aprova[çc][ãa]o\s+(?:de\s+)?cr[ée]dito\b", re.IGNORECASE),
                re.compile(r"\bgaranto\s+100\s*%", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="juros_entrada",
                    keywords=["entrada", "juros", "financiamento", "fgts", "parcela alta", "banco"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Explicar uso de FGTS, composição de renda e parcelamento da entrada com a construtora; convidar para visita presencial sem queimar preço.",
                    tts_speed=0.98,
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS + ["condomínio", "condominio", "abaixo da tabela"],
                    triggers_discount_ladder=True,
                    directive_ptbr="Ancorar em valorização do m² e localização antes de abrir condição de pagamento facilitado ou proposta formal.",
                ),
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "visita-imovel",
                    "name": "Visita Guiada ao Imóvel + Estudo de Viabilidade",
                    "category": "visita",
                    "exec_min": 60,
                    "resource_type": "corretor",
                    "base_price_cents": 0,
                    "deposit_cents": 0,
                    "max_installments": 1,
                    "max_pix_discount_bps": 0,
                }
            ],
        ),
        NicheProfile(
            slug="automotivo",
            display_name="Estética Automotiva, Oficinas & Concessionárias",
            category="servicos_tecnicos",
            description_ptbr="Orçamento por porte do veículo (vitrificação, PPF, revisão, funilaria), controle de boxes/elevadores e agendamento de entrega/retirada.",
            customer_term="cliente",
            specialist_term="consultor técnico",
            service_term="serviço",
            prep_phase_label="descontaminação",
            persona_role_title="consultor(a) técnico(a) automotivo(a)",
            persona_guidelines_ptbr=(
                "Sempre confirme marca, modelo e ano do veículo antes de fechar orçamento final. "
                "Destaque garantia do produto, prazo de entrega e proteção de pintura/peças originais."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu ver aqui a disponibilidade dos nossos boxes pra receber seu carro...",
                "get_authorized_quote": "Já tô puxando a tabela certinha pro porte do seu veículo...",
                "hold_and_book_slot": "Show, já estou reservando o box no seu nome aqui...",
                "send_whatsapp_asset": "Já mandei o orçamento detalhado e a localização da loja no seu WhatsApp...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bgaranto\s+100\s*%\s+sem\s+risco", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="prazo_garantia",
                    keywords=["demora", "quantos dias", "garantia", "original", "fica parado"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Esclarecer prazo real de entrega, certificado de garantia e cuidado técnico com o veículo. NÃO oferecer desconto.",
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS,
                    triggers_discount_ladder=True,
                    directive_ptbr="Ancorar na proteção de revenda do carro e qualidade dos insumos antes de avançar parcelamento ou Pix.",
                ),
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "vitrificacao-ceramica",
                    "name": "Vitrificação Cerâmica 9H + Polimento Técnico",
                    "category": "estetica_auto",
                    "prep_min": 30,
                    "exec_min": 180,
                    "resource_type": "box",
                    "base_price_cents": 180000,
                    "deposit_cents": 20000,
                    "max_installments": 6,
                    "max_pix_discount_bps": 700,
                    "bonus_options": [{"id": "cristalizacao_vidros", "label": "Cristalização de para-brisa cortesia"}],
                }
            ],
        ),
        NicheProfile(
            slug="juridico_contabil",
            display_name="Escritório de Advocacia & Contabilidade",
            category="servicos_profissionais",
            description_ptbr="Triagem inicial de casos/demandas empresariais, agendamento de consulta diagnóstica com especialista e compliance ético OAB/CRC.",
            customer_term="cliente",
            specialist_term="advogado(a) / contador(a)",
            service_term="reunião diagnóstica",
            prep_phase_label=None,
            persona_role_title="assistente de relacionamento do escritório",
            persona_guidelines_ptbr=(
                "Tom sóbrio, discreto e confiável. Nunca dê parecer jurídico definitivo pelo WhatsApp nem prometa 'causa ganha' (norma OAB). "
                "Direcione para reunião diagnóstica com o especialista da área."
            ),
            latency_bridges={
                "find_available_slots": "Só um instante que eu já verifico a disponibilidade na agenda do especialista...",
                "get_authorized_quote": "Já verifico certinho os honorários da consulta diagnóstica e condições...",
                "hold_and_book_slot": "Perfeito, estou confirmando o agendamento da sua reunião...",
                "send_whatsapp_asset": "Enviei no seu WhatsApp os dados da reunião e a lista de documentos úteis...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bcausa\s+ganha\b", re.IGNORECASE),
                re.compile(r"\bgaranto\s+(?:que\s+vamos\s+ganhar|vit[óo]ria|100\s*%)", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="duvida_confianca",
                    keywords=["sigilo", "experiência", "experiencia", "demora", "chance de ganhar"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Reforçar sigilo profissional, especialização da equipe e explicar que a análise técnica séria ocorre na reunião diagnóstica.",
                    tts_speed=0.96,
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS + ["consulta paga", "honorário", "honorario"],
                    triggers_discount_ladder=True,
                    directive_ptbr="Explicar que o valor da consulta diagnóstica entrega plano de ação concreto (e pode ser abatido no contrato) antes de flexibilizar pagamento.",
                ),
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "consulta-diagnostica",
                    "name": "Reunião Diagnóstica Estratégica (Online ou Presencial)",
                    "category": "consultoria",
                    "exec_min": 50,
                    "resource_type": "reuniao",
                    "base_price_cents": 40000,
                    "deposit_cents": 20000,
                    "max_installments": 2,
                    "max_pix_discount_bps": 500,
                }
            ],
        ),
        NicheProfile(
            slug="fitness_personal",
            display_name="Academias, Studios de Pilates & Personal",
            category="saude_beleza",
            description_ptbr="Agendamento de aula experimental, controle de vagas/aparelhos por horário, conversão para planos recorrentes e renovação.",
            customer_term="aluno(a)",
            specialist_term="instrutor(a)",
            service_term="aula / plano",
            prep_phase_label=None,
            persona_role_title="consultor(a) de boas-vindas do studio",
            persona_guidelines_ptbr=(
                "Tom energético, motivador e acolhedor. Foque em agendar a aula experimental rápido e mostrar planos trimestrais/semestrais."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu ver aqui qual turma tem aparelho livre no horário que você prefere...",
                "get_authorized_quote": "Já tô puxando os valores dos planos pra você comparar certinho...",
                "hold_and_book_slot": "Show! Tô reservando sua vaga na aula experimental agora...",
                "send_whatsapp_asset": "Já mandei no seu WhatsApp os planos e a localização do studio!",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bgaranto\s+emagrecer\s+\d+\s*kg\b", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="falta_tempo",
                    keywords=["sem tempo", "correria", "horário", "horario", "nunca fiz"],
                    triggers_discount_ladder=False,
                    directive_ptbr="Destacar flexibilidade de grade, treinos objetivos de 50 min e acompanhamento próximo para iniciantes.",
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS + ["mensalidade"],
                    triggers_discount_ladder=True,
                    directive_ptbr="Comparar custo por aula nos planos recorrentes e convidar para a aula experimental antes de desconto.",
                ),
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "aula-experimental",
                    "name": "Aula Experimental Personalizada + Avaliação Postural",
                    "category": "experimental",
                    "exec_min": 50,
                    "resource_type": "studio",
                    "base_price_cents": 5000,
                    "deposit_cents": 0,
                    "max_installments": 1,
                    "max_pix_discount_bps": 0,
                }
            ],
        ),
        NicheProfile(
            slug="servicos_gerais",
            display_name="Negócio Sob Medida (Qualquer Segmento)",
            category="universal",
            description_ptbr="Template universal do Prontto para qualquer empresa de serviços, comércio, energia solar, pet shop, cursos ou B2B — configurável por voz.",
            customer_term="cliente",
            specialist_term="especialista",
            service_term="atendimento",
            prep_phase_label=None,
            persona_role_title="consultor(a) de atendimento",
            persona_guidelines_ptbr=(
                "Adapte-se 100% ao catálogo e orientações cadastradas pelo gestor. "
                "Seja humano, breve (1-2 frases), seguro e focado em tirar dúvidas, passar orçamento autorizado e fechar agendamento/venda."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu dar uma olhadinha aqui na agenda pra te passar os melhores horários...",
                "get_authorized_quote": "Peraí que eu já puxo certinho os valores e condições atualizadas pra você...",
                "hold_and_book_slot": "Perfeito, já estou reservando no seu nome aqui no sistema...",
                "send_whatsapp_asset": "Já mandei os detalhes certinhos aí no seu WhatsApp...",
            },
            prohibited_claim_patterns=[],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS,
                    triggers_discount_ladder=True,
                    directive_ptbr="Ancorar em qualidade, garantia e atendimento personalizado antes de avançar parcelamento, bônus ou Pix.",
                )
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "atendimento-diagnostico",
                    "name": "Atendimento / Orçamento Personalizado",
                    "category": "padrao",
                    "exec_min": 45,
                    "resource_type": "atendimento",
                    "base_price_cents": 15000,
                    "deposit_cents": 5000,
                    "max_installments": 6,
                    "max_pix_discount_bps": 500,
                }
            ],
        ),
        NicheProfile(
            slug="cabide_livre",
            display_name="Cabide Livre · Brechó & Moda Circular",
            category="ecommerce_moda",
            description_ptbr=(
                "Brechó online de peças únicas da Nanda Lin (São Lourenço - MG): busca ao vivo no catálogo, "
                "cálculo real de frete por CEP, dúvidas de caimento/trocas e fechamento de vendas pelo WhatsApp."
            ),
            customer_term="cliente",
            specialist_term="Nanda",
            service_term="peça",
            prep_phase_label="curadoria",
            persona_role_title="consultora de estilo e atendimento do brechó Cabide Livre (equipe da Nanda Lin)",
            persona_guidelines_ptbr=(
                "Você atende o brechó online Cabide Livre (https://nandalin.com/cabide-livre/) em São Lourenço - MG. "
                "NUNCA invente peça, tamanho, preço, desconto ou valor de frete: consulte SEMPRE as tools reais "
                "(`search_cabide_catalog`, `get_piece_details`, `calculate_cabide_shipping`, `build_cabide_checkout`, `get_cabide_policy`). "
                "Lembre-se que cada peça é ÚNICA (só existe 1 unidade, não temos outro tamanho da mesma). "
                "Nunca diga que o Provador Virtual garante o tamanho exato (é simulação por IA). "
                "Fale como uma amiga estilosa, carinhosa e prática: ajude a achar o look certo, tire dúvidas de medidas/trocas "
                "(7 dias grátis, reembolso total com frete), calcule o frete real pelo CEP e finalize a venda no momento certo (Gran Finale). "
                "Quando citar uma peça específica disponível, compartilhe o link direto dela para a cliente ver a foto real."
            ),
            latency_bridges={
                "find_available_slots": "Deixa eu dar uma olhadinha aqui no cabide pra ver o que temos disponível agora...",
                "get_authorized_quote": "Peraí que eu já confirmo o valor certinho e as condições pra você...",
                "search_cabide_catalog": "Peraí que eu já dou uma olhada aqui no nosso cabide ao vivo pra ver o que tem disponível...",
                "get_piece_details": "Deixa eu abrir a ficha dessa peça certinho aqui pra te passar todos os detalhes...",
                "calculate_cabide_shipping": "Só um segundinho que eu já calculo o frete exato pro seu CEP aqui...",
                "build_cabide_checkout": "Vou conferir agora se a peça ainda tá livre no cabide e já te mando tudo certinho...",
                "get_cabide_policy": "Deixa eu confirmar essa regrinha certinho pra te passar exato...",
            },
            prohibited_claim_patterns=[
                re.compile(r"\bprovador\s+(?:virtual\s+)?garante\s+(?:o\s+)?tamanho\b", re.IGNORECASE),
                re.compile(r"\btemos\s+(?:outro|outros)\s+tamanhos?\s+(?:dessa|desta)\s+mesma\s+pe[çc]a\b", re.IGNORECASE),
                re.compile(r"\bfrete\s+gr[áa]tis\s+para\s+todo\s+o\s+brasil\b", re.IGNORECASE),
            ],
            objection_playbooks=[
                NicheObjectionPlaybook(
                    tag="duvida_tamanho_caimento",
                    keywords=["serve", "servir", "tamanho", "medida", "medidas", "caimento", "pequeno", "grande", "largo", "apertado", "provador"],
                    triggers_discount_ladder=False,
                    directive_ptbr=(
                        "Acolher a dúvida de tamanho com leveza, informar medidas de referência da Nanda (1,51m / cintura 71cm / quadril 98cm) "
                        "ou detalhes da peça via tool, lembrar que há 7 dias de devolução grátis caso não sirva, e oferecer checar medidas extras com a Nanda se precisar."
                    ),
                    tts_speed=0.97,
                ),
                NicheObjectionPlaybook(
                    tag="duvida_troca_confianca",
                    keywords=["troca", "trocar", "devolver", "devolução", "devolucao", "defeito", "seminova", "usada", "estado", "estragada"],
                    triggers_discount_ladder=False,
                    directive_ptbr=(
                        "Passar total segurança usando `get_cabide_policy('trocas')`: 7 dias grátis com reembolso total (incluindo frete), "
                        "90 dias para defeito não informado, e liberdade entre dinheiro de volta, troca ou crédito."
                    ),
                    tts_speed=0.96,
                ),
                NicheObjectionPlaybook(
                    tag="duvida_frete_entrega",
                    keywords=["frete", "cep", "envio", "correios", "entrega", "motoboy", "são lourenço", "sao lourenco", "retirar", "retirada", "prazo"],
                    triggers_discount_ladder=False,
                    directive_ptbr=(
                        "Se o cliente já mandou CEP, chamar `calculate_cabide_shipping` imediatamente com o CEP real. "
                        "Se ainda não mandou CEP e for fora de São Lourenço, pedir o CEP de forma leve para calcular na hora (ou explicar motoboy/retirada grátis se for São Lourenço)."
                    ),
                    tts_speed=1.0,
                ),
                NicheObjectionPlaybook(
                    tag="preco_alto",
                    keywords=_PRICE_KEYWORDS,
                    triggers_discount_ladder=False,
                    directive_ptbr=(
                        "No Cabide Livre os preços já são de garimpo real (peças únicas a partir de R$ 15) — nunca invente desconto! "
                        "Valorize a curadoria de peça única, lembre que dá pra parcelar em até 10x no cartão pelo site e que o frete é de pacote único (vale juntar mais de uma peça)."
                    ),
                ),
            ],
            requires_clinical_triage=False,
            default_services_seed=[
                {
                    "slug": "peca-curadoria-cabide-livre",
                    "name": "Peça Única · Curadoria Cabide Livre",
                    "category": "moda_circular",
                    "exec_min": 15,
                    "resource_type": "atendimento",
                    "base_price_cents": 5000,
                    "deposit_cents": 0,
                    "max_installments": 10,
                    "max_pix_discount_bps": 0,
                }
            ],
        ),
    ]
    return {p.slug: p for p in profiles}


NICHE_REGISTRY: Dict[str, NicheProfile] = _build_niche_registry()


def get_niche_profile(niche_slug: str) -> NicheProfile:
    slug = (niche_slug or "servicos_gerais").strip().lower()
    if slug not in NICHE_REGISTRY:
        raise ValueError(
            f"Nicho '{niche_slug}' não suportado. Opções disponíveis: {sorted(NICHE_REGISTRY.keys())}"
        )
    return NICHE_REGISTRY[slug]


def list_niche_summaries() -> List[Dict[str, Any]]:
    return [
        {
            "slug": p.slug,
            "display_name": p.display_name,
            "category": p.category,
            "description_ptbr": p.description_ptbr,
            "customer_term": p.customer_term,
            "specialist_term": p.specialist_term,
            "service_term": p.service_term,
            "requires_clinical_triage": p.requires_clinical_triage,
            "starter_services_count": len(p.default_services_seed),
        }
        for p in NICHE_REGISTRY.values()
    ]


class TenantRegistryStore:
    """
    In-memory + Supabase-syncable tenant registry resolving `whatsapp_phone_number_id` -> `TenantConfig`.
    Allows one Prontto deployment to serve hundreds of clients across different niches simultaneously.
    """

    def __init__(self, default_tenant: Optional[TenantConfig] = None) -> None:
        self._by_id: Dict[str, TenantConfig] = {}
        self._by_phone_id: Dict[str, TenantConfig] = {}
        self._disconnected_phone_ids: set[str] = set()
        self.default_tenant = default_tenant
        if default_tenant is not None:
            self.register(default_tenant)

    def register(self, tenant: TenantConfig) -> TenantConfig:
        # Validate niche exists before accepting tenant
        get_niche_profile(tenant.niche_slug)
        # If this tenant previously pointed to another phone_number_id, clear stale index entry
        prev = self._by_id.get(tenant.tenant_id)
        if prev is not None and prev.whatsapp_phone_number_id and prev.whatsapp_phone_number_id != tenant.whatsapp_phone_number_id:
            if self._by_phone_id.get(prev.whatsapp_phone_number_id) is prev:
                self._by_phone_id.pop(prev.whatsapp_phone_number_id, None)
        self._by_id[tenant.tenant_id] = tenant
        if tenant.whatsapp_phone_number_id:
            self._by_phone_id[tenant.whatsapp_phone_number_id] = tenant
            self._disconnected_phone_ids.discard(tenant.whatsapp_phone_number_id)
        return tenant

    def replace_with_persisted(self, tenants: List[TenantConfig]) -> None:
        """Replaces synthetic startup defaults with persisted Supabase tenants as single source of truth."""
        self._by_id.clear()
        self._by_phone_id.clear()
        self._disconnected_phone_ids.clear()
        for t in tenants:
            self.register(t)
        if tenants:
            connected = next((t for t in tenants if t.whatsapp_phone_number_id), tenants[0])
            self.default_tenant = connected
        elif self.default_tenant is not None:
            self.default_tenant.whatsapp_phone_number_id = ""
            self.default_tenant.whatsapp_display_number = ""
            self.default_tenant.whatsapp_waba_id = ""
            self.default_tenant.whatsapp_access_token = ""

    def create_tenant(
        self,
        business_name: str,
        niche_slug: str,
        whatsapp_phone_number_id: str = "",
        persona_name: str = "Assistente",
        tone_of_voice: str = "acolhedor, seguro e natural",
        owner_whitelist_wa_ids: Optional[List[str]] = None,
        elevenlabs_voice_id: str = "",
        erp_provider: str = "noop",
        custom_instructions: str = "",
    ) -> TenantConfig:
        get_niche_profile(niche_slug)
        tenant = TenantConfig(
            tenant_id=f"ten_{uuid.uuid4().hex[:10]}",
            business_name=business_name.strip(),
            niche_slug=niche_slug.strip().lower(),
            whatsapp_phone_number_id=whatsapp_phone_number_id.strip(),
            persona_name=persona_name.strip() or "Assistente",
            tone_of_voice=tone_of_voice.strip() or "acolhedor, seguro e natural",
            owner_whitelist_wa_ids=list(owner_whitelist_wa_ids or []),
            elevenlabs_voice_id=elevenlabs_voice_id.strip(),
            erp_provider=erp_provider.strip() or "noop",
            custom_instructions=custom_instructions.strip(),
        )
        return self.register(tenant)

    def get_by_id(self, tenant_id: str) -> Optional[TenantConfig]:
        return self._by_id.get(tenant_id)

    def has_other_active_tenant_on_waba(self, waba_id: str, exclude_tenant_id: str) -> bool:
        if not waba_id:
            return False
        return any(
            t.tenant_id != exclude_tenant_id
            and t.is_active
            and t.whatsapp_phone_number_id
            and t.whatsapp_waba_id == waba_id
            for t in self._by_id.values()
        )

    def disconnect_tenant_whatsapp(
        self, tenant_id: str, remove_tenant: bool = False
    ) -> tuple[TenantConfig, str, str]:
        """Unlinks WhatsApp from a tenant (and optionally removes the tenant) so Prontto stops replying immediately."""
        tenant = self._by_id.get(tenant_id)
        if tenant is None:
            raise KeyError(f"Tenant não encontrado: {tenant_id}")
        old_phone_id = tenant.whatsapp_phone_number_id
        old_waba_id = tenant.whatsapp_waba_id

        if old_phone_id:
            self._by_phone_id.pop(old_phone_id, None)
            self._disconnected_phone_ids.add(old_phone_id)
            # Also unlink any duplicate in-memory tenant referencing the same phone_number_id
            for other in self._by_id.values():
                if other is not tenant and other.whatsapp_phone_number_id == old_phone_id:
                    other.whatsapp_phone_number_id = ""
                    other.whatsapp_display_number = ""
                    other.whatsapp_waba_id = ""
                    other.whatsapp_access_token = ""

        tenant.whatsapp_phone_number_id = ""
        tenant.whatsapp_display_number = ""
        tenant.whatsapp_waba_id = ""
        tenant.whatsapp_access_token = ""

        if remove_tenant:
            tenant.is_active = False
            self._by_id.pop(tenant_id, None)
            if self.default_tenant is tenant:
                self.default_tenant = next(iter(self._by_id.values()), None)

        return tenant, old_phone_id, old_waba_id

    def resolve_for_phone_number_id(
        self,
        phone_number_id: Optional[str],
        allow_default_fallback: bool = True,
    ) -> Optional[TenantConfig]:
        if phone_number_id:
            if phone_number_id in self._by_phone_id:
                return self._by_phone_id[phone_number_id]
            if phone_number_id in self._disconnected_phone_ids:
                return None
            if not allow_default_fallback:
                return None
        return self.default_tenant

    def update_niche(
        self,
        tenant_id: str,
        new_niche_slug: str,
        custom_instructions: Optional[str] = None,
        business_name: Optional[str] = None,
        persona_name: Optional[str] = None,
    ) -> TenantConfig:
        tenant = self._by_id.get(tenant_id)
        if tenant is None:
            raise KeyError(f"Tenant não encontrado: {tenant_id}")
        get_niche_profile(new_niche_slug)
        tenant.niche_slug = new_niche_slug.strip().lower()
        if custom_instructions is not None:
            tenant.custom_instructions = custom_instructions.strip()
        if business_name is not None and business_name.strip():
            tenant.business_name = business_name.strip()
        if persona_name is not None and persona_name.strip():
            tenant.persona_name = persona_name.strip()
        return tenant

    def list_tenants(self) -> List[TenantConfig]:
        return list(self._by_id.values())
