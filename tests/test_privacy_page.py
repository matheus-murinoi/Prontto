from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from apps.whatsapp_gateway.privacy import render_privacy_page

DETAILS = {
    "PRIVACY_COMPANY_NAME": "Empresa <Teste> & Cia",
    "PRIVACY_CNPJ": "00.000.000/0000-00",
    "PRIVACY_CONTACT_EMAIL": "privacidade@example.com",
}


class PrivacyPageTest(unittest.TestCase):
    def test_renders_controller_details_escaped(self) -> None:
        page = render_privacy_page(DETAILS)
        self.assertIn("Empresa &lt;Teste&gt; &amp; Cia", page)
        self.assertIn("00.000.000/0000-00", page)
        self.assertIn("mailto:privacidade@example.com", page)

    def test_missing_detail_is_not_rendered(self) -> None:
        for key in DETAILS:
            self.assertIsNone(render_privacy_page({**DETAILS, key: " "}))

    def test_route(self) -> None:
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi não instalado")
        from apps.whatsapp_gateway.main import create_fastapi_app

        client = TestClient(create_fastapi_app())
        with patch.dict(os.environ, DETAILS):
            response = client.get("/privacidade")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        with patch.dict(os.environ, {key: "" for key in DETAILS}):
            self.assertEqual(client.get("/privacidade").status_code, 503)


if __name__ == "__main__":
    unittest.main()
