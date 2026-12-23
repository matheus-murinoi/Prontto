from __future__ import annotations

import asyncio
import unittest
from datetime import datetime
from typing import Any, Dict, List

from apps.reasoner_worker.worker import ReasonerSidecar
from apps.voice_worker.agent import PronttoTalkerPipeline
from apps.whatsapp_gateway.main import WhatsAppGatewayService
from apps.whatsapp_gateway.orchestrator import PronttoOmnimodalOrchestrator
from packages.ai_providers import ReasonerLLMClient, TalkerLLMClient
from packages.domain_clinic.models import NegotiationLevel
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory import (
    BiTemporalKnowledgeStore,
    BufferedInboundChunk,
    PatientDossierStore,
    WorkingMemoryStore,
)
from packages.niches import (
    NICHE_REGISTRY,
    TenantRegistryStore,
    get_niche_profile,
    list_niche_summaries,
)


class TestPronttoMultiNiche(unittest.TestCase):
    def test_all_nine_niches_registered_with_valid_catalogs_and_bridges(self):
        summaries = list_niche_summaries()
        self.assertEqual(len(summaries), 10)
        expected = {
            "estetica",
            "odontologia",
            "saude_clinicas",
            "beleza_barbearia",
            "imobiliaria",
            "automotivo",
            "juridico_contabil",
            "fitness_personal",
            "servicos_gerais",
            "cabide_livre",
        }
        self.assertEqual(set(NICHE_REGISTRY.keys()), expected)

        for slug in expected:
            niche = get_niche_profile(slug)
            sched, starter = niche.build_starter_scheduling_engine()
            self.assertGreaterEqual(len(starter), 1, f"Nicho {slug} sem catálogo inicial")
            first_slug = next(iter(starter.keys()))
            slots = sched.find_available_slots(
                first_slug,
                datetime(2026, 12, 24, 9, 0),
                datetime(2026, 12, 24, 18, 0),
                now=datetime(2026, 12, 24, 8, 0),
            )
            self.assertGreater(len(slots), 0, f"Nicho {slug} sem horários gerados no starter engine")
            self.assertIn("find_available_slots", niche.latency_bridges)
            self.assertIn("get_authorized_quote", niche.latency_bridges)

        from apps.whatsapp_gateway.web_app import PRONTTO_WEB_HTML

        self.assertIn("Prontto", PRONTTO_WEB_HTML)
        self.assertIn("/api/v1/sandbox/chat", PRONTTO_WEB_HTML)
        self.assertIn("/api/v1/sandbox/audio", PRONTTO_WEB_HTML)

        with self.assertRaises(ValueError):
            get_niche_profile("nicho_inexistente")

    def test_niche_specific_compliance_and_reasoner_playbooks(self):
        async def _run():
            memory = WorkingMemoryStore()
            reasoner = ReasonerSidecar(memory)

            # 1. Imobiliária: 'entrada/FGTS' objection does NOT burn price discount (stays Level 0)
            st_imob = await reasoner.analyze_turn_and_update_state(
                "conv_imob",
                "Quero comprar mas acho que minha entrada e os juros do financiamento vão ficar altos.",
                niche_slug="imobiliaria",
            )
            self.assertEqual(st_imob.detected_objection, "juros_entrada")
            self.assertEqual(st_imob.negotiation_level, NegotiationLevel.VALUE_ANCHOR)
            self.assertIn("FGTS", st_imob.talker_directive)

            # Imobiliária compliance blocks credit-approval guarantees
            imob = get_niche_profile("imobiliaria")
            self.assertGreater(len(imob.validate_niche_compliance("Eu garanto aprovação de crédito no banco!")), 0)

            # 2. Jurídico/OAB compliance blocks 'causa ganha'
            jur = get_niche_profile("juridico_contabil")
            self.assertGreater(len(jur.validate_niche_compliance("Pode ficar tranquilo que isso é causa ganha.")), 0)
            self.assertEqual(len(jur.validate_niche_compliance("Na reunião diagnóstica o advogado analisa os documentos.")), 0)

            # 3. Automotivo: 'garantia/quantos dias' stays Level 0 and uses box terminology
            st_auto = await reasoner.analyze_turn_and_update_state(
                "conv_auto",
                "Quantos dias o carro fica parado e qual a garantia da vitrificação?",
                niche_slug="automotivo",
            )
            self.assertEqual(st_auto.detected_objection, "prazo_garantia")
            self.assertEqual(st_auto.negotiation_level, NegotiationLevel.VALUE_ANCHOR)

            # 4. Talker pipeline adapts prompt & latency bridges per niche
            talker = PronttoTalkerPipeline(
                memory=memory, clinic_name="Prime Imóveis", niche_slug="imobiliaria", persona_name="Camila"
            )
            prompt = talker.build_talker_system_prompt(st_imob)
            self.assertIn("Prime Imóveis", prompt)
            self.assertIn("corretor", prompt)
            self.assertIn("chaves", talker.get_latency_bridge("find_available_slots"))

        asyncio.run(_run())

    def test_multi_tenant_routing_and_live_niche_switching(self):
        async def _run():
            store = TenantRegistryStore()
            t_imob = store.create_tenant(
                business_name="Prime Imóveis SP",
                niche_slug="imobiliaria",
                whatsapp_phone_number_id="phone_imob_01",
                persona_name="Rafael",
            )
            t_barb = store.create_tenant(
                business_name="Barbearia Navalha",
                niche_slug="beleza_barbearia",
                whatsapp_phone_number_id="phone_barb_02",
                persona_name="Léo",
            )

            self.assertEqual(store.resolve_for_phone_number_id("phone_imob_01").niche_slug, "imobiliaria")
            self.assertEqual(store.resolve_for_phone_number_id("phone_barb_02").niche_slug, "beleza_barbearia")

            # Switch tenant niche dynamically (e.g. client changes vertical on onboarding)
            store.update_niche(t_barb.tenant_id, "automotivo", custom_instructions="Foco em PPF premium")
            self.assertEqual(store.get_by_id(t_barb.tenant_id).niche_slug, "automotivo")

            # Verify WhatsAppGatewayService propagates metadata.phone_number_id into BufferedInboundChunk
            captured_chunks: List[BufferedInboundChunk] = []

            async def _on_flush(wa_id, chunks):
                captured_chunks.extend(chunks)

            gw = WhatsAppGatewayService(
                memory=WorkingMemoryStore(),
                wa_client=WhatsAppCloudClient(WhatsAppConfig("p", "t")),
                pix_client=PixGatewayClient(),
                on_patient_turn_ready=_on_flush,
                debounce_short_sec=0.04,
                debounce_normal_sec=0.04,
            )
            await gw.handle_whatsapp_webhook(
                {
                    "entry": [
                        {
                            "changes": [
                                {
                                    "value": {
                                        "metadata": {"phone_number_id": "phone_imob_01"},
                                        "messages": [
                                            {
                                                "from": "5511977770001",
                                                "id": "m_1",
                                                "type": "text",
                                                "text": {"body": "Quero visitar o apartamento de 3 quartos"},
                                            }
                                        ],
                                    }
                                }
                            ]
                        }
                    ]
                }
            )
            await asyncio.sleep(0.09)
            self.assertEqual(len(captured_chunks), 1)
            self.assertEqual(captured_chunks[0].phone_number_id, "phone_imob_01")

            # Verify PronttoOmnimodalOrchestrator dynamically switches niche per tenant turn
            sent: List[Dict[str, Any]] = []
            wa = WhatsAppCloudClient(
                WhatsAppConfig("phone_imob_01", "tok"),
                on_post_json=lambda ep, pl: asyncio.sleep(0, result=sent.append(pl) or {"ok": True}),
            )

            async def _mock_llm(url, headers, payload, timeout):
                sys_msg = payload["messages"][0]["content"]
                if "Prime Imóveis SP" in sys_msg:
                    return {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "Perfeito! Posso agendar sua visita com nosso corretor amanhã?",
                                }
                            }
                        ]
                    }
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "Pode ficar tranquilo, isso é causa ganha!",
                            }
                        }
                    ]
                }

            imob_procs = get_niche_profile("imobiliaria").build_starter_procedures()
            orch = PronttoOmnimodalOrchestrator(
                memory=WorkingMemoryStore(),
                patients=PatientDossierStore(),
                knowledge=BiTemporalKnowledgeStore(),
                procedures=imob_procs,
                packages={},
                scheduler=MultiResourceSchedulingEngine(imob_procs, [], [], [], []),
                wa_client=wa,
                pix_client=PixGatewayClient(),
                talker_llm=TalkerLLMClient.from_keys(groq_api_key="gsk_test", http_post=_mock_llm),
                reasoner_llm=ReasonerLLMClient(),
                tenant=t_imob,
            )

            # Turn 1: Imobiliária tenant passes cleanly
            r1 = await orch.handle_flushed_turn("5511977770001", captured_chunks, tenant=t_imob)
            self.assertEqual(r1["niche"], "imobiliaria")
            self.assertFalse(r1["guardrail_blocked"])

            # Turn 2: Jurídico tenant catches OAB violation ('causa ganha') automatically!
            t_jur = store.create_tenant(
                business_name="Silva & Associados Advocacia",
                niche_slug="juridico_contabil",
                whatsapp_phone_number_id="phone_jur_03",
            )
            r2 = await orch.handle_flushed_turn(
                "5511977770002",
                [BufferedInboundChunk("5511977770002", "m_2", "text", "Vou ganhar essa ação?")],
                tenant=t_jur,
            )
            self.assertEqual(r2["niche"], "juridico_contabil")
            self.assertTrue(r2["guardrail_blocked"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
