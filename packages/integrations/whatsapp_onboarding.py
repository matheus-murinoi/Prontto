from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("whatsapp_onboarding")

HttpGetJsonFn = Callable[[str, Dict[str, str], float], Awaitable[Tuple[int, Dict[str, Any]]]]
HttpPostJsonFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Awaitable[Tuple[int, Dict[str, Any]]]]
HttpDeleteJsonFn = Callable[[str, Dict[str, str], float], Awaitable[Tuple[int, Dict[str, Any]]]]

META_GRAPH_VERSION = "v21.0"
META_GRAPH_BASE = f"https://graph.facebook.com/{META_GRAPH_VERSION}"


# ---------------------------------------------------------------------------
# Pure-stdlib authenticated symmetric encryption (Encrypt-then-MAC, zero deps)
# Used to protect per-tenant WhatsApp tokens at rest in Supabase PostgreSQL.
# ---------------------------------------------------------------------------
def _derive_keys(master_secret: str) -> Tuple[bytes, bytes]:
    raw = (master_secret or "prontto-dev-fallback-key").encode("utf-8")
    enc_key = hashlib.sha256(b"prontto:enc:" + raw).digest()
    mac_key = hashlib.sha256(b"prontto:mac:" + raw).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def seal_secret(plaintext: str, master_secret: Optional[str] = None) -> str:
    """Encrypts a secret token with random 16-byte nonce + HMAC-SHA256 authentication."""
    if not plaintext:
        return ""
    secret = master_secret or os.getenv("PRONTTO_TOKEN_ENCRYPTION_KEY") or os.getenv("DATABASE_URL") or "prontto-local-key"
    enc_key, mac_key = _derive_keys(secret)
    nonce = secrets.token_bytes(16)
    pt_bytes = plaintext.encode("utf-8")
    ks = _keystream(enc_key, nonce, len(pt_bytes))
    ct = bytes(a ^ b for a, b in zip(pt_bytes, ks))
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    return "encv1:" + base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")


def open_secret(sealed: str, master_secret: Optional[str] = None) -> str:
    """Decrypts and verifies an `encv1:...` sealed token. Returns empty string if tampered/invalid."""
    if not sealed:
        return ""
    if not sealed.startswith("encv1:"):
        return sealed  # backwards-compatible if plain value supplied in memory
    secret = master_secret or os.getenv("PRONTTO_TOKEN_ENCRYPTION_KEY") or os.getenv("DATABASE_URL") or "prontto-local-key"
    enc_key, mac_key = _derive_keys(secret)
    try:
        blob = base64.urlsafe_b64decode(sealed[6:].encode("ascii"))
        if len(blob) < 48:
            return ""
        nonce, tag, ct = blob[:16], blob[16:48], blob[48:]
        expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            return ""
        ks = _keystream(enc_key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")
    except Exception:
        return ""


def normalize_phone_digits(phone: str) -> str:
    """Strips formatting from phone numbers, normalizing Brazil numbers cleanly."""
    digits = re.sub(r"\D", "", str(phone or ""))
    # If user typed a Brazilian mobile without country code (10 or 11 digits), prepend 55
    if len(digits) in (10, 11) and not digits.startswith("55") and not digits.startswith("1555"):
        digits = "55" + digits
    return digits


def phones_match(phone_a: str, phone_b: str) -> bool:
    """Matches two phone numbers tolerating formatting and Brazilian 9th-digit variations."""
    a = normalize_phone_digits(phone_a)
    b = normalize_phone_digits(phone_b)
    if not a or not b:
        return False
    if a == b:
        return True
    # Brazilian 9th-digit tolerance: 55 + DD + 9 + 8digits vs 55 + DD + 8digits
    def _strip_br9(num: str) -> str:
        if num.startswith("55") and len(num) == 13 and num[4] == "9":
            return num[:4] + num[5:]
        return num

    return _strip_br9(a) == _strip_br9(b) or (len(a) >= 8 and len(b) >= 8 and a[-8:] == b[-8:] and a[:4] == b[:4])


async def _default_get_json(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, Dict[str, Any]]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, headers=headers)
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text[:400]}
        return resp.status_code, data


async def _default_post_json(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
) -> Tuple[int, Dict[str, Any]]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text[:400]}
        return resp.status_code, data


async def _default_delete_json(
    url: str, headers: Dict[str, str], timeout: float
) -> Tuple[int, Dict[str, Any]]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.delete(url, headers=headers)
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text[:400]}
        return resp.status_code, data


@dataclass
class PhoneHealthReport:
    can_send_message: str
    phone_status: str
    display_phone_number: str
    verified_name: str
    name_status: str
    ready_to_reply: bool
    warnings_ptbr: List[str] = field(default_factory=list)


@dataclass
class ProvisioningStep:
    step: str
    ok: bool
    detail: str


@dataclass
class ProvisionedWhatsAppResult:
    ok: bool
    phone_number_id: str = ""
    waba_id: str = ""
    display_phone_number: str = ""
    verified_name: str = ""
    access_token: str = ""
    webhook_subscribed: bool = False
    cloud_registered: bool = False
    health: Optional[PhoneHealthReport] = None
    steps: List[ProvisioningStep] = field(default_factory=list)
    error_ptbr: str = ""


@dataclass
class DisconnectWhatsAppResult:
    ok: bool
    webhook_unsubscribed: bool = False
    cloud_deregistered: bool = False
    steps: List[ProvisioningStep] = field(default_factory=list)
    error_ptbr: str = ""


class WhatsAppAutoProvisioner:
    """
    Zero-friction automated WhatsApp Business Cloud API onboarding engine:
    1. Official Meta Embedded Signup (OAuth `code` -> token -> WABA discovery -> webhook subscribe -> register -> health).
    2. Direct Auto-Discovery by phone number (user enters ONLY their WhatsApp number -> discovers phone_number_id & WABA,
       subscribes webhook, registers on Cloud API, checks Meta health, and activates the Prontto tenant in 1 click).
    """

    def __init__(
        self,
        meta_app_id: str = "",
        meta_app_secret: str = "",
        default_access_token: str = "",
        http_get_json: Optional[HttpGetJsonFn] = None,
        http_post_json: Optional[HttpPostJsonFn] = None,
        http_delete_json: Optional[HttpDeleteJsonFn] = None,
    ) -> None:
        self.meta_app_id = meta_app_id.strip()
        self.meta_app_secret = meta_app_secret.strip()
        self.default_access_token = default_access_token.strip()
        self._get = http_get_json or _default_get_json
        self._post = http_post_json or _default_post_json
        self._delete = http_delete_json or _default_delete_json

    @staticmethod
    def _auth_headers(token: str) -> Dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async def exchange_embedded_signup_code(self, code: str) -> Tuple[Optional[str], str]:
        """Exchanges Meta Embedded Signup OAuth code for a Business Access Token."""
        if not self.meta_app_id or not self.meta_app_secret:
            return None, "META_APP_ID ou META_APP_SECRET não configurados no servidor Prontto."
        url = (
            f"{META_GRAPH_BASE}/oauth/access_token"
            f"?client_id={self.meta_app_id}"
            f"&client_secret={self.meta_app_secret}"
            f"&code={code}"
        )
        st, data = await self._get(url, {}, 15.0)
        if st == 200 and data.get("access_token"):
            return str(data["access_token"]), ""
        err_msg = (data.get("error") or {}).get("message") or str(data)
        return None, f"Não foi possível validar o código da Meta: {err_msg}"

    async def discover_accessible_numbers(self, token: str) -> List[Dict[str, str]]:
        """Lists all WhatsApp Business phone numbers reachable by the supplied Meta token."""
        found: List[Dict[str, str]] = []
        seen_ids = set()

        st, biz_data = await self._get(
            f"{META_GRAPH_BASE}/me/businesses"
            "?fields=id,name,"
            "owned_whatsapp_business_accounts{id,name,phone_numbers{id,display_phone_number,verified_name,status}},"
            "client_whatsapp_business_accounts{id,name,phone_numbers{id,display_phone_number,verified_name,status}}",
            self._auth_headers(token),
            15.0,
        )
        if st == 200:
            for biz in biz_data.get("data") or []:
                for edge in ("owned_whatsapp_business_accounts", "client_whatsapp_business_accounts"):
                    for waba in (biz.get(edge) or {}).get("data") or []:
                        waba_id = str(waba.get("id") or "")
                        waba_name = str(waba.get("name") or "")
                        for ph in (waba.get("phone_numbers") or {}).get("data") or []:
                            pid = str(ph.get("id") or "")
                            if pid and pid not in seen_ids:
                                seen_ids.add(pid)
                                found.append(
                                    {
                                        "phone_number_id": pid,
                                        "waba_id": waba_id,
                                        "waba_name": waba_name,
                                        "display_phone_number": str(ph.get("display_phone_number") or ""),
                                        "verified_name": str(ph.get("verified_name") or ""),
                                        "status": str(ph.get("status") or ""),
                                    }
                                )
        return found

    async def inspect_phone_health(self, phone_number_id: str, token: str) -> PhoneHealthReport:
        """Reads live Meta health_status and translates blockers into clear Brazilian Portuguese."""
        st, data = await self._get(
            f"{META_GRAPH_BASE}/{phone_number_id}"
            "?fields=id,display_phone_number,verified_name,name_status,status,health_status",
            self._auth_headers(token),
            15.0,
        )
        if st != 200:
            err_msg = (data.get("error") or {}).get("message") or f"HTTP {st}"
            return PhoneHealthReport(
                can_send_message="UNKNOWN",
                phone_status="UNKNOWN",
                display_phone_number="",
                verified_name="",
                name_status="UNKNOWN",
                ready_to_reply=False,
                warnings_ptbr=[f"Não foi possível consultar a saúde do número na Meta: {err_msg}"],
            )

        hs = data.get("health_status") or {}
        can_send = str(hs.get("can_send_message") or "AVAILABLE")
        phone_status = str(data.get("status") or "")
        display_num = str(data.get("display_phone_number") or "")
        verified_name = str(data.get("verified_name") or "")
        name_status = str(data.get("name_status") or "")
        warnings: List[str] = []

        for ent in hs.get("entities") or []:
            for err in ent.get("errors") or []:
                code = err.get("error_code")
                if code == 141006:
                    warnings.append(
                        "Forma de pagamento pendente na conta WhatsApp da Meta (#141006): cadastre/atualize um cartão em business.facebook.com/billing_hub."
                    )
                elif code == 131037:
                    warnings.append(
                        "Nome de exibição ainda pendente de aprovação na Meta (#131037): aprove o nome em Gerenciador do WhatsApp → Telefones."
                    )
                elif code in (138024, 138025):
                    # SIP-only warnings do NOT block regular text/audio WhatsApp messaging
                    continue
                else:
                    desc = err.get("error_description") or ""
                    if desc:
                        warnings.append(f"Aviso Meta (#{code}): {desc}")
            for info in ent.get("additional_info") or []:
                if "display name has not been approved" in str(info).lower() and name_status != "APPROVED":
                    msg = (
                        "Nome de exibição aguardando aprovação na Meta: números +1 555 virtuais só enviam mensagens "
                        "após aprovação do nome (ou use um número de chip real)."
                    )
                    if msg not in warnings:
                        warnings.append(msg)

        ready = (
            can_send in ("AVAILABLE", "LIMITED")
            and not any("#141006" in w or "#131037" in w or "aguardando aprovação" in w for w in warnings)
        )
        return PhoneHealthReport(
            can_send_message=can_send,
            phone_status=phone_status,
            display_phone_number=display_num,
            verified_name=verified_name,
            name_status=name_status,
            ready_to_reply=ready,
            warnings_ptbr=warnings,
        )

    async def _finalize_provisioning(
        self,
        token: str,
        phone_number_id: str,
        waba_id: str,
        display_phone_number: str = "",
        verified_name: str = "",
        phone_status: str = "",
        pin: str = "123456",
        steps: Optional[List[ProvisioningStep]] = None,
    ) -> ProvisionedWhatsAppResult:
        steps = list(steps or [])
        webhook_ok = False
        registered_ok = phone_status.upper() == "CONNECTED"

        # 1. Subscribe WABA to Prontto app webhook automatically
        if waba_id:
            st_sub, data_sub = await self._post(
                f"{META_GRAPH_BASE}/{waba_id}/subscribed_apps",
                self._auth_headers(token),
                {},
                15.0,
            )
            webhook_ok = st_sub == 200 and bool(data_sub.get("success", True))
            steps.append(
                ProvisioningStep(
                    step="webhook_subscribe",
                    ok=webhook_ok,
                    detail=(
                        "Webhook oficial do Prontto inscrito automaticamente na conta WhatsApp."
                        if webhook_ok
                        else f"Não foi possível inscrever webhook ({(data_sub.get('error') or {}).get('message', st_sub)})."
                    ),
                )
            )
        else:
            steps.append(
                ProvisioningStep(
                    step="webhook_subscribe",
                    ok=False,
                    detail="WABA ID não identificado para inscrição automática do webhook.",
                )
            )

        # 2. Register phone number on Cloud API if not yet CONNECTED
        if not registered_ok:
            clean_pin = re.sub(r"\D", "", pin or "123456").ljust(6, "0")[:6]
            st_reg, data_reg = await self._post(
                f"{META_GRAPH_BASE}/{phone_number_id}/register",
                self._auth_headers(token),
                {"messaging_product": "whatsapp", "pin": clean_pin},
                15.0,
            )
            registered_ok = st_reg == 200 and bool(data_reg.get("success", True))
            steps.append(
                ProvisioningStep(
                    step="cloud_register",
                    ok=registered_ok,
                    detail=(
                        "Número registrado automaticamente na WhatsApp Cloud API."
                        if registered_ok
                        else f"Registro Cloud API pendente ({(data_reg.get('error') or {}).get('message', st_reg)})."
                    ),
                )
            )
        else:
            steps.append(
                ProvisioningStep(
                    step="cloud_register",
                    ok=True,
                    detail="Número já estava conectado na WhatsApp Cloud API.",
                )
            )

        # 3. Inspect live Meta delivery health
        health = await self.inspect_phone_health(phone_number_id, token)
        display_num = health.display_phone_number or display_phone_number
        ver_name = health.verified_name or verified_name
        steps.append(
            ProvisioningStep(
                step="health_check",
                ok=health.ready_to_reply,
                detail=(
                    f"Pronto para receber e responder mensagens ({display_num})."
                    if health.ready_to_reply
                    else " | ".join(health.warnings_ptbr) or f"Status Meta: {health.can_send_message}"
                ),
            )
        )

        return ProvisionedWhatsAppResult(
            ok=True,
            phone_number_id=phone_number_id,
            waba_id=waba_id,
            display_phone_number=display_num,
            verified_name=ver_name,
            access_token=token,
            webhook_subscribed=webhook_ok,
            cloud_registered=registered_ok,
            health=health,
            steps=steps,
        )

    async def provision_via_embedded_signup(
        self,
        code: str,
        waba_id: str = "",
        phone_number_id: str = "",
        pin: str = "123456",
    ) -> ProvisionedWhatsAppResult:
        """Full 1-click Meta Embedded Signup onboarding flow."""
        steps: List[ProvisioningStep] = []
        token, err = await self.exchange_embedded_signup_code(code)
        if not token:
            return ProvisionedWhatsAppResult(
                ok=False,
                error_ptbr=err,
                steps=[ProvisioningStep("oauth_exchange", False, err)],
            )
        steps.append(ProvisioningStep("oauth_exchange", True, "Autorização oficial da Meta concluída."))

        pid = phone_number_id.strip()
        wid = waba_id.strip()
        display_num = ""
        ver_name = ""
        p_status = ""

        if not pid or not wid:
            discovered = await self.discover_accessible_numbers(token)
            if discovered:
                match = next((d for d in discovered if pid and d["phone_number_id"] == pid), discovered[0])
                pid = pid or match["phone_number_id"]
                wid = wid or match["waba_id"]
                display_num = match["display_phone_number"]
                ver_name = match["verified_name"]
                p_status = match["status"]

        if not pid:
            msg = "A conta foi autorizada na Meta, mas nenhum número do WhatsApp foi encontrado nela."
            steps.append(ProvisioningStep("discover_number", False, msg))
            return ProvisionedWhatsAppResult(ok=False, error_ptbr=msg, steps=steps)

        steps.append(
            ProvisioningStep("discover_number", True, f"Número identificado automaticamente (ID {pid}).")
        )
        return await self._finalize_provisioning(
            token=token,
            phone_number_id=pid,
            waba_id=wid,
            display_phone_number=display_num,
            verified_name=ver_name,
            phone_status=p_status,
            pin=pin,
            steps=steps,
        )

    async def provision_by_phone_number(
        self,
        phone_number: str,
        access_token: str = "",
        phone_number_id: str = "",
        waba_id: str = "",
        pin: str = "123456",
    ) -> ProvisionedWhatsAppResult:
        """
        Zero-friction provisioning where the user types ONLY their WhatsApp phone number
        (optionally providing a token if the number belongs to another Meta Business account).
        """
        steps: List[ProvisioningStep] = []
        token = (access_token or self.default_access_token).strip()
        if not token:
            return ProvisionedWhatsAppResult(
                ok=False,
                error_ptbr="Informe o token de acesso da Meta ou use o botão oficial 'Conectar com WhatsApp'.",
                steps=[ProvisioningStep("auth_check", False, "Token Meta não disponível.")],
            )

        pid = phone_number_id.strip()
        wid = waba_id.strip()
        display_num = phone_number.strip()
        ver_name = ""
        p_status = ""

        if not pid:
            discovered = await self.discover_accessible_numbers(token)
            matched = next(
                (d for d in discovered if phones_match(phone_number, d["display_phone_number"])),
                None,
            )
            if matched is None:
                available_list = ", ".join(d["display_phone_number"] for d in discovered if d["display_phone_number"])
                hint = (
                    f" Números encontrados nesta conta Meta: {available_list}."
                    if available_list
                    else " Nenhum número vinculado foi encontrado com esse acesso."
                )
                msg = (
                    f"Não encontrei o número {phone_number} pronto na API do WhatsApp.{hint} "
                    "Para conectar um número novo direto pelo celular sem configuração manual, use o botão 'Conectar com WhatsApp (Meta)'."
                )
                steps.append(ProvisioningStep("discover_number", False, msg))
                return ProvisionedWhatsAppResult(ok=False, error_ptbr=msg, steps=steps)

            pid = matched["phone_number_id"]
            wid = matched["waba_id"]
            display_num = matched["display_phone_number"]
            ver_name = matched["verified_name"]
            p_status = matched["status"]
            steps.append(
                ProvisioningStep(
                    "discover_number",
                    True,
                    f"Número {display_num} ({ver_name or 'WhatsApp Business'}) localizado automaticamente!",
                )
            )
        else:
            steps.append(
                ProvisioningStep("discover_number", True, f"Número informado por ID ({pid}).")
            )

        return await self._finalize_provisioning(
            token=token,
            phone_number_id=pid,
            waba_id=wid,
            display_phone_number=display_num,
            verified_name=ver_name,
            phone_status=p_status,
            pin=pin,
            steps=steps,
        )

    async def disconnect_number(
        self,
        *,
        phone_number_id: str = "",
        waba_id: str = "",
        access_token: str = "",
        unsubscribe_webhook: bool = True,
        deregister_cloud_api: bool = False,
        shared_waba_in_use: bool = False,
    ) -> DisconnectWhatsAppResult:
        """
        Cleanly disconnects a WhatsApp number from Meta Cloud API / webhooks.
        Meta API failures are recorded as non-fatal warnings so local disconnection
        in Prontto ALWAYS completes even if a token was already revoked on Meta.
        """
        steps: List[ProvisioningStep] = []
        token = (access_token or self.default_access_token).strip()
        webhook_unsubscribed = False
        cloud_deregistered = False

        if unsubscribe_webhook and waba_id:
            if shared_waba_in_use:
                steps.append(
                    ProvisioningStep(
                        step="webhook_unsubscribe",
                        ok=True,
                        detail=(
                            "Webhook mantido ativo nesta conta Meta (WABA) porque outro número seu "
                            "continua conectado nela; apenas este número foi desligado no Prontto."
                        ),
                    )
                )
            elif token:
                st_unsub, data_unsub = await self._delete(
                    f"{META_GRAPH_BASE}/{waba_id}/subscribed_apps",
                    self._auth_headers(token),
                    15.0,
                )
                webhook_unsubscribed = st_unsub == 200 and bool(data_unsub.get("success", True))
                err_msg = (data_unsub.get("error") or {}).get("message") or f"HTTP {st_unsub}"
                steps.append(
                    ProvisioningStep(
                        step="webhook_unsubscribe",
                        ok=webhook_unsubscribed,
                        detail=(
                            "Inscrição do webhook removida da conta WhatsApp na Meta."
                            if webhook_unsubscribed
                            else f"Aviso Meta ao remover webhook ({err_msg}); o vínculo no Prontto foi removido mesmo assim."
                        ),
                    )
                )
            else:
                steps.append(
                    ProvisioningStep(
                        step="webhook_unsubscribe",
                        ok=False,
                        detail="Sem token Meta disponível para remover webhook; vínculo removido localmente no Prontto.",
                    )
                )

        if deregister_cloud_api and phone_number_id:
            if token:
                st_dereg, data_dereg = await self._post(
                    f"{META_GRAPH_BASE}/{phone_number_id}/deregister",
                    self._auth_headers(token),
                    {},
                    15.0,
                )
                cloud_deregistered = st_dereg == 200 and bool(data_dereg.get("success", True))
                err_msg = (data_dereg.get("error") or {}).get("message") or f"HTTP {st_dereg}"
                steps.append(
                    ProvisioningStep(
                        step="cloud_deregister",
                        ok=cloud_deregistered,
                        detail=(
                            "Número desregistrado da Cloud API da Meta (liberado para uso no app WhatsApp do celular)."
                            if cloud_deregistered
                            else f"Aviso Meta ao desregistrar da Cloud API ({err_msg})."
                        ),
                    )
                )
            else:
                steps.append(
                    ProvisioningStep(
                        step="cloud_deregister",
                        ok=False,
                        detail="Sem token Meta para desregistrar da Cloud API.",
                    )
                )

        return DisconnectWhatsAppResult(
            ok=True,
            webhook_unsubscribed=webhook_unsubscribed,
            cloud_deregistered=cloud_deregistered,
            steps=steps,
        )
