from __future__ import annotations

import asyncio
import unittest

from apps.reasoner_worker.worker import ReasonerSidecar
from apps.voice_worker.agent import ClinicTalkerPipeline
from apps.whatsapp_gateway.main import WhatsAppGatewayService
from packages.domain_clinic.models import BuyerProfile, NegotiationLevel
from packages.domain_clinic.pricing_engine import DeterministicPricingEngine
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import (
    WhatsAppCloudClient,
    WhatsAppConfig,
    split_into_natural_bubbles,
)
from packages.memory import (
    BiTemporalKnowledgeStore,
    BufferedInboundChunk,
    WorkingMemoryStore,
)
from packages.owner_voice_admin import (
    KnowledgePatch,
    OwnerVoiceAdminService,
    PriceUpdatePatch,
    VoiceBiometryVerifier,
)
from tests.test_domain_and_guardrails import build_sample_clinic_fixtures


class TestWhatsAppVoiceAndOwnerAdmin(unittest.TestCase):
    def test_adaptive_whatsapp_debouncer_coalesces_fragmented_messages(self):
        async def _run():
            flushed = []

            async def _on_flush(wa_id, chunks):
                flushed.append((wa_id, chunks))

            memory = WorkingMemoryStore()
            wa = WhatsAppCloudClient(WhatsAppConfig("123", "tok"))
            pix = PixGatewayClient()
            gw = WhatsAppGatewayService(
                memory=memory,
                wa_client=wa,
                pix_client=pix,
                on_patient_turn_ready=_on_flush,
                debounce_short_sec=0.08,
                debounce_normal_sec=0.06,
            )

            # Patient sends 3 rapid fragmented WhatsApp messages ("Oi" -> "tudo bem?" -> real question)
            for idx, body in enumerate(["Oi", "tudo bem?", "qual o valor do lavieen?"]):
                payload = {
                    "entry": [
                        {
                            "changes": [
                                {
                                    "value": {
                                        "messages": [
                                            {
                                                "from": "5511977776666",
                                                "id": f"m_{idx}",
                                                "type": "text",
                                                "text": {"body": body},
                                            }
                                        ]
                                    }
                                }
                            ]
                        }
                    ]
                }
                await gw.handle_whatsapp_webhook(payload)
                await asyncio.sleep(0.02)

            await asyncio.sleep(0.15)
            self.assertEqual(len(flushed), 1)
            self.assertEqual(len(flushed[0][1]), 3)
            combined = " ".join(c.content for c in flushed[0][1])
            self.assertIn("lavieen", combined)

        asyncio.run(_run())

    def test_whatsapp_calling_sdp_pre_accept_and_duplicate_webhook_lock(self):
        async def _run():
            memory = WorkingMemoryStore()
            wa = WhatsAppCloudClient(WhatsAppConfig("phone_1", "tok"))
            pix = PixGatewayClient()
            gw = WhatsAppGatewayService(memory=memory, wa_client=wa, pix_client=pix)

            call_webhook = {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "calls": [
                                        {
                                            "id": "wacid.call_abc123",
                                            "from": "5511966665555",
                                            "session": {"sdp_type": "offer", "sdp": "v=0\r\nm=audio 9 RTP/SAVPF 111\r\n"},
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ]
            }

            first = await gw.handle_whatsapp_webhook(call_webhook)
            self.assertEqual(first["actions"][0]["type"], "call_bridged")
            self.assertEqual(first["actions"][0]["pre_accept_payload"]["action"], "pre_accept")
            self.assertEqual(first["actions"][0]["accept_payload"]["action"], "accept")

            # Meta retries exact same `call_id` -> Redis atomic lock ignores duplicate
            retry = await gw.handle_whatsapp_webhook(call_webhook)
            self.assertEqual(retry["actions"][0]["type"], "call_duplicate_ignored")

        asyncio.run(_run())

    def test_talker_guardrail_barge_in_and_reasoner_escalation(self):
        async def _run():
            procs, pkgs, *_ = build_sample_clinic_fixtures()
            pricing = DeterministicPricingEngine(procs, pkgs)
            memory = WorkingMemoryStore()
            talker = ClinicTalkerPipeline(memory)
            reasoner = ReasonerSidecar(memory)
            conv_id = "5511955554444"

            # 1. Patient expresses fear of pain -> Reasoner keeps negotiation at Level 0 and slows TTS slightly
            state = await reasoner.analyze_turn_and_update_state(
                conv_id, "Tenho muito medo de doer a agulha no preenchimento labial..."
            )
            self.assertEqual(state.negotiation_level, NegotiationLevel.VALUE_ANCHOR)
            self.assertEqual(state.buyer_profile, BuyerProfile.NATURAL_AESTHETIC)
            self.assertLess(state.tts_speed_multiplier, 1.0)

            # 2. Authorize Level 0 quote (R$ 1.950,00)
            quote = pricing.generate_authorized_quote(
                "pat_1", ["preenchimento-labial"], NegotiationLevel.VALUE_ANCHOR
            )
            await memory.set_active_quote(conv_id, quote)

            # Talker trying to hallucinate an unauthorized 25% discount is blocked BEFORE TTS
            blocked = await talker.prepare_sentence_for_tts(
                conv_id, "Posso te dar 25% de desconto e fazer por R$ 1.460,00!"
            )
            self.assertTrue(blocked.was_blocked_and_recovered)
            self.assertGreater(len(blocked.violations), 0)

            # Authorized price passes and is normalized to spoken pt-BR
            safe = await talker.prepare_sentence_for_tts(
                conv_id, "O preenchimento labial fica R$ 1.950,00 já com pomada anestésica."
            )
            self.assertFalse(safe.was_blocked_and_recovered)
            self.assertIn("mil novecentos e cinquenta reais", safe.spoken_text_ptbr)

            # 3. Barge-in truncates assistant turn to exact words heard
            await memory.append_turn(
                conv_id,
                "assistant",
                "O preenchimento labial fica mil novecentos e cinquenta reais e dura trinta minutos.",
            )
            await talker.on_patient_barge_in(conv_id, "O preenchimento labial fica")
            turns = await memory.get_recent_turns(conv_id)
            self.assertEqual(turns[-1]["text"], "O preenchimento labial fica")

            # 4. Legal threat triggers invisible warm handoff flag
            crisis = await reasoner.analyze_turn_and_update_state(
                conv_id, "Isso é um absurdo, vou acionar o Procon e quero falar com a gerente agora!"
            )
            self.assertTrue(crisis.requires_human_handoff)

        asyncio.run(_run())

    def test_owner_voice_admin_biometry_bitemporal_rag_and_rollback(self):
        async def _run():
            procs, *_ = build_sample_clinic_fixtures()
            kb = BiTemporalKnowledgeStore()
            kb.upsert_fact("politica_lavieen", "Lavieen custa R$ 900 e pode fazer bronzeada? Não.")

            owner_wa = "5511999990000"
            verifier = VoiceBiometryVerifier(
                whitelist_wa_ids={owner_wa},
                enrolled_embeddings={owner_wa: [0.9, 0.1, 0.4, 0.2]},
                threshold=0.82,
            )

            # Spoofing attempt by non-owner patient -> denied
            spoof_num = verifier.verify("5511900001111", [0.9, 0.1, 0.4, 0.2])
            self.assertFalse(spoof_num.authorized)

            # Different voice from owner's own phone -> denied by biometry
            spoof_voice = verifier.verify(owner_wa, [0.0, 1.0, 0.0, -0.5])
            self.assertFalse(spoof_voice.authorized)

            # Legitimate owner voice -> authorized
            ok_owner = verifier.verify(owner_wa, [0.88, 0.12, 0.39, 0.21])
            self.assertTrue(ok_owner.authorized)

            admin = OwnerVoiceAdminService(procs, kb)
            diff = admin.propose_update(
                owner_wa_id=owner_wa,
                biometry_score=ok_owner.cosine_score,
                raw_transcript="Sobe o Lavieen pra 950 e libera até 8% no Pix. Avisa que quem faz Lavieen não pode pegar sol por 15 dias.",
                price_patches=[
                    PriceUpdatePatch(
                        procedure_slug="laser-lavieen",
                        new_base_price_cents=95000,
                        new_max_pix_discount_bps=800,
                    )
                ],
                knowledge_patches=[
                    KnowledgePatch(
                        topic="politica_lavieen",
                        content="Lavieen atualizado: evitar sol intenso por 15 dias antes e após.",
                        tags=["lavieen", "sol"],
                    )
                ],
            )
            self.assertIn("950,00", diff.summary_ptbr)
            # Before confirmation, price has NOT changed yet!
            self.assertEqual(procs["laser-lavieen"].base_price_cents, 90000)

            # Owner taps WhatsApp confirmation button `[Ativar agora]`
            memory = WorkingMemoryStore()
            wa = WhatsAppCloudClient(WhatsAppConfig("phone_1", "tok"))
            btn_payload = wa.build_owner_confirmation_buttons(owner_wa, diff.diff_id, diff.summary_ptbr)
            self.assertEqual(btn_payload["type"], "interactive")

            gw = WhatsAppGatewayService(
                memory=memory, wa_client=wa, pix_client=PixGatewayClient(), owner_admin=admin
            )
            confirm_webhook = {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "messages": [
                                        {
                                            "from": owner_wa,
                                            "id": "m_btn_1",
                                            "type": "interactive",
                                            "interactive": {
                                                "button_reply": {"id": f"owner_confirm:{diff.diff_id}"}
                                            },
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ]
            }
            res = await gw.handle_whatsapp_webhook(confirm_webhook)
            self.assertEqual(res["actions"][0]["type"], "owner_update_applied")
            self.assertEqual(procs["laser-lavieen"].base_price_cents, 95000)
            self.assertEqual(procs["laser-lavieen"].max_pix_discount_bps, 800)

            # Old RAG fact was expired bi-temporally: only 1 active fact for `politica_lavieen`
            active_facts = kb.query_active("lavieen sol")
            self.assertEqual(len(active_facts), 1)
            self.assertIn("15 dias", active_facts[0].content)

            # 1-click rollback restores original price immediately
            admin.rollback_update(diff.diff_id)
            self.assertEqual(procs["laser-lavieen"].base_price_cents, 90000)

        asyncio.run(_run())

    def test_whatsapp_natural_bubbles_and_ptt_voice_flag(self):
        wa = WhatsAppCloudClient(WhatsAppConfig("phone_1", "tok"))
        ptt = wa.build_ptt_voice_note_payload("5511999991111", "media_ogg_123")
        self.assertTrue(ptt["audio"]["voice"])

        bubbles = split_into_natural_bubbles(
            "Oi Ju, tudo bem? Que legal que você tá pensando no Lavieen, ele deixa a pele com um viço lindo! "
            "Antes de te passar os horários da semana, você tomou sol forte nos últimos dias?"
        )
        self.assertGreaterEqual(len(bubbles), 2)
        self.assertLessEqual(len(bubbles), 3)


if __name__ == "__main__":
    unittest.main()
