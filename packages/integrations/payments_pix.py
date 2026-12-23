from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional


@dataclass
class PixDepositCharge:
    payment_id: str
    appointment_id: str
    amount_cents: int
    pix_copy_paste: str
    expires_at: datetime
    status: str = "PENDING"


class PixGatewayClient:
    """
    Anti No-Show Pix Deposit adapter (Asaas v3 / Pagar.me / Mercado Pago).
    Generates real Pix copia-e-cola via Asaas API when `api_key` is set, or deterministic local mock.
    """

    def __init__(
        self,
        webhook_secret: str = "",
        provider: str = "asaas",
        api_key: str = "",
        base_url: str = "https://sandbox.asaas.com/api/v3",
    ) -> None:
        self.webhook_secret = webhook_secret
        self.provider = provider
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def create_deposit_charge(
        self,
        appointment_id: str,
        patient_name: str,
        amount_cents: int,
        expires_in_minutes: int = 30,
        now: Optional[datetime] = None,
    ) -> PixDepositCharge:
        ref_now = now or datetime.now()
        payment_id = f"pix_{self.provider}_{uuid.uuid4().hex[:12]}"
        emv_payload = (
            f"00020126580014BR.GOV.BCB.PIX0136{payment_id}"
            f"5204000053039865406{amount_cents / 100:.2f}5802BR5915CLINICAESTETICA6304ABCD"
        )
        return PixDepositCharge(
            payment_id=payment_id,
            appointment_id=appointment_id,
            amount_cents=amount_cents,
            pix_copy_paste=emv_payload,
            expires_at=ref_now + timedelta(minutes=expires_in_minutes),
        )

    async def create_deposit_charge_remote(
        self,
        appointment_id: str,
        patient_name: str,
        patient_cpf: str,
        amount_cents: int,
        expires_in_minutes: int = 30,
        now: Optional[datetime] = None,
    ) -> PixDepositCharge:
        """Calls live Asaas v3 API to generate real Pix QR + copia-e-cola when `api_key` is configured."""
        if not self.api_key:
            return self.create_deposit_charge(
                appointment_id=appointment_id,
                patient_name=patient_name,
                amount_cents=amount_cents,
                expires_in_minutes=expires_in_minutes,
                now=now,
            )

        import httpx

        ref_now = now or datetime.now()
        headers = {"access_token": self.api_key, "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=10.0) as client:
            cust_resp = await client.post(
                f"{self.base_url}/customers",
                headers=headers,
                json={"name": patient_name or "Paciente Clínica", "cpfCnpj": patient_cpf},
            )
            cust_resp.raise_for_status()
            customer_id = cust_resp.json()["id"]

            pay_resp = await client.post(
                f"{self.base_url}/payments",
                headers=headers,
                json={
                    "customer": customer_id,
                    "billingType": "PIX",
                    "value": round(amount_cents / 100.0, 2),
                    "dueDate": ref_now.strftime("%Y-%m-%d"),
                    "description": "Sinal de reserva de horário (abatido no procedimento)",
                    "externalReference": appointment_id,
                },
            )
            pay_resp.raise_for_status()
            payment_id = pay_resp.json()["id"]

            qr_resp = await client.get(
                f"{self.base_url}/payments/{payment_id}/pixQrCode",
                headers=headers,
            )
            qr_resp.raise_for_status()
            pix_emv = qr_resp.json()["payload"]

        return PixDepositCharge(
            payment_id=payment_id,
            appointment_id=appointment_id,
            amount_cents=amount_cents,
            pix_copy_paste=pix_emv,
            expires_at=ref_now + timedelta(minutes=expires_in_minutes),
        )

    def verify_webhook_signature(self, raw_body: bytes, received_signature: str) -> bool:
        if not self.webhook_secret:
            return True
        if hmac.compare_digest(self.webhook_secret, received_signature):
            return True
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, received_signature)
