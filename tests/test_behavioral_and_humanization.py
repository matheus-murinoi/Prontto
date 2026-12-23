from __future__ import annotations

import asyncio
import unittest
from typing import Any, Dict, List

from apps.whatsapp_gateway.orchestrator import PronttoOmnimodalOrchestrator
from packages.ai_providers import ReasonerLLMClient, SpeechSynthesizer, TalkerLLMClient
from packages.behavioral import AntiRepetitionEngine, CustomerMicroSignalAnalyzer
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory import (
    BiTemporalKnowledgeStore,
    BufferedInboundChunk,
    PatientDossierStore,
    WorkingMemoryStore,
)
from packages.niches import TenantConfig, get_niche_profile


class TestBehavioralProfilerAndAntiRepetition(unittest.TestCase):
    def test_micro_profiler_reads_temporal_gaps_formality_hesitation_and_name(self):
        analyzer = CustomerMicroSignalAnalyzer()

        # Turn 1: Informal burst + name extraction
        s1 = analyzer.analyze_message(
            "c1",
            "oi td bem? sou a Juliana, qto ta o botox vc faz hj?",
            chunks_in_burst=3,
            now_epoch=1000.0,
        )
        self.assertEqual(s1.extracted_customer_name, "Juliana")
        self.assertLess(s1.formality_score, 0.36)
        self.assertEqual(s1.pace_label, "impulsivo_urgente")
        self.assertGreater(s1.buying_readiness_score, 0.5)

        # Turn 2: 55 seconds pause + ellipses + fear -> reflexivo_comparando + slower TTS
        s2 = analyzer.analyze_message(
            "c1",
            "então... sei lá, acho que tenho medo de doer e ficar artificial...",
            chunks_in_burst=1,
            now_epoch=1055.0,
        )
        self.assertEqual(s2.last_gap_seconds, 55.0)
        self.assertEqual(s2.pace_label, "reflexivo_comparando")
        self.assertGreaterEqual(s2.hesitation_score, 0.55)
        self.assertLess(s2.recommended_tts_speed, 1.0)
        self.assertEqual(s2.personality_archetype, "Cauteloso & Emocional")

        # Turn 3: Formal executive customer in separate conversation
        s3 = analyzer.analyze_message(
            "c2",
            "Prezada, gostaria de informações detalhadas sobre orçamento e disponibilidade para agendamento nesta semana, por gentileza.",
            chunks_in_burst=1,
            now_epoch=2000.0,
        )
        self.assertGreaterEqual(s3.formality_score, 0.65)
        self.assertIn("formal", s3.mirroring_instruction.lower())

        # AI suspicion detection
        s4 = analyzer.analyze_message("c2", "Espera, você é robô ou pessoa real?", now_epoch=2008.0)
        self.assertTrue(s4.ai_suspicion_detected)

    def test_anti_repetition_engine_blocks_duplicates_and_humanizes_brochure_text(self):
        engine = AntiRepetitionEngine()
        prev = ["Fica tranquila que a pomada anestésica ajuda bastante e quase não dói."]

        # Exact & opening repetition caught
        rep1, _ = engine.is_repetitive(prev[0], prev)
        self.assertTrue(rep1)
        rep2, reason2 = engine.is_repetitive("Fica tranquila que aqui fazemos tudo com calma.", prev)
        self.assertTrue(rep2)
        self.assertIn("repeated_opening", reason2)

        # Fresh, varied human phrasing passes cleanly
        ok, _ = engine.is_repetitive("Imagina, a gente passa um anestésico antes pra ficar bem confortável.", prev)
        self.assertFalse(ok)

        # Non-repeating recovery pool yields 6 distinct replies in a row
        seen = []
        for _ in range(6):
            rec = engine.pick_non_repeating_recovery("financial_guardrail", seen, conversation_id="conv_r")
            self.assertNotIn(rec, seen)
            seen.append(rec)

        # Brochure humanizer strips database quotes, parentheses & robotic verbs while preserving R$
        humanized = engine.humanize_spoken_ptbr(
            'O procedimento “Toxina Botulínica (Terço Superior)” custa R$ 1.650,00 — proporcionando conforto e minimizando dor. Estou à disposição. Como posso te ajudar hoje?'
        )
        self.assertNotIn("O procedimento", humanized)
        self.assertNotIn("(Terço Superior)", humanized)
        self.assertNotIn("proporcionando", humanized)
        self.assertNotIn("Estou à disposição", humanized)
        self.assertNotIn("Como posso te ajudar", humanized)
        self.assertIn("R$ 1.650,00", humanized)

    def test_brl_guardrail_accepts_all_valid_ptbr_and_decimal_formats(self):
        from packages.domain_clinic.models import NegotiationLevel
        from packages.domain_clinic.pricing_engine import (
            DeterministicPricingEngine,
            format_brl,
            validate_outbound_financial_text,
        )

        niche = get_niche_profile("estetica")
        _, procs = niche.build_starter_scheduling_engine()
        pricing = DeterministicPricingEngine(procs)
        quote = pricing.generate_authorized_quote(
            "p1", ["toxina-botulinica"], NegotiationLevel.INSTALLMENTS
        )
        self.assertEqual(format_brl(165000), "R$ 1.650,00")

        # All equivalent representations of authorized R$ 1.650,00 and 6x R$ 275,00 must pass!
        for sample in [
            "O botox sai por R$ 1.650,00 e dá pra fazer em 6x de R$ 275,00 sem juros.",
            "Sai por R$ 1650,00 ou 6x de R$ 275.",
            "Fica R$ 1650.00 (ou R$ 1.650) no total.",
            "Fica 1650 reais com retorno incluso.",
        ]:
            res = validate_outbound_financial_text(sample, quote)
            self.assertTrue(res.passed, f"Falhou inesperadamente para '{sample}': {res.violations}")

        # Hallucinated discount or wrong value must STILL be blocked!
        bad = validate_outbound_financial_text("Faço por R$ 900,00 com 20% de desconto!", quote)
        self.assertFalse(bad.passed)

    def test_orchestrator_regenerates_repetitive_llm_reply_and_uses_v4_turbo(self):
        async def _run():
            niche = get_niche_profile("estetica")
            sched, procs = niche.build_starter_scheduling_engine()
            memory = WorkingMemoryStore()
            sent_wa: List[Dict[str, Any]] = []
            tts_models_called: List[str] = []

            wa = WhatsAppCloudClient(
                WhatsAppConfig("p1", "t1"),
                on_post_json=lambda ep, pl: asyncio.sleep(0, result=sent_wa.append(pl) or {"ok": True}),
            )

            # Simulate LLM attempting to repeat the exact same opening on turn 2, then rewriting cleanly
            call_count = {"n": 0}

            async def _mock_llm(url, headers, payload, timeout):
                call_count["n"] += 1
                sys_prompt = payload["messages"][0]["content"]
                if call_count["n"] == 1:
                    txt = "Oi, tudo ótimo! O botox aqui é super tranquilo com pomada anestésica."
                elif "CORREÇÃO OBRIGATÓRIA" in sys_prompt:
                    txt = "Aqui a gente passa um creminho anestésico antes, então a picadinha quase não incomoda."
                else:
                    # Deliberate repeat of Turn 1 opening to trigger AntiRepetitionEngine
                    txt = "Oi, tudo ótimo! O botox aqui é super tranquilo mesmo."
                return {"choices": [{"message": {"role": "assistant", "content": txt}}]}

            async def _mock_tts(url, headers, payload, timeout) -> bytes:
                tts_models_called.append(payload.get("model_id", ""))
                return b"OggS_v4_turbo_audio"

            tts = SpeechSynthesizer(
                elevenlabs_api_key="el_k",
                elevenlabs_voice_id="AKXBn24T1f9tvTDnWzWT",
                http_post_bytes=_mock_tts,
            )

            tenant = TenantConfig(
                tenant_id="t1",
                business_name="Clínica Lumière",
                niche_slug="estetica",
                persona_name="Bruna",
                elevenlabs_voice_id="RGymW84CSmfVugnA5tvA",
            )
            orch = PronttoOmnimodalOrchestrator(
                memory=memory,
                patients=PatientDossierStore(),
                knowledge=BiTemporalKnowledgeStore(),
                procedures=procs,
                packages={},
                scheduler=sched,
                wa_client=wa,
                pix_client=PixGatewayClient(),
                talker_llm=TalkerLLMClient.from_keys(groq_api_key="gsk_test", http_post=_mock_llm),
                reasoner_llm=ReasonerLLMClient(),
                tts_client=tts,
                tenant=tenant,
            )

            r1 = await orch.handle_flushed_turn(
                "5511999998888",
                [BufferedInboundChunk("5511999998888", "m1", "text", "Oi, tudo bem? Botox dói?")],
                tenant=tenant,
            )
            self.assertFalse(r1["repetition_rewritten"])

            # Turn 2: LLM tries to repeat opening -> orchestrator catches & rewrites automatically!
            r2 = await orch.handle_flushed_turn(
                "5511999998888",
                [BufferedInboundChunk("5511999998888", "m2", "text", "Mas dói muito mesmo?")],
                tenant=tenant,
                explicit_gap_seconds=12.0,
            )
            self.assertTrue(r2["repetition_rewritten"])
            self.assertNotEqual(r1["final_text"], r2["final_text"])
            self.assertEqual(r2["behavioral"]["last_gap_seconds"], 12.0)

            # Verify TTS calls eleven_v4_turbo first
            synth = await tts.synthesize_ptbr("Teste humano em português", speed=0.95)
            self.assertEqual(synth.provider, "elevenlabs-eleven_v4_turbo")
            self.assertEqual(tts_models_called[0], "eleven_v4_turbo")

        asyncio.run(_run())

    def test_gran_finale_waits_for_behavioral_readiness_strips_premature_push_and_cools_down(self):
        async def _run():
            niche = get_niche_profile("estetica")
            sched, procs = niche.build_starter_scheduling_engine()
            memory = WorkingMemoryStore()
            wa = WhatsAppCloudClient(
                WhatsAppConfig("p1", "t1"),
                on_post_json=lambda ep, pl: asyncio.sleep(0, result={"ok": True}),
            )

            replies_by_turn = [
                # Turn 1 (fear): LLM tries to append a premature booking push -> MUST BE STRIPPED!
                "A aplicação é super tranquila, a gente usa pomadinha anestésica antes. Você quer marcar uma avaliação 3D pra gente ver?",
                # Turn 2 (long pause + fear of looking artificial): again LLM tries to push -> MUST BE STRIPPED!
                "Fica bem leve e natural, sem cara congelada. Como você se sente em relação a marcar uma avaliação essa semana?",
                # Turn 3 (positive relief + buying interest): GRAN FINALE unlocks -> booking invite ALLOWED!
                "Que bom que ficou tranquila! Dá pra parcelar em até 6x sem juros, e se quiser já olho um horário certinho pra você.",
                # Turn 4 (customer asks another question without booking): COOLDOWN -> premature push STRIPPED again!
                "O retorno de revisão em 15 dias já tá incluso sim. Quer agendar seu horário agora?",
            ]
            idx = {"i": 0}

            async def _mock_llm(url, headers, payload, timeout):
                txt = replies_by_turn[min(idx["i"], len(replies_by_turn) - 1)]
                idx["i"] += 1
                return {"choices": [{"message": {"role": "assistant", "content": txt}}]}

            tenant = TenantConfig("t1", "Clínica Lumière", "estetica", persona_name="Bruna")
            orch = PronttoOmnimodalOrchestrator(
                memory=memory,
                patients=PatientDossierStore(),
                knowledge=BiTemporalKnowledgeStore(),
                procedures=procs,
                packages={},
                scheduler=sched,
                wa_client=wa,
                pix_client=PixGatewayClient(),
                talker_llm=TalkerLLMClient.from_keys(groq_api_key="gsk_test", http_post=_mock_llm),
                reasoner_llm=ReasonerLLMClient(),
                tenant=tenant,
            )

            # Turn 1: Hesitant -> no booking push allowed
            r1 = await orch.handle_flushed_turn(
                "5511977771111",
                [BufferedInboundChunk("5511977771111", "m1", "text", "Oi, tenho medo de doer o botox")],
                tenant=tenant,
            )
            self.assertEqual(r1["behavioral"]["closing_window"], "quebra_objecao_sem_pressao")
            self.assertTrue(r1["closing_suppressed"])
            self.assertNotIn("marcar", r1["final_text"].lower())

            # Turn 2: 50s pause + still hesitant -> still no booking push
            r2 = await orch.handle_flushed_turn(
                "5511977771111",
                [BufferedInboundChunk("5511977771111", "m2", "text", "entao... sera que fica artificial?")],
                tenant=tenant,
                explicit_gap_seconds=50.0,
            )
            self.assertEqual(r2["behavioral"]["closing_window"], "quebra_objecao_sem_pressao")
            self.assertTrue(r2["closing_suppressed"])
            self.assertNotIn("marcar", r2["final_text"].lower())

            # Turn 3: Relieved + excited + asks about installment/price quickly -> GRAN FINALE!
            r3 = await orch.handle_flushed_turn(
                "5511977771111",
                [
                    BufferedInboundChunk(
                        "5511977771111",
                        "m3",
                        "text",
                        "Ah que alívio! Adorei saber disso, me passou muita confiança! Qual o valor e parcela?",
                    )
                ],
                tenant=tenant,
                explicit_gap_seconds=4.0,
            )
            self.assertEqual(r3["behavioral"]["closing_window"], "gran_finale")
            self.assertFalse(r3["closing_suppressed"])
            self.assertIn("horário", r3["final_text"].lower())

            # Turn 4: Follow-up curiosity question right after invite -> COOLDOWN kicks in!
            r4 = await orch.handle_flushed_turn(
                "5511977771111",
                [BufferedInboundChunk("5511977771111", "m4", "text", "Ah legal, e o retorno tá incluso?")],
                tenant=tenant,
                explicit_gap_seconds=8.0,
            )
            self.assertEqual(r4["behavioral"]["closing_window"], "resfriamento_pos_convite")
            self.assertTrue(r4["closing_suppressed"])
            self.assertNotIn("agendar", r4["final_text"].lower())

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
