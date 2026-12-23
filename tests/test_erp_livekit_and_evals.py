from __future__ import annotations

import asyncio
import unittest
from datetime import datetime
from typing import Any, AsyncIterator, Dict, List

from apps.reasoner_worker.conversion_judge import ConversionAuditJudge
from apps.voice_worker.agent import ClinicTalkerPipeline
from apps.voice_worker.livekit_session import (
    LiveVoiceToolRuntime,
    guard_and_normalize_tts_stream,
)
from apps.voice_worker.whatsapp_bridge import WhatsAppLiveKitBridge
from packages.domain_clinic.models import (
    Appointment,
    AppointmentStatus,
    BuyerProfile,
    NegotiationLevel,
    StrategicStateVector,
)
from packages.domain_clinic.pricing_engine import DeterministicPricingEngine
from packages.domain_clinic.scheduling_engine import MultiResourceSchedulingEngine
from packages.integrations.erp_sync import (
    BelleSoftwareERPAdapter,
    ClinicaNasNuvensERPAdapter,
    FeegowERPAdapter,
    GoogleCalendarERPAdapter,
    create_erp_adapter,
)
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory import PatientDossierStore, WorkingMemoryStore
from tests.test_domain_and_guardrails import build_sample_clinic_fixtures


async def _token_stream(tokens: List[str]) -> AsyncIterator[str]:
    for t in tokens:
        yield t


class TestERPLiveKitAndConversionJudge(unittest.TestCase):
    def test_all_four_brazilian_clinic_erp_adapters(self):
        async def _run():
            calls: List[Dict[str, Any]] = []

            async def _spy_http(method, url, headers, payload, timeout):
                calls.append({"method": method, "url": url, "headers": headers, "payload": payload})
                if "feegow" in url:
                    return {"content": {"agendamento_id": "fg_999"}}
                if "belle" in url:
                    return {"codAgendamento": "bl_777"}
                return {"id": "ext_123"}

            appt = Appointment(
                id="appt_erp_1",
                patient_id="pat_1",
                procedure_slug="ultraformer-fullface",
                professional_id="prof_ana",
                room_id="room_laser_1",
                device_id="dev_ultra_1",
                patient_arrival_at=datetime(2026, 12, 24, 13, 30),
                exec_starts_at=datetime(2026, 12, 24, 14, 0),
                exec_ends_at=datetime(2026, 12, 24, 15, 0),
                room_free_at=datetime(2026, 12, 24, 15, 10),
                status=AppointmentStatus.CONFIRMED,
            )

            # 1. Google Calendar
            gcal = GoogleCalendarERPAdapter(calendar_id="clinica@group", access_token="tok", http_request=_spy_http)
            gid = await gcal.push_appointment(appt, "Carla", "Ultraformer MPT", "Dra. Ana")
            self.assertEqual(gid, "ext_123")
            await gcal.cancel_appointment(gid, "remarcou")

            # 2. Belle Software
            belle = BelleSoftwareERPAdapter("https://app.bellesoftware.com.br/api", "tok_b", "1", http_request=_spy_http)
            bid = await belle.push_appointment(appt, "Carla", "Ultraformer MPT")
            self.assertEqual(bid, "bl_777")
            await belle.cancel_appointment(bid, "cancelou")

            # 3. Clínica nas Nuvens
            cnn = ClinicaNasNuvensERPAdapter("https://api.clinicanasnuvens.com.br", "key_c", "unit_1", http_request=_spy_http)
            cid = await cnn.push_appointment(appt, "Carla", "Ultraformer MPT")
            self.assertEqual(cid, "ext_123")
            await cnn.cancel_appointment(cid, "cancelou")

            # 4. Feegow
            feegow = FeegowERPAdapter("tok_f", http_request=_spy_http)
            fid = await feegow.push_appointment(appt, "Carla", "Ultraformer MPT")
            self.assertEqual(fid, "fg_999")
            await feegow.cancel_appointment(fid, "cancelou")

            # Factory resolves all 4 types cleanly
            self.assertIsInstance(create_erp_adapter("google_calendar", _spy_http), GoogleCalendarERPAdapter)
            self.assertIsInstance(create_erp_adapter("belle", _spy_http), BelleSoftwareERPAdapter)
            self.assertIsInstance(create_erp_adapter("clinica_nas_nuvens", _spy_http), ClinicaNasNuvensERPAdapter)
            self.assertIsInstance(create_erp_adapter("feegow", _spy_http), FeegowERPAdapter)
            self.assertEqual(len(calls), 8)

        asyncio.run(_run())

    def test_whatsapp_livekit_bridge_handshake_and_warm_handoff(self):
        async def _run():
            memory = WorkingMemoryStore()
            posted: List[Dict[str, Any]] = []
            human_alerts: List[Dict[str, Any]] = []

            async def _mock_post(endpoint, payload):
                posted.append({"endpoint": endpoint, "payload": payload})
                return {"ok": True}

            async def _mock_alert(card):
                human_alerts.append(card)

            wa = WhatsAppCloudClient(WhatsAppConfig("phone_1", "tok_1"), on_post_json=_mock_post)
            bridge = WhatsAppLiveKitBridge(
                memory=memory,
                wa_client=wa,
                human_supervisor_sip_uri="sip:supervisora@clinica.sip.livekit.cloud",
                on_notify_human_panel=_mock_alert,
            )

            session = await bridge.answer_incoming_whatsapp_call(
                call_id="wacid.live_01",
                caller_wa_id="5511944443333",
                sdp_offer="v=0\r\nm=audio 9 RTP/SAVPF 111\r\n",
            )
            self.assertIsNotNone(session)
            self.assertTrue(session.pre_accept_sent)
            self.assertTrue(session.accept_sent)
            self.assertEqual(posted[0]["payload"]["action"], "pre_accept")
            self.assertEqual(posted[1]["payload"]["action"], "accept")

            # Duplicate Meta webhook retry ignored cleanly
            dup = await bridge.answer_incoming_whatsapp_call("wacid.live_01", "5511944443333", "v=0")
            self.assertIsNone(dup)

            # Warm handoff emits 3-line summary card for human receptionist
            state = StrategicStateVector(
                conversation_id="5511944443333",
                buyer_profile=BuyerProfile.ANALYTICAL_TECH,
                acoustic_emotion="irritado",
                funnel_stage="negociacao",
                detected_objection="duvida_contrato",
                negotiation_level=NegotiationLevel.INSTALLMENTS,
            )
            card = await bridge.execute_warm_handoff(
                "wacid.live_01", "Patrícia", state, "Solicitou supervisora para revisão pós-procedimento"
            )
            self.assertIn("Patrícia", card.summary_3_lines)
            self.assertEqual(len(card.summary_3_lines.splitlines()), 3)
            self.assertEqual(len(human_alerts), 1)

        asyncio.run(_run())

    def test_livekit_tts_stream_interceptor_and_in_call_whatsapp_dispatch(self):
        async def _run():
            procs, pkgs, profs, rooms, devices, windows = build_sample_clinic_fixtures()
            now = datetime(2026, 12, 24, 9, 0)
            memory = WorkingMemoryStore()
            patients = PatientDossierStore()
            scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows)
            sent_chat: List[Dict[str, Any]] = []

            wa = WhatsAppCloudClient(
                WhatsAppConfig("phone_1", "tok"),
                on_post_json=lambda ep, pl: asyncio.sleep(0, result=sent_chat.append(pl) or {"ok": True}),
            )
            runtime = LiveVoiceToolRuntime(
                conversation_id="5511933332222",
                memory=memory,
                patients=patients,
                procedures=procs,
                packages=pkgs,
                scheduler=scheduler,
                wa_client=wa,
                pix_client=PixGatewayClient(),
            )

            # 1. While on the live call, quote is authorized AND pushed to patient's WhatsApp chat
            q_res = await runtime.get_authorized_quote_and_send_chat(["toxina-botulinica"])
            self.assertTrue(q_res["sent_to_whatsapp"])
            self.assertEqual(len(sent_chat), 1)
            self.assertIn("1.650,00", sent_chat[0]["text"]["body"])

            # 2. Pre-TTS streaming interceptor allows valid clause (normalized pt-BR) and blocks rogue clause mid-stream!
            pipeline = ClinicTalkerPipeline(memory=memory)
            valid_chunks = [
                c
                async for c in guard_and_normalize_tts_stream(
                    pipeline,
                    "5511933332222",
                    _token_stream(["O Botox fica ", "R$ 1.650,00. ", "Já mandei no seu WhatsApp!"]),
                )
            ]
            combined_valid = "".join(valid_chunks)
            self.assertIn("mil seiscentos e cinquenta reais", combined_valid)
            self.assertIn("WhatsApp", combined_valid)

            rogue_chunks = [
                c
                async for c in guard_and_normalize_tts_stream(
                    pipeline,
                    "5511933332222",
                    _token_stream(["Vou te dar ", "50% de desconto ", "por R$ 825,00! ", "Pode pagar agora."]),
                )
            ]
            combined_rogue = "".join(rogue_chunks)
            self.assertNotIn("cinquenta por cento", combined_rogue)
            self.assertNotIn("oitocentos", combined_rogue)
            self.assertIn("confirmar esse detalhe", combined_rogue)

            # 3. Book slot live during call -> sends Pix copia-e-cola directly into WhatsApp chat
            slots = scheduler.find_available_slots(
                "toxina-botulinica", now, datetime(2026, 12, 24, 17, 0), now=now
            )
            booked = await runtime.book_slot_and_send_pix_live(slots[0].slot_token, "Beatriz", now=now)
            self.assertTrue(booked["pix_sent_in_whatsapp"])
            self.assertIn("Pix copia-e-cola", sent_chat[-1]["text"]["body"])

        asyncio.run(_run())

    def test_conversion_audit_judge_and_ab_playbook_proposals(self):
        judge = ConversionAuditJudge()

        for i in range(3):
            rec = judge.audit_conversation(
                conversation_id=f"conv_{i}",
                patient_id=f"pat_{i}",
                buyer_profile=BuyerProfile.NATURAL_AESTHETIC,
                procedure_slug="preenchimento-labial",
                outcome="BOOKED",
                turns=[
                    {"role": "user", "text": "Tenho medo de doer e ficar artificial..."},
                    {
                        "role": "assistant",
                        "text": "Fica tranquila! Usamos pomada anestésica de 30 min e técnica sutil respeitando sua anatomia natural.",
                    },
                    {"role": "user", "text": "Perfeito, adorei! Pode reservar."},
                ],
                detected_objections=["medo_artificial"],
            )
            self.assertGreaterEqual(rec.trust_score, 0.85)
            self.assertIn("ancoragem_naturalidade", rec.winning_arguments)

        proposals = judge.generate_ab_playbook_proposals(min_samples=3)
        self.assertGreaterEqual(len(proposals), 1)
        self.assertTrue(all(p.requires_owner_approval for p in proposals))
        self.assertTrue(any(p.recommended_argument == "ancoragem_naturalidade" for p in proposals))


if __name__ == "__main__":
    unittest.main()
