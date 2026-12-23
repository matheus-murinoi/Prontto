from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import unittest
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from apps.whatsapp_gateway.orchestrator import ClinicOmnimodalOrchestrator
from packages.ai_providers import (
    DeepgramSTTClient,
    ReasonerLLMClient,
    SpeechSynthesizer,
    TalkerLLMClient,
)
from packages.domain_clinic.models import (
    BuyerProfile,
    NegotiationLevel,
    StrategicStateVector,
    TimeSlotCandidate,
)
from packages.domain_clinic.pricing_engine import DeterministicPricingEngine
from packages.domain_clinic.scheduling_engine import (
    MultiResourceSchedulingEngine,
    SchedulingConflictError,
)
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import (
    WhatsAppCloudClient,
    WhatsAppConfig,
    verify_meta_webhook_signature,
)
from packages.memory import (
    BiTemporalKnowledgeStore,
    BufferedInboundChunk,
    PatientDossierStore,
    RedisWorkingMemoryStore,
    WorkingMemoryStore,
)
from packages.owner_voice_admin import OwnerVoiceAdminService, VoiceBiometryVerifier
from packages.persistence import PostgresClinicRepository, create_postgres_pool_kwargs
from tests.test_domain_and_guardrails import build_sample_clinic_fixtures


class _FakeAsyncRedis:
    """Minimal faithful async Redis double supporting NX/EX locks, KV, and Lists."""

    def __init__(self) -> None:
        self.kv: Dict[str, str] = {}
        self.lists: Dict[str, List[str]] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: Optional[int] = None) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    async def get(self, key: str) -> Optional[str]:
        return self.kv.get(key)

    async def rpush(self, key: str, value: str) -> int:
        lst = self.lists.setdefault(key, [])
        lst.append(value)
        return len(lst)

    async def ltrim(self, key: str, start: int, end: int) -> None:
        lst = self.lists.get(key, [])
        if start < 0:
            self.lists[key] = lst[start:]

    async def lrange(self, key: str, start: int, end: int) -> List[str]:
        lst = self.lists.get(key, [])
        if end == -1:
            return list(lst[start:])
        return list(lst[start : end + 1])

    async def lset(self, key: str, index: int, value: str) -> None:
        self.lists[key][index] = value

    async def expire(self, key: str, ttl: int) -> bool:
        return True


class _SpyCursor:
    def __init__(self, executed: List[tuple], conflict_exists: bool = False) -> None:
        self.executed = executed
        self.conflict_exists = conflict_exists
        self._last_sql = ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, sql: str, params=None) -> None:
        self._last_sql = sql.strip()
        self.executed.append((self._last_sql, params))

    async def fetchone(self):
        if "SELECT id FROM appointments" in self._last_sql:
            return ("appt_conflict",) if self.conflict_exists else None
        return ("ok_id",)


class _SpyTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _SpyConnection:
    def __init__(self, executed: List[tuple], conflict_exists: bool = False) -> None:
        self.executed = executed
        self.conflict_exists = conflict_exists

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def transaction(self):
        return _SpyTransaction()

    def cursor(self):
        return _SpyCursor(self.executed, self.conflict_exists)


class _SpyPool:
    def __init__(self, conflict_exists: bool = False) -> None:
        self.executed: List[tuple] = []
        self.conflict_exists = conflict_exists

    def connection(self):
        return _SpyConnection(self.executed, self.conflict_exists)


class TestEndToEndPipeline(unittest.TestCase):
    def test_full_ptt_turn_with_stt_failover_tools_guardrail_tts_failover_and_pix(self):
        async def _run():
            procs, pkgs, profs, rooms, devices, windows = build_sample_clinic_fixtures()
            now = datetime(2026, 12, 24, 9, 0)
            scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows)
            memory = WorkingMemoryStore()
            patients = PatientDossierStore()
            kb = BiTemporalKnowledgeStore()
            kb.upsert_fact("ultraformer", "Usamos Ultraformer MPT original com anestésico tópico.")

            sent_whatsapp_messages: List[Dict[str, Any]] = []
            uploaded_audio_blobs: List[bytes] = []

            async def _mock_post_json(endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
                sent_whatsapp_messages.append({"endpoint": endpoint, "payload": payload})
                return {"messages": [{"id": "wamid.out_1"}]}

            async def _mock_download_media(media_id: str) -> bytes:
                return b"OggS_fake_patient_voice_note"

            async def _mock_upload_audio(ogg_bytes: bytes) -> str:
                uploaded_audio_blobs.append(ogg_bytes)
                return "media_uploaded_ptt_999"

            wa_client = WhatsAppCloudClient(
                WhatsAppConfig("phone_1", "token_1"),
                on_post_json=_mock_post_json,
                on_download_media=_mock_download_media,
                on_upload_audio=_mock_upload_audio,
            )

            # Deepgram Nova-3 mock
            async def _mock_deepgram(url, headers, body, timeout):
                return {
                    "metadata": {"duration": 4.2},
                    "results": {
                        "channels": [
                            {
                                "alternatives": [
                                    {
                                        "transcript": "Oi, quero agendar Ultraformer hoje e saber o valor.",
                                        "confidence": 0.98,
                                    }
                                ]
                            }
                        ]
                    },
                }

            stt = DeepgramSTTClient(api_key="dg_test", http_post=_mock_deepgram)

            # Talker LLM mock: Groq fails with 503 -> automatic failover to Cerebras!
            # Round 1 calls quote + slots; Round 2 books chosen slot; Round 3 gives final pt-BR reply.
            llm_call_index = {"n": 0}
            captured_slot_token = {"token": ""}

            async def _mock_talker_http(url, headers, payload, timeout):
                if "api.groq.com" in url:
                    raise RuntimeError("503 Groq overloaded")

                llm_call_index["n"] += 1
                if llm_call_index["n"] == 1:
                    return {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "tc_1",
                                            "type": "function",
                                            "function": {
                                                "name": "get_authorized_quote",
                                                "arguments": json.dumps(
                                                    {"procedure_slugs": ["ultraformer-fullface"]}
                                                ),
                                            },
                                        },
                                        {
                                            "id": "tc_2",
                                            "type": "function",
                                            "function": {
                                                "name": "find_available_slots",
                                                "arguments": json.dumps(
                                                    {"procedure_slug": "ultraformer-fullface", "days_ahead": 1}
                                                ),
                                            },
                                        },
                                    ],
                                }
                            }
                        ]
                    }

                if llm_call_index["n"] == 2:
                    # Inspect slot token returned by deterministic scheduler in tool message
                    for m in payload["messages"]:
                        if m.get("role") == "tool" and m.get("name") == "find_available_slots":
                            slots_data = json.loads(m["content"])["slots"]
                            captured_slot_token["token"] = slots_data[0]["slot_token"]
                    return {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "tc_3",
                                            "type": "function",
                                            "function": {
                                                "name": "hold_and_book_slot",
                                                "arguments": json.dumps(
                                                    {
                                                        "slot_token": captured_slot_token["token"],
                                                        "patient_name": "Fernanda",
                                                    }
                                                ),
                                            },
                                        }
                                    ],
                                }
                            }
                        ]
                    }

                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "Perfeito Fernanda! Já deixei reservado seu Ultraformer MPT por R$ 3.800,00 "
                                    "com sinal de R$ 300,00 abatido no valor final."
                                ),
                            }
                        }
                    ]
                }

            talker = TalkerLLMClient.from_keys(
                groq_api_key="groq_k",
                cerebras_api_key="cerebras_k",
                http_post=_mock_talker_http,
            )

            # TTS mock: ElevenLabs fails -> automatic failover to Cartesia Sonic-3!
            async def _mock_tts_bytes(url, headers, payload, timeout) -> bytes:
                if "elevenlabs" in url:
                    raise RuntimeError("ElevenLabs timeout")
                return b"OggS_cartesia_ptbr_audio_bytes"

            tts = SpeechSynthesizer(
                elevenlabs_api_key="el_k",
                elevenlabs_voice_id="el_v",
                cartesia_api_key="ca_k",
                cartesia_voice_id="ca_v",
                http_post_bytes=_mock_tts_bytes,
            )

            orchestrator = ClinicOmnimodalOrchestrator(
                memory=memory,
                patients=patients,
                knowledge=kb,
                procedures=procs,
                packages=pkgs,
                scheduler=scheduler,
                wa_client=wa_client,
                pix_client=PixGatewayClient(),
                talker_llm=talker,
                reasoner_llm=ReasonerLLMClient(),
                stt_client=stt,
                tts_client=tts,
            )

            result = await orchestrator.handle_flushed_turn(
                wa_id="5511988881111",
                chunks=[
                    BufferedInboundChunk(
                        wa_id="5511988881111",
                        message_id="wamid.in_1",
                        modality="audio_ptt",
                        content="",
                        media_id="media_in_ogg_1",
                    )
                ],
                now=now,
            )

            self.assertEqual(result["status"], "replied")
            self.assertEqual(result["provider_llm"], "cerebras")
            self.assertEqual(result["provider_tts"], "cartesia-sonic-3")
            self.assertEqual(result["modality_sent"], "audio_ptt")
            self.assertFalse(result["guardrail_blocked"])
            self.assertTrue(result.get("visual_summary_sent"))
            self.assertTrue(result.get("pix_sent"))
            self.assertIn("três mil e oitocentos reais", result["spoken_ptbr"])

            # Verify native PTT voice flag (`voice: true`) and Pix copy-paste were sent to WhatsApp
            audio_msgs = [m for m in sent_whatsapp_messages if m["payload"].get("type") == "audio"]
            self.assertEqual(len(audio_msgs), 1)
            self.assertTrue(audio_msgs[0]["payload"]["audio"]["voice"])
            self.assertTrue(any("Pix copia-e-cola" in str(m["payload"]) for m in sent_whatsapp_messages))

        asyncio.run(_run())

    def test_owner_voice_admin_e2e_biometry_and_interactive_buttons(self):
        async def _run():
            procs, pkgs, profs, rooms, devices, windows = build_sample_clinic_fixtures()
            scheduler = MultiResourceSchedulingEngine(procs, profs, rooms, devices, windows)
            memory = WorkingMemoryStore()
            kb = BiTemporalKnowledgeStore()
            owner_wa = "5511999990000"

            sent_payloads: List[Dict[str, Any]] = []

            async def _mock_post(ep, payload):
                sent_payloads.append(payload)
                return {"ok": True}

            wa = WhatsAppCloudClient(
                WhatsAppConfig("p1", "t1"),
                on_post_json=_mock_post,
                on_download_media=lambda mid: asyncio.sleep(0, result=b"OggS_owner_voice"),
            )

            async def _mock_dg(url, headers, body, timeout):
                return {
                    "metadata": {"duration": 3.0},
                    "results": {
                        "channels": [
                            {
                                "alternatives": [
                                    {
                                        "transcript": "Sobe o Lavieen para 980 e libera até 7% no Pix.",
                                        "confidence": 0.99,
                                    }
                                ]
                            }
                        ]
                    },
                }

            verifier = VoiceBiometryVerifier(
                whitelist_wa_ids={owner_wa},
                enrolled_embeddings={owner_wa: [0.9, 0.2, 0.3]},
                threshold=0.82,
            )
            admin = OwnerVoiceAdminService(procs, kb)

            # 1. Legitimate owner voice -> proposes diff + sends interactive buttons
            orch = ClinicOmnimodalOrchestrator(
                memory=memory,
                patients=PatientDossierStore(),
                knowledge=kb,
                procedures=procs,
                packages=pkgs,
                scheduler=scheduler,
                wa_client=wa,
                pix_client=PixGatewayClient(),
                talker_llm=TalkerLLMClient([]),
                reasoner_llm=ReasonerLLMClient(),
                stt_client=DeepgramSTTClient("dg_k", http_post=_mock_dg),
                owner_verifier=verifier,
                owner_admin=admin,
                embedding_extractor=lambda blob: asyncio.sleep(0, result=[0.89, 0.21, 0.31]),
            )
            res = await orch.handle_flushed_turn(
                owner_wa,
                [BufferedInboundChunk(owner_wa, "m1", "audio_ptt", "", media_id="med1")],
            )
            self.assertEqual(res["status"], "owner_diff_proposed")
            self.assertIn("980,00", res["summary_ptbr"])
            self.assertEqual(sent_payloads[-1]["type"], "interactive")

            # 2. Impostor speaking on owner's phone -> rejected by voice biometry
            orch._extract_embedding = lambda blob: asyncio.sleep(0, result=[-0.8, 0.5, -0.4])
            rej = await orch.handle_flushed_turn(
                owner_wa,
                [BufferedInboundChunk(owner_wa, "m2", "audio_ptt", "", media_id="med2")],
            )
            self.assertEqual(rej["status"], "owner_rejected")

        asyncio.run(_run())

    def test_postgres_repo_advisory_locks_and_supabase_pooler_safety(self):
        async def _run():
            kwargs = create_postgres_pool_kwargs("postgresql://user:pass@aws-0-sa-east-1.pooler.supabase.com:6543/postgres")
            # Crucial for Supabase PgBouncer Transaction Pooler (port 6543)
            self.assertIsNone(kwargs["kwargs"]["prepare_threshold"])

            now = datetime(2026, 12, 24, 10, 0)
            cand = TimeSlotCandidate(
                slot_token="slot_1",
                procedure_slug="ultraformer-fullface",
                professional_id="00000000-0000-0000-0000-000000000001",
                professional_name="Dra. Ana",
                room_id="00000000-0000-0000-0000-000000000002",
                device_id="00000000-0000-0000-0000-000000000003",
                patient_arrival_at=now - timedelta(minutes=30),
                exec_starts_at=now,
                exec_ends_at=now + timedelta(minutes=60),
                room_free_at=now + timedelta(minutes=70),
                adjacency_score=10.0,
            )

            # Success case: 3 sorted pg_advisory_xact_lock calls BEFORE conflict check & INSERT
            pool_ok = _SpyPool(conflict_exists=False)
            repo_ok = PostgresClinicRepository(pool_ok)
            appt = await repo_ok.atomic_hold_slot("pat_1", "proc_1", cand, now=now)
            self.assertEqual(appt.procedure_slug, "ultraformer-fullface")

            lock_sqls = [q for q, _ in pool_ok.executed[:3]]
            self.assertEqual(lock_sqls, ["SELECT pg_advisory_xact_lock(%s)"] * 3)
            lock_vals = [p[0] for _, p in pool_ok.executed[:3]]
            self.assertEqual(lock_vals, sorted(lock_vals))
            self.assertIn("SELECT id FROM appointments", pool_ok.executed[3][0])
            self.assertIn("INSERT INTO appointments", pool_ok.executed[4][0])

            # Concurrent race condition detected inside advisory lock -> raises SchedulingConflictError
            pool_conflict = _SpyPool(conflict_exists=True)
            repo_conflict = PostgresClinicRepository(pool_conflict)
            with self.assertRaises(SchedulingConflictError):
                await repo_conflict.atomic_hold_slot("pat_2", "proc_1", cand, now=now)

        asyncio.run(_run())

    def test_redis_working_memory_store_roundtrip_and_meta_hmac(self):
        async def _run():
            fake_redis = _FakeAsyncRedis()
            store = RedisWorkingMemoryStore(fake_redis)

            # Distributed NX EX call lock
            self.assertTrue(await store.acquire_call_lock("wacid.1", ttl_seconds=60))
            self.assertFalse(await store.acquire_call_lock("wacid.1", ttl_seconds=60))

            # StrategicStateVector serialization
            state = StrategicStateVector(
                conversation_id="5511912345678",
                buyer_profile=BuyerProfile.PRICE_SENSITIVE,
                negotiation_level=NegotiationLevel.PIX_DISCOUNT_FLOOR,
                talker_directive="Liberar condição Pix autorizada.",
                tts_speed_multiplier=1.05,
            )
            await store.set_strategic_state(state)
            loaded_state = await store.get_strategic_state("5511912345678")
            self.assertEqual(loaded_state.negotiation_level, NegotiationLevel.PIX_DISCOUNT_FLOOR)
            self.assertEqual(loaded_state.buyer_profile, BuyerProfile.PRICE_SENSITIVE)

            # AuthorizedQuote serialization
            procs, pkgs, *_ = build_sample_clinic_fixtures()
            quote = DeterministicPricingEngine(procs, pkgs).generate_authorized_quote(
                "pat_1", ["toxina-botulinica"], NegotiationLevel.PIX_DISCOUNT_FLOOR
            )
            await store.set_active_quote("5511912345678", quote)
            loaded_quote = await store.get_active_quote("5511912345678")
            self.assertIsNotNone(loaded_quote)
            self.assertEqual(loaded_quote.authorized_brl_cents, quote.authorized_brl_cents)

            # Barge-in turn truncation & async Reasoner queue push
            await store.append_turn("5511912345678", "assistant", "Texto completo que foi interrompido")
            await store.truncate_last_assistant_turn("5511912345678", "Texto completo")
            turns = await store.get_recent_turns("5511912345678")
            self.assertEqual(turns[-1]["text"], "Texto completo")

            await store.enqueue_reasoner_turn("5511912345678", "Achei caro", "hesitante")
            self.assertEqual(len(fake_redis.lists["reasoner:turns"]), 1)

            # Meta Webhook X-Hub-Signature-256 HMAC validation
            secret = "super_secret_meta"
            body = b'{"object":"whatsapp_business_account"}'
            sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            self.assertTrue(verify_meta_webhook_signature(body, sig, secret))
            self.assertFalse(verify_meta_webhook_signature(body + b"tampered", sig, secret))
            self.assertFalse(verify_meta_webhook_signature(body, "invalid_header", secret))

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
