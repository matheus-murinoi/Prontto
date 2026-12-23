from __future__ import annotations

import json
import unittest
from typing import Any, Dict, List

from apps.whatsapp_gateway.sales_agent import PRICE_FALLBACK, ProntoSalesOrchestrator
from packages.ai_providers.llm_talker import TalkerLLMClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory.redis_store import RedisWorkingMemoryStore
from packages.memory.working_memory import BufferedInboundChunk
from tests.test_end_to_end_pipeline import _FakeAsyncRedis


def _say(text: str) -> Dict[str, Any]:
    return {"choices": [{"message": {"content": text}}]}


def _register(**args: Any) -> Dict[str, Any]:
    call = {"id": "1", "type": "function", "function": {"name": "register_lead", "arguments": json.dumps(args)}}
    return {"choices": [{"message": {"content": "", "tool_calls": [call]}}]}


class SalesAgentTest(unittest.IsolatedAsyncioTestCase):
    def _build(self, replies: List[Dict[str, Any]], notify: str = "", fail_notify: bool = False):
        self.sent: List[Dict[str, Any]] = []
        self.requests: List[Dict[str, Any]] = []
        self.redis = _FakeAsyncRedis()

        async def llm(url: str, headers: Any, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
            self.requests.append(json.loads(json.dumps(payload)))
            return replies.pop(0)

        async def post(endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            if fail_notify and payload["to"] == notify:
                raise RuntimeError("fora da janela")
            self.sent.append(payload)
            return {}

        client = WhatsAppCloudClient(
            WhatsAppConfig(phone_number_id="1", access_token="x", app_secret="")
        )
        client._custom_post_json = post
        return ProntoSalesOrchestrator(
            memory=RedisWorkingMemoryStore(self.redis),
            wa_client=client,
            talker_llm=TalkerLLMClient.from_keys(groq_api_key="x", http_post=llm),
            lead_notify_wa_id=notify,
        )

    @staticmethod
    def _text(body: str) -> List[BufferedInboundChunk]:
        return [BufferedInboundChunk(wa_id="5511", message_id="m", modality="text", content=body)]

    async def test_replies_with_sales_tools_only(self) -> None:
        agent = self._build([_say("Oi! Sou o Prontto, a IA da Murinoi. O que sua empresa faz?")])
        res = await agent.handle_flushed_turn("5511", self._text("oi"))
        self.assertEqual(res["status"], "replied")
        names = [t["function"]["name"] for t in self.requests[0]["tools"]]
        self.assertEqual(names, ["register_lead"])
        self.assertNotIn("clínica", self.requests[0]["messages"][0]["content"].lower())

    async def test_invented_price_is_blocked(self) -> None:
        agent = self._build([_say("Fica R$ 99,00 por mês com 50% de desconto.")])
        res = await agent.handle_flushed_turn("5511", self._text("quanto custa?"))
        self.assertTrue(res["guardrail_blocked"])
        self.assertEqual(res["final_text"], PRICE_FALLBACK)

    async def test_lead_is_saved_and_team_notified(self) -> None:
        agent = self._build(
            [_register(name="Ana", business="pet shop", need="perde mensagens"), _say("Registrado, Ana!")],
            notify="5522",
        )
        await agent.handle_flushed_turn("5511", self._text("quero uma demonstração"))
        self.assertEqual(json.loads(self.redis.kv["prontto:lead:5511"])["business"], "pet shop")
        self.assertEqual([m["to"] for m in self.sent], ["5522", "5511"])

    async def test_lead_survives_failed_notification(self) -> None:
        agent = self._build(
            [_register(need="demo"), _say("Registrado!")], notify="5522", fail_notify=True
        )
        res = await agent.handle_flushed_turn("5511", self._text("quero demo"))
        self.assertEqual(res["status"], "replied")
        self.assertIn("prontto:lead:5511", self.redis.kv)


if __name__ == "__main__":
    unittest.main()
