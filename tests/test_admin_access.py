from __future__ import annotations

import os
import unittest
from unittest.mock import patch

SENHA = "senha-de-teste-bem-longa"
PROTEGIDAS = [
    ("GET", "/painel"),
    ("GET", "/api/v1/tenants"),
    ("GET", "/api/v1/whatsapp/tenants/ten_default_prontto/health"),
    ("POST", "/api/v1/whatsapp/connect-embedded"),
    ("POST", "/api/v1/whatsapp/connect-number"),
    ("POST", "/api/v1/whatsapp/disconnect-number"),
    ("POST", "/api/v1/whatsapp/tenants/ten_default_prontto/disconnect"),
    ("POST", "/api/v1/tenants/onboarding"),
    ("PATCH", "/api/v1/tenants/ten_default_prontto/niche"),
    ("PATCH", "/api/v1/tenants/active_whatsapp/niche"),
    ("GET", "/docs"),
    ("GET", "/openapi.json"),
]


class AdminAccessTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi não instalado")
        from apps.whatsapp_gateway.main import create_fastapi_app

        env = {
            "PRONTTO_ADMIN_USER": "admin",
            "PRONTTO_ADMIN_PASSWORD": SENHA,
            "DATABASE_URL": "",
            "REDIS_URL": "",
            "WHATSAPP_APP_SECRET": "",
            "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "token-teste",
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(create_fastapi_app())

    def test_protected_routes_reject_missing_and_wrong_login(self) -> None:
        for method, path in PROTEGIDAS:
            for auth in (None, ("admin", "errada"), ("outro", SENHA), ("admin", "não-ascii-ç")):
                with self.subTest(path=path, auth=auth):
                    res = self.client.request(method, path, auth=auth)
                    self.assertEqual(res.status_code, 401)
                    self.assertIn("Basic", res.headers["www-authenticate"])
                    self.assertNotIn("tenant_id", res.text)

    def test_malformed_header_is_rejected(self) -> None:
        for value in ("Basic", "Basic %%%", "Basic YWRtaW4=", "Bearer abc"):
            res = self.client.get("/api/v1/tenants", headers={"Authorization": value})
            self.assertEqual(res.status_code, 401, value)

    def test_valid_login_opens_panel_and_changes_tenant(self) -> None:
        auth = ("admin", SENHA)
        self.assertEqual(self.client.get("/painel", auth=auth).status_code, 200)
        self.assertIn("tenants", self.client.get("/api/v1/tenants", auth=auth).json())
        res = self.client.post(
            "/api/v1/tenants/onboarding",
            auth=auth,
            headers={"Origin": "http://testserver"},
            json={"business_name": "Loja Teste", "niche_slug": "cabide_livre"},
        )
        self.assertEqual(res.status_code, 200)

    def test_other_site_cannot_use_saved_login(self) -> None:
        for origin in ("https://site-malicioso.example", "null"):
            res = self.client.post(
                "/api/v1/tenants/onboarding",
                auth=("admin", SENHA),
                headers={"Origin": origin},
                json={"business_name": "Invasor", "niche_slug": "cabide_livre"},
            )
            self.assertEqual(res.status_code, 403)

    def test_without_strong_password_panel_stays_closed(self) -> None:
        for senha in ("", "curta"):
            with patch.dict(os.environ, {"PRONTTO_ADMIN_PASSWORD": senha}):
                res = self.client.get("/api/v1/tenants", auth=("admin", senha))
                self.assertEqual(res.status_code, 503)

    def test_public_routes_still_work_without_login(self) -> None:
        for path in ("/", "/health", "/api/v1/niches", "/api/v1/whatsapp/onboarding-config"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/favicon.ico").status_code, 404)
        self.assertNotEqual(self.client.head("/health").status_code, 401)
        self.assertEqual(self.client.head("/api/v1/tenants").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/sandbox/chat", json={}).status_code, 400)
        res = self.client.get(
            "/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "token-teste", "hub.challenge": "42"},
        )
        self.assertEqual((res.status_code, res.text), (200, "42"))
        self.assertEqual(self.client.post("/webhook/whatsapp", json={"entry": []}).status_code, 200)
        self.assertNotIn(self.client.post("/webhooks/pix", json={}).status_code, (401, 403, 503))


if __name__ == "__main__":
    unittest.main()
