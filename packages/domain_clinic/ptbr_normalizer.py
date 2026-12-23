from __future__ import annotations

import re

_UNITS = [
    "", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove",
    "dez", "onze", "doze", "treze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove",
]
_TENS = [
    "", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa",
]
_HUNDREDS = [
    "", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos",
    "seiscentos", "setecentos", "oitocentos", "novecentos",
]
_MONTHS = {
    1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril", 5: "maio", 6: "junho",
    7: "julho", 8: "agosto", 9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
}


def _int_to_ptbr(n: int) -> str:
    if n == 0:
        return "zero"
    if n == 100:
        return "cem"
    if n < 20:
        return _UNITS[n]
    if n < 100:
        ten, unit = divmod(n, 10)
        return _TENS[ten] if unit == 0 else f"{_TENS[ten]} e {_UNITS[unit]}"
    if n < 1000:
        hundred, rem = divmod(n, 100)
        return _HUNDREDS[hundred] if rem == 0 else f"{_HUNDREDS[hundred]} e {_int_to_ptbr(rem)}"
    if n < 1_000_000:
        thousands, rem = divmod(n, 1000)
        prefix = "mil" if thousands == 1 else f"{_int_to_ptbr(thousands)} mil"
        if rem == 0:
            return prefix
        connector = " e " if rem < 100 or rem % 100 == 0 else " "
        return f"{prefix}{connector}{_int_to_ptbr(rem)}"
    return str(n)


def _replace_currency(match: re.Match) -> str:
    raw = match.group(1).replace(".", "")
    if "," in raw:
        reais_s, centavos_s = raw.split(",", 1)
        centavos = int(centavos_s.ljust(2, "0")[:2])
    else:
        reais_s, centavos = raw, 0
    reais = int(reais_s)

    parts = []
    if reais > 0:
        label = "real" if reais == 1 else "reais"
        parts.append(f"{_int_to_ptbr(reais)} {label}")
    if centavos > 0:
        c_label = "centavo" if centavos == 1 else "centavos"
        parts.append(f"{_int_to_ptbr(centavos)} {c_label}")
    return " e ".join(parts) if parts else "zero reais"


def _replace_time(match: re.Match) -> str:
    hour = int(match.group(1))
    minute = int(match.group(2)) if match.group(2) else 0

    if hour == 0:
        hour_word, period = "meia-noite", ""
    elif hour == 12:
        hour_word, period = "meio-dia", ""
    elif 1 <= hour < 12:
        hour_word = "uma" if hour == 1 else ("duas" if hour == 2 else _int_to_ptbr(hour))
        period = "da manhã"
    else:
        h12 = hour - 12
        hour_word = "uma" if h12 == 1 else ("duas" if h12 == 2 else _int_to_ptbr(h12))
        period = "da tarde" if hour < 18 else "da noite"

    if minute == 0:
        return f"{hour_word} {period}".strip()
    if minute == 30:
        return f"{hour_word} e meia {period}".strip()
    return f"{hour_word} e {_int_to_ptbr(minute)} {period}".strip()


def _replace_date(match: re.Match) -> str:
    day = int(match.group(1))
    month = int(match.group(2))
    month_name = _MONTHS.get(month)
    if not month_name:
        return match.group(0)
    day_word = "primeiro" if day == 1 else _int_to_ptbr(day)
    return f"dia {day_word} de {month_name}"


def _replace_percentage(match: re.Match) -> str:
    raw = match.group(1).replace(",", ".")
    val = float(raw)
    if val.is_integer():
        return f"{_int_to_ptbr(int(val))} por cento"
    whole, dec = raw.split(".", 1)
    return f"{_int_to_ptbr(int(whole))} vírgula {_int_to_ptbr(int(dec))} por cento"


def normalize_for_ptbr_speech(text: str) -> str:
    """
    Converts raw written Portuguese into natural spoken pt-BR before TTS synthesis.
    Removes markdown formatting and expands currency, times, dates, percentages, and clinic units.
    """
    # Strip raw URLs & markdown formatting that sound robotic if read aloud in TTS audio
    cleaned = re.sub(r"\s*\(?https?://\S+\)?", "", text)
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"^\s*[-•]\s+", "", cleaned, flags=re.MULTILINE)

    # Currency: R$ 1.650,00 -> mil seiscentos e cinquenta reais
    cleaned = re.sub(r"R\$\s*(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?)", _replace_currency, cleaned)

    # Dates: 15/01 -> dia quinze de janeiro
    cleaned = re.sub(r"\b([0-3]?\d)/([01]?\d)(?:/\d{2,4})?\b", _replace_date, cleaned)

    # Times: 14:30 or 14h30 or 14h -> duas e meia da tarde
    cleaned = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", _replace_time, cleaned)
    cleaned = re.sub(r"\b([01]?\d|2[0-3])h([0-5]\d)?\b", _replace_time, cleaned)

    # Percentages: 8% -> oito por cento
    cleaned = re.sub(r"\b(\d+(?:[.,]\d+)?)\s*%", _replace_percentage, cleaned)

    # Aesthetic clinic abbreviations
    cleaned = re.sub(r"\b1\s*ml\b", "um mililitro", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(\d+)\s*ml\b", lambda m: f"{_int_to_ptbr(int(m.group(1)))} mililitros", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(\d+)\s*min\b", lambda m: f"{_int_to_ptbr(int(m.group(1)))} minutos", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(\d+)x\b", lambda m: f"{_int_to_ptbr(int(m.group(1)))} vezes", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bDra\.\s*", "Doutora ", cleaned)
    cleaned = re.sub(r"\bDr\.\s*", "Doutor ", cleaned)
    cleaned = re.sub(r"\bMPT\b", "M P T", cleaned)

    # Collapse whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
