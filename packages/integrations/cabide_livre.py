from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

from packages.domain_clinic.pricing_engine import format_brl

logger = logging.getLogger("cabide_livre_client")

HttpGetJsonFn = Callable[[str, Dict[str, str], float], Awaitable[Dict[str, Any]]]
HttpPostJsonFn = Callable[[str, Dict[str, str], Dict[str, Any], float], Awaitable[Dict[str, Any]]]

CABIDE_STORE_URL = "https://nandalin.com/cabide-livre/"
CABIDE_CATALOG_URL = "https://nandalin.com/cabide-livre/catalogo.json"
CABIDE_FRETE_INFO_URL = "https://nandalin.com/admin/api/frete"
CABIDE_FRETE_COTAR_URL = "https://nandalin.com/admin/api/frete/cotar"
CABIDE_PAGAMENTO_CONFIG_URL = "https://nandalin.com/admin/api/pagamento/config"
CABIDE_TROCAS_URL = "https://nandalin.com/trocas/"

NANDA_REFERENCE_MEASUREMENTS: Dict[str, str] = {
    "altura": "1,51 m",
    "cintura": "71 cm",
    "quadril": "98 cm",
    "coxa": "60 cm",
    "nota": (
        "Essas são as medidas da Nanda apenas como referência visual. Nem todas as peças "
        "são dela ou do tamanho dela. O Provador Virtual no site usa IA para simular o look "
        "(até 3 peças), mas não garante tamanho exato — na dúvida, ajudamos aqui no WhatsApp."
    ),
}

CABIDE_POLICIES: Dict[str, str] = {
    "trocas": (
        "Trocas e devoluções (vale para site e WhatsApp): você tem 7 dias corridos a partir do dia "
        "seguinte ao recebimento para desistir por qualquer motivo (inclusive tamanho, caimento ou cor), "
        "com reembolso integral do valor pago incluindo frete de entrega e devolução grátis. "
        "A peça só precisa voltar sem uso na rua, sem lavar e sem ajustes. "
        "Para defeito não informado na ficha, o prazo é de 90 dias. Você escolhe livremente entre "
        "dinheiro de volta (Pix na mesma conta ou estorno no cartão via Mercado Pago), troca por outra "
        "peça disponível (cada peça é única, então não há outro tamanho da mesma) ou crédito na loja. "
        f"Política completa: {CABIDE_TROCAS_URL}"
    ),
    "entregas": (
        "Em São Lourenço (MG): entrega por motoboy no mesmo dia ou em até 2 dias úteis (valor combinado "
        "no WhatsApp) ou retirada pessoal gratuita em São Lourenço (Sul de Minas). "
        "Para todo o Brasil: Correios (Mini Envios e SEDEX) e transportadoras (J&T Express), calculado "
        "na hora pelo CEP, com prazo de preparo de 2 dias úteis. Dica: o frete é de um pacote só, então "
        "outra peça pode ir junto por pouco a mais."
    ),
    "pagamento": (
        "Aceitamos Pix na hora (ao gerar o Pix no site, as peças ficam reservadas por 30 minutos enquanto "
        "o código vale), cartão de crédito em até 10x e débito pelo Mercado Pago direto na sacola do site "
        "— ou você também pode combinar e finalizar direto aqui pelo WhatsApp."
    ),
    "medidas_provador": (
        "O site tem Provador Virtual gratuito: escolha até 3 peças, envie uma foto de corpo inteiro e veja "
        "a simulação do look (como é simulação por IA, não garante tamanho exato). "
        "Medidas de referência da Nanda: altura 1,51 m, cintura 71 cm, quadril 98 cm e coxa 60 cm "
        "(nem todas as peças são dela ou do tamanho dela). Se quiser conferir caimento ou medidas de "
        "alguma peça específica, me fala qual que te ajudo!"
    ),
    "sobre": (
        "O Cabide Livre é o brechó online de moda circular com curadoria da Nanda Lin "
        "(CNPJ 36.383.775/0001-30, São Lourenço - MG, Instagram @usecabidelivre). "
        "Garimpar, curar e circular: cada peça é única, escolhida uma a uma, com foto real, "
        f"preço de garimpo e envio para todo o Brasil. Vitrine: {CABIDE_STORE_URL}"
    ),
}

# Category / search synonyms to match natural Brazilian Portuguese queries
_CATEGORY_GROUPS: Dict[str, Set[str]] = {
    "vestidos": {"vestidos"},
    "blusas": {"blusas & tricos", "tops", "cropped"},
    "tops": {"tops", "cropped", "blusas & tricos"},
    "cropped": {"cropped", "tops"},
    "saias": {"saias & shorts"},
    "shorts": {"saias & shorts"},
    "calcas": {"calcas"},
    "macacao": {"macacao"},
    "blazers": {"blazers", "jaquetas & coletes"},
    "jaquetas": {"jaquetas & coletes", "blazers"},
    "bolsas": {"bolsas"},
    "sapatos": {"sapatos"},
    "acessorios": {"bolsas", "colares", "cintos", "pulseiras", "acessorios", "brincos", "lencos", "aneis"},
    "joias": {"colares", "pulseiras", "brincos", "aneis"},
    "bijuterias": {"colares", "pulseiras", "brincos", "aneis"},
    "roupas": {
        "vestidos", "macacao", "saias & shorts", "calcas", "blusas & tricos",
        "cropped", "tops", "jaquetas & coletes", "blazers", "kimono", "outros",
    },
}


def strip_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", str(text or ""))
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()


def slugify_piece_name(name: str) -> str:
    clean = strip_accents(name)
    slug = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    return slug or "peca"


def build_piece_url(piece: Dict[str, Any]) -> str:
    """Reproduces CabideLogica.paginaPeca(p) from nandalin.com/cabide-livre/logica.js."""
    pid = str(piece.get("id") or "")
    name = str(piece.get("name") or "")
    if not pid:
        return CABIDE_STORE_URL
    digest = hashlib.sha256(pid.encode("utf-8")).hexdigest()[:6]
    return f"https://nandalin.com/cabide-livre/pecas/{slugify_piece_name(name)}-{digest}/"


def build_piece_image_url(piece: Dict[str, Any]) -> str:
    imgs = piece.get("images") or []
    first = imgs[0] if isinstance(imgs, list) and imgs else piece.get("image") or ""
    first = str(first).strip()
    if not first:
        return ""
    if first.startswith("http"):
        return first
    return f"https://nandalin.com/cabide-livre/{first.lstrip('/')}"


def size_tokens(size: Any) -> List[str]:
    """Reproduces CabideLogica.sizeTokens: 'P/M' -> ['P', 'M'], '38/40' -> ['38', '40']."""
    tokens: List[str] = []
    for part in str(size or "").split("/"):
        t = part.strip()
        if not t:
            continue
        norm = strip_accents(t)
        if norm in {"unico", "u", "un", "tamanho unico"}:
            tokens.append("UNICO")
        else:
            tokens.append(norm.upper())
    return tokens


def _installment_cents(total_cents: int, max_parc: int) -> Set[int]:
    if total_cents <= 0 or max_parc <= 1:
        return set()
    return {int(round(total_cents / k)) for k in range(2, max_parc + 1)}


def price_to_cents(price_value: Any) -> int:
    try:
        return int(round(float(price_value) * 100))
    except (TypeError, ValueError):
        return 0


async def _default_http_get_json(url: str, headers: Dict[str, str], timeout: float) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()


async def _default_http_post_json(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 500:
            resp.raise_for_status()
        try:
            return resp.json()
        except Exception:
            resp.raise_for_status()
            return {}


@dataclass
class CabideQueryResult:
    payload: Dict[str, Any]
    authorized_cents: Set[int] = field(default_factory=set)


class CabideLivreClient:
    """
    Live client for Cabide Livre (https://nandalin.com/cabide-livre/).
    Reads real-time inventory (`catalogo.json`), real shipping rates (`/admin/api/frete/cotar`),
    and active payment config (`/admin/api/pagamento/config`) with short TTL caching.
    """

    def __init__(
        self,
        http_get_json: Optional[HttpGetJsonFn] = None,
        http_post_json: Optional[HttpPostJsonFn] = None,
        catalog_ttl_sec: float = 60.0,
        config_ttl_sec: float = 300.0,
    ) -> None:
        self._get = http_get_json or _default_http_get_json
        self._post = http_post_json or _default_http_post_json
        self.catalog_ttl_sec = catalog_ttl_sec
        self.config_ttl_sec = config_ttl_sec
        self._catalog_cache: Optional[Dict[str, Any]] = None
        self._catalog_fetched_at: float = 0.0
        self._pay_cfg_cache: Optional[Dict[str, Any]] = None
        self._pay_cfg_fetched_at: float = 0.0

    async def get_catalog(self, force_refresh: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        if (
            not force_refresh
            and self._catalog_cache is not None
            and (now - self._catalog_fetched_at) < self.catalog_ttl_sec
        ):
            return self._catalog_cache
        url = f"{CABIDE_CATALOG_URL}?t={int(time.time())}"
        data = await self._get(url, {"Accept": "application/json", "User-Agent": "Prontto-CabideLivre/1.0"}, 12.0)
        if isinstance(data, dict):
            self._catalog_cache = data
            self._catalog_fetched_at = now
            return data
        return self._catalog_cache or {"pieces": []}

    async def get_payment_config(self) -> Dict[str, Any]:
        now = time.monotonic()
        if self._pay_cfg_cache is not None and (now - self._pay_cfg_fetched_at) < self.config_ttl_sec:
            return self._pay_cfg_cache
        try:
            cfg = await self._get(
                CABIDE_PAGAMENTO_CONFIG_URL,
                {"Accept": "application/json", "User-Agent": "Prontto-CabideLivre/1.0"},
                8.0,
            )
            if isinstance(cfg, dict):
                self._pay_cfg_cache = cfg
                self._pay_cfg_fetched_at = now
                return cfg
        except Exception as exc:
            logger.warning("Falha ao consultar config de pagamento Cabide Livre: %s", exc)
        return self._pay_cfg_cache or {"ativo": True, "maxParcelas": 10}

    async def build_live_store_context(self, user_text: str = "") -> CabideQueryResult:
        """
        Builds a compact (~700-900 tokens, Groq TPM-safe) real-time store dossier + top matching
        live pieces for `user_text` (in <1ms from 60s-cached `catalogo.json`), while authorizing
        ALL live piece prices in the deterministic financial guardrail.
        """
        cat_data = await self.get_catalog()
        all_pieces = [p for p in (cat_data.get("pieces") or []) if isinstance(p, dict)]
        live_pieces = [p for p in all_pieces if p.get("status") == "live"]
        sold_pieces = [p for p in all_pieces if p.get("status") != "live"]

        pay_cfg = await self.get_payment_config()
        max_parc = int(pay_cfg.get("maxParcelas") or 10)

        auth_cents: Set[int] = {0}
        cat_counts: Dict[str, int] = {}
        min_c, max_c = 10**9, 0
        for p in live_pieces:
            cents = price_to_cents(p.get("price"))
            if cents > 0:
                auth_cents.add(cents)
                auth_cents.update(_installment_cents(cents, max_parc))
                min_c = min(min_c, cents)
                max_c = max(max_c, cents)
            cat_label = str(p.get("category") or "Outros")
            cat_counts[cat_label] = cat_counts.get(cat_label, 0) + 1

        cat_summary = ", ".join(f"{k} ({v})" for k, v in sorted(cat_counts.items()))

        # Smart local pre-retrieval (<1ms): rank live pieces matching user_text so LLM sees exact matches immediately
        relevant: List[Dict[str, Any]] = []
        if user_text.strip():
            search_res = await self.search_pieces(query=user_text, limit=8)
            relevant = list(search_res.payload.get("pieces") or [])

        # If user didn't mention a specific item yet, show up to 5 featured/diverse live pieces
        if not relevant:
            featured = [p for p in live_pieces if p.get("featured")]
            sample_raw = (featured + [p for p in live_pieces if p not in featured])[:5]
            relevant = [self._format_piece(p) for p in sample_raw]

        piece_lines = [
            f"- [{p['id']}] {p['name']} | {p['category']} | Tam {p['size']} | {p['price_brl']} | {p['url']}"
            for p in relevant
        ]

        # Check if user asked about a recently sold piece
        sold_hits: List[str] = []
        if user_text.strip():
            norm_u = strip_accents(user_text)
            u_words = [w for w in re.findall(r"[a-z0-9]+", norm_u) if len(w) >= 4]
            for sp in sold_pieces:
                sp_norm = strip_accents(f"{sp.get('name', '')} {sp.get('category', '')}")
                if any(w in sp_norm for w in u_words):
                    sold_hits.append(str(sp.get("name") or ""))
        sold_note = (
            f"\nATENÇÃO — PEÇA(S) JÁ VENDIDA(S) (indisponíveis): {', '.join(sold_hits)}"
            if sold_hits
            else ""
        )

        price_range = (
            f"de {format_brl(min_c)} a {format_brl(max_c)}"
            if min_c <= max_c and max_c > 0
            else "preço de garimpo"
        )
        dossier = (
            "=== CONHECIMENTO OFICIAL CABIDE LIVRE (AO VIVO) ===\n"
            f"LOJA: Brechó online Cabide Livre da Nanda Lin (São Lourenço - MG, CNPJ 36.383.775/0001-30, @usecabidelivre, {CABIDE_STORE_URL}).\n"
            "CONCEITO: Moda circular com curadoria da Nanda ('garimpar, curar e circular'). Cada peça é ÚNICA (1 unidade só, sem outro tamanho da mesma).\n"
            f"PAGAMENTO: Pix no site (reserva 30 min) ou cartão em até {max_parc}x / débito via Mercado Pago, ou fechamento assistido aqui no WhatsApp.\n"
            "FRETE/ENTREGA: São Lourenço (MG): motoboy no mesmo dia ou até 2 dias úteis (a combinar) OU retirada pessoal grátis. "
            "Todo o Brasil: Correios (Mini Envios, SEDEX) e J&T Express via `calculate_cabide_shipping(cep, piece_ids)` (preparo 2 dias úteis; pacote único).\n"
            "MEDIDAS/PROVADOR: Provador Virtual IA gratuito no site (até 3 peças; não garante tamanho exato). Medidas ref. Nanda: 1,51 m, cintura 71 cm, quadril 98 cm, coxa 60 cm.\n"
            f"TROCAS ({CABIDE_TROCAS_URL}): 7 dias corridos grátis com reembolso integral (inclui frete) por qualquer motivo; 90 dias defeito não informado; cliente escolhe dinheiro de volta, troca por outra peça disponível ou crédito.\n"
            f"ESTOQUE TOTAL AGORA: {len(live_pieces)} peças únicas disponíveis ({price_range}) — Categorias: {cat_summary}.\n"
            "PEÇAS REAIS DISPONÍVEIS RELEVANTES PARA ESTA MENSAGEM (NUNCA invente peça fora daqui ou das tools; para outra categoria/tamanho chame `search_cabide_catalog`):\n"
            + "\n".join(piece_lines)
            + sold_note
        )
        return CabideQueryResult(
            payload={"context_block": dossier, "live_count": len(live_pieces)},
            authorized_cents=auth_cents,
        )

    @staticmethod
    def _format_piece(piece: Dict[str, Any]) -> Dict[str, Any]:
        cents = price_to_cents(piece.get("price"))
        return {
            "id": str(piece.get("id") or ""),
            "name": str(piece.get("name") or ""),
            "category": str(piece.get("category") or ""),
            "size": str(piece.get("size") or ""),
            "price_brl": format_brl(cents),
            "price_cents": cents,
            "condition": str(piece.get("condition") or "Seminova"),
            "status": str(piece.get("status") or "live"),
            "story": str(piece.get("story") or ""),
            "url": build_piece_url(piece),
            "image_url": build_piece_image_url(piece),
        }

    async def search_pieces(
        self,
        query: str = "",
        category: str = "",
        size: str = "",
        max_price_brl: Optional[float] = None,
        limit: int = 5,
    ) -> CabideQueryResult:
        cat_data = await self.get_catalog()
        all_pieces = [p for p in (cat_data.get("pieces") or []) if isinstance(p, dict)]
        live_pieces = [p for p in all_pieces if p.get("status") == "live"]

        norm_cat = strip_accents(category).strip()
        allowed_cats = _CATEGORY_GROUPS.get(norm_cat)
        norm_size_tokens = set(size_tokens(size)) if size else set()
        _STOPWORDS = {
            "de", "da", "do", "das", "dos", "com", "sem", "para", "pra", "pro", "por",
            "um", "uma", "uns", "umas", "ou", "se", "em", "no", "na", "nos", "nas",
            "tem", "têm", "tenho", "voce", "voces", "vc", "vcs", "algum", "alguma",
            "alguns", "algumas", "quero", "queria", "ver", "saber", "falar", "pode",
            "poderia", "me", "te", "peca", "pecas", "roupa", "roupas", "estilo",
            "especifico", "especifica", "tamanho", "tam", "essa", "esse", "aqui",
            "sobre", "mais", "muito", "bem", "disponivel", "disponiveis", "agora",
            "qual", "quais", "como", "loja", "site", "cabide", "livre",
        }
        query_words = [
            w
            for w in re.findall(r"[a-z0-9]+", strip_accents(query))
            if len(w) >= 2 and w not in _STOPWORDS
        ]

        scored: List[Tuple[int, Dict[str, Any]]] = []
        for p in live_pieces:
            p_cat_norm = strip_accents(p.get("category", ""))
            if norm_cat:
                if allowed_cats is not None:
                    if p_cat_norm not in allowed_cats:
                        continue
                elif norm_cat not in p_cat_norm and p_cat_norm not in norm_cat:
                    continue

            if norm_size_tokens:
                p_sizes = set(size_tokens(p.get("size", "")))
                if not (p_sizes & norm_size_tokens):
                    continue

            p_cents = price_to_cents(p.get("price"))
            if max_price_brl is not None and p_cents > int(round(max_price_brl * 100)):
                continue

            haystack = strip_accents(
                f"{p.get('name', '')} {p.get('category', '')} {p.get('story', '')} {p.get('tag', '')} {p.get('size', '')}"
            )
            score = 1
            if query_words:
                hits = 0
                for w in query_words:
                    # Handle basic Portuguese singular/plural match (vestidos/vestido, bolsas/bolsa)
                    stem = w[:-1] if len(w) > 4 and w.endswith("s") else w
                    if w in haystack or (len(stem) >= 3 and stem in haystack):
                        hits += 1
                    elif w in _CATEGORY_GROUPS and p_cat_norm in _CATEGORY_GROUPS[w]:
                        hits += 1
                    elif stem + "s" in _CATEGORY_GROUPS and p_cat_norm in _CATEGORY_GROUPS[stem + "s"]:
                        hits += 1
                if hits == 0:
                    continue
                score += hits * 10
                # Bonus if featured or exact name match
                if strip_accents(query).strip() in strip_accents(p.get("name", "")):
                    score += 20
            if p.get("featured"):
                score += 2
            scored.append((score, p))

        scored.sort(key=lambda item: (-item[0], price_to_cents(item[1].get("price"))))
        top = [self._format_piece(p) for _, p in scored[: max(1, min(limit, 8))]]
        auth_cents = {item["price_cents"] for item in top if item["price_cents"] > 0}
        # Also authorize store min price (e.g. R$ 15) if catalog has pieces
        live_prices = [price_to_cents(p.get("price")) for p in live_pieces if price_to_cents(p.get("price")) > 0]
        if live_prices:
            auth_cents.add(min(live_prices))
            auth_cents.add(max(live_prices))

        categories_available = sorted({str(p.get("category") or "") for p in live_pieces if p.get("category")})
        return CabideQueryResult(
            payload={
                "total_live_in_store": len(live_pieces),
                "matched_count": len(scored),
                "pieces": top,
                "available_categories": categories_available,
                "store_url": CABIDE_STORE_URL,
                "note": "Todas as peças são únicas (só existe 1 unidade de cada).",
            },
            authorized_cents=auth_cents,
        )

    async def get_piece_details(self, piece_id_or_name: str) -> CabideQueryResult:
        cat_data = await self.get_catalog()
        all_pieces = [p for p in (cat_data.get("pieces") or []) if isinstance(p, dict)]
        needle = strip_accents(piece_id_or_name).strip()

        found: Optional[Dict[str, Any]] = None
        for p in all_pieces:
            if str(p.get("id", "")).strip().lower() == needle:
                found = p
                break
        if found is None and needle:
            best_hits = 0
            needle_words = [w for w in re.findall(r"[a-z0-9]+", needle) if len(w) >= 2]
            for p in all_pieces:
                p_name = strip_accents(p.get("name", ""))
                if needle in p_name:
                    found = p
                    break
                hits = sum(1 for w in needle_words if w in p_name)
                if hits > best_hits:
                    best_hits = hits
                    found = p

        if found is None:
            return CabideQueryResult(
                payload={"found": False, "message": "Não encontrei essa peça exata no catálogo atual."}
            )

        formatted = self._format_piece(found)
        auth = {formatted["price_cents"]} if formatted["price_cents"] > 0 else set()
        pay_cfg = await self.get_payment_config()
        max_parc = int(pay_cfg.get("maxParcelas") or 10)
        if formatted["price_cents"] > 0 and max_parc > 1:
            auth.update(_installment_cents(formatted["price_cents"], max_parc))
        return CabideQueryResult(
            payload={
                "found": True,
                "available": formatted["status"] == "live",
                "piece": formatted,
                "max_installments": max_parc,
                "nanda_reference_measurements": NANDA_REFERENCE_MEASUREMENTS,
            },
            authorized_cents=auth,
        )

    async def _resolve_piece_objects(
        self, piece_refs: Sequence[str], force_refresh: bool = False
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        cat_data = await self.get_catalog(force_refresh=force_refresh)
        all_pieces = [p for p in (cat_data.get("pieces") or []) if isinstance(p, dict)]
        by_id = {str(p.get("id")): p for p in all_pieces}

        matched: List[Dict[str, Any]] = []
        missing: List[str] = []
        for ref in piece_refs:
            r = str(ref or "").strip()
            if not r:
                continue
            if r in by_id:
                matched.append(by_id[r])
                continue
            # Fuzzy fallback by piece name
            r_norm = strip_accents(r)
            candidate = next(
                (p for p in all_pieces if r_norm in strip_accents(p.get("name", ""))),
                None,
            )
            if candidate is not None:
                matched.append(candidate)
            else:
                missing.append(r)
        return matched, missing

    async def quote_shipping(
        self, cep: str, piece_refs: Sequence[str]
    ) -> CabideQueryResult:
        clean_cep = re.sub(r"\D", "", str(cep or ""))[:8]
        if len(clean_cep) != 8:
            return CabideQueryResult(
                payload={"ok": False, "error": "CEP inválido — precisa ter 8 números (ex.: 37470-000)."}
            )

        pieces, missing = await self._resolve_piece_objects(piece_refs)
        if not pieces:
            # If customer asked shipping cost without naming a piece yet, quote using 1st live piece as reference
            cat_data = await self.get_catalog()
            live = [p for p in (cat_data.get("pieces") or []) if p.get("status") == "live"]
            if live:
                pieces = [live[0]]
            else:
                return CabideQueryResult(
                    payload={"ok": False, "error": "Nenhuma peça selecionada para cotar frete."}
                )

        piece_ids = [str(p["id"]) for p in pieces]
        subtotal_cents = sum(price_to_cents(p.get("price")) for p in pieces)
        auth_cents: Set[int] = {subtotal_cents} if subtotal_cents > 0 else set()
        for p in pieces:
            c = price_to_cents(p.get("price"))
            if c > 0:
                auth_cents.add(c)

        resp = await self._post(
            CABIDE_FRETE_COTAR_URL,
            {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Painel": "1",
                "User-Agent": "Prontto-CabideLivre/1.0",
            },
            {"cep": clean_cep, "pecas": piece_ids},
            12.0,
        )

        if resp.get("erro"):
            return CabideQueryResult(
                payload={"ok": False, "cep": clean_cep, "error": str(resp["erro"])},
                authorized_cents=auth_cents,
            )

        pay_cfg = await self.get_payment_config()
        max_parc = int(pay_cfg.get("maxParcelas") or 10)
        formatted_cep = f"{clean_cep[:5]}-{clean_cep[5:]}"
        tipo = str(resp.get("tipo") or "")
        options_out: List[Dict[str, Any]] = []

        if tipo == "local":
            local_c = resp.get("precoC")
            if isinstance(local_c, (int, float)) and local_c > 0:
                lc_int = int(round(local_c))
                auth_cents.add(lc_int)
                auth_cents.add(subtotal_cents + lc_int)
                local_price_label = format_brl(lc_int)
                total_brl = format_brl(subtotal_cents + lc_int)
            elif local_c == 0:
                local_price_label = "Sem custo"
                total_brl = format_brl(subtotal_cents)
            else:
                local_price_label = "A combinar no WhatsApp"
                total_brl = format_brl(subtotal_cents)
            options_out.append(
                {
                    "nome": "Motoboy em São Lourenço",
                    "preco_brl": local_price_label,
                    "prazo": "No mesmo dia ou em até 2 dias úteis",
                    "total_com_frete_brl": total_brl,
                }
            )
            if resp.get("retirada"):
                auth_cents.add(0)
                options_out.append(
                    {
                        "nome": "Retirada pessoal em São Lourenço",
                        "preco_brl": "Sem custo (grátis)",
                        "prazo": "Endereço e horário combinados pelo WhatsApp",
                        "total_com_frete_brl": format_brl(subtotal_cents),
                    }
                )
        elif tipo == "envio":
            for opt in resp.get("opcoes") or []:
                p_cents = int(round(opt.get("precoC") or 0))
                total_c = subtotal_cents + p_cents
                if p_cents > 0:
                    auth_cents.add(p_cents)
                if total_c > 0:
                    auth_cents.add(total_c)
                    auth_cents.update(_installment_cents(total_c, max_parc))
                dias = int(opt.get("dias") or 0)
                options_out.append(
                    {
                        "nome": str(opt.get("nome") or "Envio"),
                        "selo": str(opt.get("selo") or ""),
                        "preco_brl": format_brl(p_cents) if p_cents > 0 else "Sem custo",
                        "prazo": f"até {dias} {'dia útil' if dias == 1 else 'dias úteis'}" if dias else "a confirmar",
                        "total_com_frete_brl": format_brl(total_c),
                    }
                )
            if resp.get("retirada"):
                auth_cents.add(0)
                options_out.append(
                    {
                        "nome": "Retirada pessoal em São Lourenço (Sul de Minas)",
                        "preco_brl": "Sem custo (grátis)",
                        "prazo": "Endereço e horário combinados pelo WhatsApp",
                        "total_com_frete_brl": format_brl(subtotal_cents),
                    }
                )
        else:
            options_out.append(
                {
                    "nome": "Frete combinado pelo WhatsApp",
                    "preco_brl": "A combinar",
                    "prazo": str(resp.get("motivo") or "Combinamos a melhor opção juntas"),
                    "total_com_frete_brl": format_brl(subtotal_cents),
                }
            )

        if subtotal_cents > 0 and max_parc > 1:
            auth_cents.update(_installment_cents(subtotal_cents, max_parc))

        return CabideQueryResult(
            payload={
                "ok": True,
                "cep": formatted_cep,
                "tipo": tipo,
                "pieces_quoted": [
                    {"id": p["id"], "name": p["name"], "size": p.get("size"), "price_brl": format_brl(price_to_cents(p.get("price")))}
                    for p in pieces
                ],
                "missing_refs": missing,
                "subtotal_brl": format_brl(subtotal_cents),
                "max_installments": max_parc,
                "shipping_options": options_out,
                "bundle_tip": (
                    "O frete é de um pacote só: se quiser levar outra peça junto, quase não muda o envio."
                    if tipo == "envio"
                    else ""
                ),
            },
            authorized_cents=auth_cents,
        )

    async def build_checkout_plan(
        self,
        piece_refs: Sequence[str],
        cep: Optional[str] = None,
        preferred_shipping: Optional[str] = None,
    ) -> CabideQueryResult:
        # Always force-refresh live catalog before confirming checkout!
        pieces, missing = await self._resolve_piece_objects(piece_refs, force_refresh=True)
        available = [p for p in pieces if p.get("status") == "live"]
        sold = [p for p in pieces if p.get("status") != "live"]

        if not available:
            return CabideQueryResult(
                payload={
                    "ready": False,
                    "sold_pieces": [p.get("name") for p in sold],
                    "missing_refs": missing,
                    "message": "Poxa, essa peça acabou de circular (já foi vendida). Como cada peça é única, posso buscar opções parecidas disponíveis agora!",
                }
            )

        subtotal_cents = sum(price_to_cents(p.get("price")) for p in available)
        pay_cfg = await self.get_payment_config()
        max_parc = int(pay_cfg.get("maxParcelas") or 10)
        auth_cents: Set[int] = {subtotal_cents}
        for p in available:
            auth_cents.add(price_to_cents(p.get("price")))
        if max_parc > 1:
            auth_cents.update(_installment_cents(subtotal_cents, max_parc))

        shipping_summary: Optional[Dict[str, Any]] = None
        if cep and len(re.sub(r"\D", "", cep)) == 8:
            ship_res = await self.quote_shipping(cep, [str(p["id"]) for p in available])
            auth_cents.update(ship_res.authorized_cents)
            if ship_res.payload.get("ok"):
                opts = ship_res.payload.get("shipping_options") or []
                chosen = opts[0] if opts else None
                if preferred_shipping and opts:
                    pref_norm = strip_accents(preferred_shipping)
                    chosen = next(
                        (o for o in opts if pref_norm in strip_accents(o.get("nome", ""))),
                        chosen,
                    )
                shipping_summary = {
                    "cep": ship_res.payload.get("cep"),
                    "tipo": ship_res.payload.get("tipo"),
                    "chosen_option": chosen,
                    "all_options": opts,
                }

        items_out = [
            {
                "id": p["id"],
                "name": p["name"],
                "size": p.get("size"),
                "price_brl": format_brl(price_to_cents(p.get("price"))),
                "url": build_piece_url(p),
            }
            for p in available
        ]
        checkout_url = items_out[0]["url"] if len(items_out) == 1 else CABIDE_STORE_URL

        return CabideQueryResult(
            payload={
                "ready": True,
                "items": items_out,
                "sold_pieces": [p.get("name") for p in sold],
                "subtotal_brl": format_brl(subtotal_cents),
                "shipping": shipping_summary,
                "payment_methods": {
                    "site_checkout_url": checkout_url,
                    "pix": "Pix na hora pelo site (reserva a peça por 30 minutos automaticamente)",
                    "card": f"Cartão de crédito em até {max_parc}x ou débito pelo Mercado Pago no site",
                    "whatsapp_assisted": "Também pode finalizar/reservar por aqui (informando nome completo e endereço) ou combinar motoboy/retirada em São Lourenço.",
                },
            },
            authorized_cents=auth_cents,
        )

    @staticmethod
    def get_policy(topic: str) -> Dict[str, Any]:
        key = strip_accents(topic).strip()
        if any(k in key for k in ("troca", "devol", "reembols", "defeito", "arrepend")):
            chosen = "trocas"
        elif any(k in key for k in ("frete", "entreg", "envio", "motoboy", "retir", "correio", "prazo")):
            chosen = "entregas"
        elif any(k in key for k in ("pag", "pix", "cart", "parcel", "mercado")):
            chosen = "pagamento"
        elif any(k in key for k in ("medid", "provador", "tamanh", "caiment")):
            chosen = "medidas_provador"
        else:
            chosen = "sobre"
        return {
            "topic": chosen,
            "policy_ptbr": CABIDE_POLICIES[chosen],
            "store_url": CABIDE_STORE_URL,
            "trocas_url": CABIDE_TROCAS_URL,
        }
