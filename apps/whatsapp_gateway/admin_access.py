"""Login do painel: toda rota exige senha, exceto as listadas em PUBLIC_ROUTES."""
from __future__ import annotations

import base64
import binascii
import hmac
import os
from typing import Mapping, Optional, Tuple
from urllib.parse import urlsplit

MIN_PASSWORD_LENGTH = 12

# Rota nova nasce protegida. Só entra aqui o que precisa abrir sem login.
PUBLIC_ROUTES = frozenset(
    {
        ("GET", "/"),
        ("GET", "/favicon.ico"),
        ("GET", "/health"),
        ("GET", "/privacidade"),
        ("GET", "/api/v1/niches"),
        ("GET", "/api/v1/whatsapp/onboarding-config"),
        ("POST", "/api/v1/sandbox/chat"),
        ("POST", "/api/v1/sandbox/audio"),
        # Chamadas da Meta e do Pix têm verificação própria (assinatura/token).
        ("GET", "/webhook/whatsapp"),
        ("POST", "/webhook/whatsapp"),
        ("POST", "/webhooks/pix"),
    }
)


def _valid_login(authorization: str, user: str, password: str) -> bool:
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        given = base64.b64decode(encoded.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(given, f"{user}:{password}".encode("utf-8"))


def check_access(method: str, path: str, headers: Mapping[str, str]) -> Optional[Tuple[int, str]]:
    """Devolve None se liberado, ou (status, mensagem) se bloqueado."""
    if ("GET" if method == "HEAD" else method, path) in PUBLIC_ROUTES:
        return None

    password = os.getenv("PRONTTO_ADMIN_PASSWORD", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        return 503, (
            "Painel fechado: configure PRONTTO_ADMIN_PASSWORD "
            f"com pelo menos {MIN_PASSWORD_LENGTH} caracteres."
        )
    user = os.getenv("PRONTTO_ADMIN_USER", "").strip() or "admin"
    if not _valid_login(headers.get("authorization", ""), user, password):
        return 401, "Entre com o usuário e a senha do painel."

    # O navegador reenvia o login sozinho; outro site não pode se aproveitar disso.
    origin = headers.get("origin")
    if method not in ("GET", "HEAD") and origin is not None:
        if urlsplit(origin).netloc.lower() != headers.get("host", "").lower():
            return 403, "Pedido vindo de outro site foi bloqueado."
    return None
