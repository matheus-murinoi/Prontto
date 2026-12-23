from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any, Dict, List

from apps.whatsapp_gateway.orchestrator import PronttoOmnimodalOrchestrator
from packages.ai_providers import ReasonerLLMClient, TalkerLLMClient
from packages.domain_clinic.ptbr_normalizer import normalize_for_ptbr_speech
from packages.integrations.cabide_livre import (
    CabideLivreClient,
    build_piece_url,
    size_tokens,
)
from packages.integrations.payments_pix import PixGatewayClient
from packages.integrations.whatsapp_cloud import WhatsAppCloudClient, WhatsAppConfig
from packages.memory import (
    BiTemporalKnowledgeStore,
    BufferedInboundChunk,
    PatientDossierStore,
    WorkingMemoryStore,
)
from packages.niches import TenantConfig, get_niche_profile

_SAMPLE_CATALOG: Dict[str, Any] = {
    "whatsapp": "5522998844910",
    "instagram": "https://www.instagram.com/nandalin_",
    "pieces": [
        {
            "id": "cl-1797792337527-f0d68f",
            "name": "Blusa de Botões Bege com Bolinhas Brancas",
            "category": "Blusas & Tricôs",
            "price": 50,
            "size": "P/M",
            "condition": "Seminova",
            "tag": "Blusas & Tricôs · Garimpo",
            "story": "Peça de manga longa com gola social e botões frontais.",
            "images": ["assets/img-6947-d7e69c-vitrine-off-white.jpg"],
            "status": "live",
            "featured": True,
        },
        {
            "id": "cl-1797707339464-aa1fdf",
            "name": "Bolsa de Crochê Branca Transversal Artesanal",
            "category": "Bolsas",
            "price": 120,
            "size": "Único",
            "condition": "Seminova",
            "tag": "Bolsas · Garimpo",
            "story": "Bolsa de crochê artesanal branca.",
            "images": ["assets/img-6944-8f6605-vitrine6.jpg"],
            "status": "live",
            "featured": False,
        },
        {
            "id": "cl-sold-0001",
            "name": "Vestido Vintage Vendido",
            "category": "Vestidos",
            "price": 80,
            "size": "M",
            "condition": "Seminova",
            "images": ["assets/vendido.jpg"],
            "status": "sold",
        },
    ],
}


class TestCabideLivreStoreIntegration(unittest.TestCase):
    def _build_mock_client(self) -> CabideLivreClient:
        async def _mock_get(url: str, headers: Dict[str, str], timeout: float) -> Dict[str, Any]:
            if "catalogo.json" in url:
                return _SAMPLE_CATALOG
            if "pagamento/config" in url:
                return {"ativo": True, "maxParcelas": 10}
            return {}

        async def _mock_post(
            url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
        ) -> Dict[str, Any]:
            cep = payload.get("cep", "")
            if cep.startswith("37470"):
                return {"tipo": "local", "precoC": None, "retirada": True}
            return {
                "tipo": "envio",
                "opcoes": [
                    {"servico": 17, "nome": "Correios Mini Envios", "precoC": 1337, "dias": 12, "selo": "Mais econômico"},
                    {"servico": 33, "nome": "J&T Express", "precoC": 1507, "dias": 7, "selo": "Recomendado"},
                    {"servico": 2, "nome": "Correios SEDEX", "precoC": 2008, "dias": 5, "selo": "Mais rápido"},
                ],
            }

        return CabideLivreClient(http_get_json=_mock_get, http_post_json=_mock_post)

    def test_catalog_search_canonical_url_and_live_shipping_quotes(self):
        async def _run():
            client = self._build_mock_client()

            # Canonical URL matches nandalin.com/cabide-livre/logica.js SHA-256 6-hex slug
            url = build_piece_url(_SAMPLE_CATALOG["pieces"][0])
            self.assertEqual(
                url,
                "https://nandalin.com/cabide-livre/pecas/blusa-de-botoes-bege-com-bolinhas-brancas-5b1705/",
            )
            self.assertEqual(size_tokens("P/M"), ["P", "M"])

            # Search skips sold pieces and matches P/M when asking for M
            res = await client.search_pieces(query="blusa bolinhas", size="M")
            self.assertEqual(res.payload["matched_count"], 1)
            self.assertEqual(res.payload["pieces"][0]["price_brl"], "R$ 50,00")
            self.assertIn(5000, res.authorized_cents)

            # São Lourenço local quote -> motoboy + free personal pickup
            sl = await client.quote_shipping("37470-000", ["cl-1797792337527-f0d68f"])
            self.assertTrue(sl.payload["ok"])
            self.assertEqual(sl.payload["tipo"], "local")
            names_sl = [o["nome"] for o in sl.payload["shipping_options"]]
            self.assertIn("Motoboy em São Lourenço", names_sl)
            self.assertIn("Retirada pessoal em São Lourenço", names_sl)

            # São Paulo quote -> Correios + J&T + exact totals authorized
            sp = await client.quote_shipping("04538-132", ["cl-1797792337527-f0d68f"])
            self.assertTrue(sp.payload["ok"])
            self.assertEqual(sp.payload["subtotal_brl"], "R$ 50,00")
            self.assertIn(1507, sp.authorized_cents)
            self.assertIn(6507, sp.authorized_cents)  # R$ 50,00 + R$ 15,07

            # Checkout on sold piece refuses cleanly
            sold_chk = await client.build_checkout_plan(["cl-sold-0001"])
            self.assertFalse(sold_chk.payload["ready"])
            self.assertIn("Vestido Vintage Vendido", sold_chk.payload["sold_pieces"])

            # Checkout on live piece with CEP succeeds with Pix + 10x info
            live_chk = await client.build_checkout_plan(["cl-1797792337527-f0d68f"], cep="04538132", preferred_shipping="J&T")
            self.assertTrue(live_chk.payload["ready"])
            self.assertEqual(live_chk.payload["shipping"]["chosen_option"]["total_com_frete_brl"], "R$ 65,07")

            # Official policy check
            pol = client.get_policy("trocas e devoluções")
            self.assertEqual(pol["topic"], "trocas")
            self.assertIn("7 dias", pol["policy_ptbr"])

            # Smart live store context matches relevant pieces & authorizes every piece price
            ctx = await client.build_live_store_context(user_text="vestido vendido ou bolsa")
            self.assertEqual(ctx.payload["live_count"], 2)
            self.assertIn("Bolsa de Crochê Branca Transversal Artesanal", ctx.payload["context_block"])
            self.assertIn("Vestido Vintage Vendido", ctx.payload["context_block"])  # flagged under sold
            self.assertIn(5000, ctx.authorized_cents)
            self.assertIn(12000, ctx.authorized_cents)
            self.assertIn(0, ctx.authorized_cents)

        asyncio.run(_run())

    def test_orchestrator_runs_cabide_livre_tools_guardrail_url_preview_and_speech_clean(self):
        async def _run():
            niche = get_niche_profile("cabide_livre")
            sched, procs = niche.build_starter_scheduling_engine()
            sent_wa: List[Dict[str, Any]] = []
            wa = WhatsAppCloudClient(
                WhatsAppConfig("1579252921932760", "tok"),
                on_post_json=lambda ep, pl: asyncio.sleep(0, result=sent_wa.append(pl) or {"ok": True}),
            )

            # Verify TTS speech normalizer strips raw URLs cleanly
            spoken = normalize_for_ptbr_speech(
                "A blusa tá R$ 50,00 e o link é https://nandalin.com/cabide-livre/pecas/blusa-5b1705/."
            )
            self.assertNotIn("https://", spoken)
            self.assertIn("cinquenta reais", spoken)

            # Verify WhatsApp text payload turns on preview_url for Cabide Livre links
            pl = wa.build_text_payload("5511999990000", "Olha a peça: https://nandalin.com/cabide-livre/pecas/x/")
            self.assertTrue(pl["text"]["preview_url"])

            # Mock LLM calling calculate_cabide_shipping when customer sends CEP -> exact R$ passes guardrail!
            step = {"n": 0}

            async def _mock_llm(url, headers, payload, timeout):
                step["n"] += 1
                tool_names = [t["function"]["name"] for t in (payload.get("tools") or [])]
                if step["n"] == 1:
                    self.assertIn("calculate_cabide_shipping", tool_names)
                    self.assertNotIn("screen_clinical_safety", tool_names)
                    return {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "tc_ship",
                                            "type": "function",
                                            "function": {
                                                "name": "calculate_cabide_shipping",
                                                "arguments": json.dumps(
                                                    {"cep": "04538-132", "piece_ids": ["cl-1797792337527-f0d68f"]}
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
                                    "Pro CEP 04538-132 a blusa sai R$ 50,00 e pela J&T Express o frete fica R$ 15,07 "
                                    "(total R$ 65,07 em até 7 dias úteis). Como é peça única, já pode garantir aqui: "
                                    "https://nandalin.com/cabide-livre/pecas/blusa-de-botoes-bege-com-bolinhas-brancas-5b1705/"
                                ),
                            }
                        }
                    ]
                }

            tenant = TenantConfig(
                tenant_id="ten_cabide_livre",
                business_name="Cabide Livre",
                niche_slug="cabide_livre",
                whatsapp_phone_number_id="1579252921932760",
                persona_name="Bruna",
            )
            orch = PronttoOmnimodalOrchestrator(
                memory=WorkingMemoryStore(),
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
                cabide_client=self._build_mock_client(),
            )

            r = await orch.handle_flushed_turn(
                "5535999991111",
                [
                    BufferedInboundChunk(
                        "5535999991111",
                        "m1",
                        "text",
                        "Quanto fica o frete da blusa de bolinhas pro CEP 04538-132?",
                        phone_number_id="1579252921932760",
                    )
                ],
                tenant=tenant,
            )
            self.assertFalse(r["guardrail_blocked"])
            self.assertEqual(r["niche"], "cabide_livre")
            self.assertIn("calculate_cabide_shipping", r["tools_called"])
            self.assertEqual(r["behavioral"]["closing_window"], "gran_finale")
            self.assertIn("R$ 65,07", r["final_text"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
