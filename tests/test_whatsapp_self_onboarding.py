from __future__ import annotations

import asyncio
import unittest
from typing import Any, Dict, Tuple

from packages.integrations.whatsapp_onboarding import (
    WhatsAppAutoProvisioner,
    normalize_phone_digits,
    open_secret,
    phones_match,
    seal_secret,
)


class TestWhatsAppSelfOnboarding(unittest.TestCase):
    def test_token_seal_and_open_roundtrip_and_tamper_rejection(self):
        raw = "EAAB_super_secret_token_1234567890"
        sealed = seal_secret(raw, master_secret="unit-test-master")
        self.assertTrue(sealed.startswith("encv1:"))
        self.assertNotIn(raw, sealed)
        self.assertEqual(open_secret(sealed, master_secret="unit-test-master"), raw)
        # Wrong master key or tampered ciphertext returns empty string
        self.assertEqual(open_secret(sealed, master_secret="wrong-key"), "")
        tampered = sealed[:-2] + ("AA" if not sealed.endswith("AA") else "BB")
        self.assertEqual(open_secret(tampered, master_secret="unit-test-master"), "")

    def test_phone_matching_handles_brazilian_format_and_ninth_digit(self):
        self.assertEqual(normalize_phone_digits("(35) 99884-4910"), "5535998844910")
        self.assertTrue(phones_match("+55 (22) 99884-4910", "5522998844910"))
        self.assertTrue(phones_match("22 9884-4910", "+55 22 99884-4910"))
        self.assertTrue(phones_match("+1 555-933-7518", "15559337518"))
        self.assertFalse(phones_match("+55 35 99999-1111", "+55 35 99999-2222"))

    def test_provision_by_phone_number_auto_discovers_subscribes_registers_and_diagnoses(self):
        async def _run():
            posts = []

            async def _mock_get(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, Dict[str, Any]]:
                if "/me/businesses" in url:
                    return 200, {
                        "data": [
                            {
                                "id": "biz_1",
                                "name": "Loja Exemplo",
                                "owned_whatsapp_business_accounts": {
                                    "data": [
                                        {
                                            "id": "waba_999",
                                            "name": "Minha Loja",
                                            "phone_numbers": {
                                                "data": [
                                                    {
                                                        "id": "pid_777",
                                                        "display_phone_number": "+55 35 99888-7766",
                                                        "verified_name": "Loja Exemplo",
                                                        "status": "PENDING",
                                                    }
                                                ]
                                            },
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                if "/pid_777" in url:
                    return 200, {
                        "id": "pid_777",
                        "display_phone_number": "+55 35 99888-7766",
                        "verified_name": "Loja Exemplo",
                        "name_status": "APPROVED",
                        "status": "CONNECTED",
                        "health_status": {"can_send_message": "AVAILABLE", "entities": []},
                    }
                return 404, {}

            async def _mock_post(
                url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
            ) -> Tuple[int, Dict[str, Any]]:
                posts.append((url, payload))
                return 200, {"success": True}

            prov = WhatsAppAutoProvisioner(
                meta_app_id="4604994273152013",
                meta_app_secret="sec_123",
                default_access_token="EAA_master_token",
                http_get_json=_mock_get,
                http_post_json=_mock_post,
            )

            # User only types "(35) 99888-7766" — zero IDs, zero manual webhook!
            res = await prov.provision_by_phone_number("(35) 99888-7766")
            self.assertTrue(res.ok)
            self.assertEqual(res.phone_number_id, "pid_777")
            self.assertEqual(res.waba_id, "waba_999")
            self.assertTrue(res.webhook_subscribed)
            self.assertTrue(res.cloud_registered)
            self.assertTrue(res.health.ready_to_reply)
            self.assertTrue(any("/waba_999/subscribed_apps" in u for u, _ in posts))
            self.assertTrue(any("/pid_777/register" in u for u, _ in posts))

        asyncio.run(_run())

    def test_embedded_signup_exchanges_code_and_translates_meta_health_blockers(self):
        async def _run():
            async def _mock_get(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, Dict[str, Any]]:
                if "/oauth/access_token" in url:
                    return 200, {"access_token": "EAA_exchanged_biz_token"}
                if "/pid_555" in url:
                    return 200, {
                        "id": "pid_555",
                        "display_phone_number": "+1 555-933-7518",
                        "verified_name": "Cabide Livre",
                        "name_status": "AVAILABLE_WITHOUT_REVIEW",
                        "status": "CONNECTED",
                        "health_status": {
                            "can_send_message": "BLOCKED",
                            "entities": [
                                {
                                    "entity_type": "WABA",
                                    "errors": [{"error_code": 141006, "error_description": "payment issue"}],
                                }
                            ],
                        },
                    }
                return 200, {"data": []}

            async def _mock_post(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Tuple[int, Dict[str, Any]]:
                return 200, {"success": True}

            prov = WhatsAppAutoProvisioner(
                meta_app_id="4604994273152013",
                meta_app_secret="sec_123",
                http_get_json=_mock_get,
                http_post_json=_mock_post,
            )
            res = await prov.provision_via_embedded_signup(
                code="oauth_code_abc", waba_id="waba_555", phone_number_id="pid_555"
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.access_token, "EAA_exchanged_biz_token")
            self.assertFalse(res.health.ready_to_reply)
            self.assertTrue(any("#141006" in w for w in res.health.warnings_ptbr))

        asyncio.run(_run())

    def test_disconnect_unsubscribes_webhook_and_optional_deregister(self):
        async def _run():
            deletes = []
            posts = []

            async def _mock_delete(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, Dict[str, Any]]:
                deletes.append(url)
                return 200, {"success": True}

            async def _mock_post(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Tuple[int, Dict[str, Any]]:
                posts.append((url, payload))
                return 200, {"success": True}

            prov = WhatsAppAutoProvisioner(
                default_access_token="EAA_token",
                http_post_json=_mock_post,
                http_delete_json=_mock_delete,
            )

            # Full disconnect + deregister
            res = await prov.disconnect_number(
                phone_number_id="pid_111",
                waba_id="waba_111",
                unsubscribe_webhook=True,
                deregister_cloud_api=True,
                shared_waba_in_use=False,
            )
            self.assertTrue(res.ok)
            self.assertTrue(res.webhook_unsubscribed)
            self.assertTrue(res.cloud_deregistered)
            self.assertTrue(any("/waba_111/subscribed_apps" in u for u in deletes))
            self.assertTrue(any("/pid_111/deregister" in u for u, _ in posts))

            # Shared WABA keeps webhook active so other numbers keep working
            deletes.clear()
            posts.clear()
            res_shared = await prov.disconnect_number(
                phone_number_id="pid_222",
                waba_id="waba_111",
                unsubscribe_webhook=True,
                deregister_cloud_api=False,
                shared_waba_in_use=True,
            )
            self.assertTrue(res_shared.ok)
            self.assertFalse(res_shared.webhook_unsubscribed)
            self.assertEqual(deletes, [])
            self.assertEqual(posts, [])

        asyncio.run(_run())

    def test_tenant_registry_disconnect_blocks_webhook_routing_and_allows_reconnect(self):
        from packages.niches import TenantConfig, TenantRegistryStore

        t1 = TenantConfig(
            tenant_id="ten_loja_a",
            business_name="Loja A",
            niche_slug="cabide_livre",
            whatsapp_phone_number_id="pid_a",
            whatsapp_display_number="+55 35 99999-0001",
            whatsapp_waba_id="waba_shared",
            whatsapp_access_token="tok_a",
        )
        t2 = TenantConfig(
            tenant_id="ten_loja_b",
            business_name="Loja B",
            niche_slug="estetica",
            whatsapp_phone_number_id="pid_b",
            whatsapp_display_number="+55 35 99999-0002",
            whatsapp_waba_id="waba_shared",
            whatsapp_access_token="tok_b",
        )
        store = TenantRegistryStore(default_tenant=t1)
        store.register(t2)

        # Both share waba_shared
        self.assertTrue(store.has_other_active_tenant_on_waba("waba_shared", exclude_tenant_id="ten_loja_a"))

        # Disconnect Loja A -> must immediately stop resolving pid_a (even with default fallback!)
        unlinked, old_pid, old_waba = store.disconnect_tenant_whatsapp("ten_loja_a", remove_tenant=False)
        self.assertEqual(old_pid, "pid_a")
        self.assertEqual(old_waba, "waba_shared")
        self.assertEqual(unlinked.whatsapp_phone_number_id, "")
        self.assertEqual(unlinked.whatsapp_access_token, "")
        self.assertIsNone(store.resolve_for_phone_number_id("pid_a"))
        self.assertIsNone(store.resolve_for_phone_number_id("pid_a", allow_default_fallback=False))
        # Loja B continues unaffected, and now no OTHER tenant shares waba_shared
        self.assertEqual(store.resolve_for_phone_number_id("pid_b").tenant_id, "ten_loja_b")
        self.assertFalse(store.has_other_active_tenant_on_waba("waba_shared", exclude_tenant_id="ten_loja_b"))

        # Reconnect Loja A -> immediately routes again!
        unlinked.whatsapp_phone_number_id = "pid_a"
        store.register(unlinked)
        self.assertEqual(store.resolve_for_phone_number_id("pid_a").tenant_id, "ten_loja_a")

        # Disconnect with remove_tenant=True removes tenant from active list
        store.disconnect_tenant_whatsapp("ten_loja_b", remove_tenant=True)
        self.assertIsNone(store.get_by_id("ten_loja_b"))
        self.assertIsNone(store.resolve_for_phone_number_id("pid_b"))


if __name__ == "__main__":
    unittest.main()
