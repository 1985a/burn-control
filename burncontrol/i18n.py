"""Idioma de los textos. El código está en español; `i18n/en.json` guarda la traducción.

`tr("Datos")` devuelve el texto en el idioma elegido. Lo que falte sale en español: nunca rompe nada.
"""
from __future__ import annotations

import json
import locale
import os
from pathlib import Path

SETTINGS = {"auto": "Automático (el del sistema)", "es": "Español", "en": "English"}
_catalog: dict[str, str] = {}


def load_catalog(language: str) -> dict[str, str]:
    """Lee el archivo de traducciones de un idioma."""
    if language == "es":
        return {}
    return json.loads((Path(__file__).parent / "i18n" / f"{language}.json").read_text(encoding="utf-8"))


def resolve(setting: str) -> str:
    """Idioma real: BURN_CONTROL_LANG, luego el ajuste, luego el del sistema (inglés si no es español)."""
    setting = os.environ.get("BURN_CONTROL_LANG", setting)
    if setting in ("es", "en"):
        return setting
    try:
        system = locale.setlocale(locale.LC_MESSAGES, "") or ""
    except locale.Error:
        system = ""
    return "es" if system.lower().startswith("es") else "en"


def setup(setting: str) -> None:
    """Elige el idioma de todo el programa."""
    global _catalog  # noqa: PLW0603 — un solo idioma por proceso
    _catalog = load_catalog(resolve(setting))


def tr(text: str, **values) -> str:
    """Traduce `text` y rellena sus huecos: tr("Sobran {n}", n="4,0 GB")."""
    text = _catalog.get(text, text)
    return text.format(**values) if values else text


def number(value: float, decimals=1) -> str:
    """Un número con la coma o el punto decimal del idioma."""
    return f"{value:.{decimals}f}".replace(".", tr("decimal:,").removeprefix("decimal:"))


def size(amount: float) -> str:
    """Un tamaño en la unidad que mejor se lee. Decimal, como en las cajas de los discos: 1 GB = 1000 MB."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6)):
        if amount >= scale:
            return f"{number(amount / scale)} {unit}"
    return f"{number(amount / 1e3, 0)} kB"


def duration(seconds: float) -> str:
    """Un tiempo aproximado: «2 h 48 min», «5 min» o «menos de 1 min»."""
    minutes = round(seconds / 60)
    if minutes < 1:
        return tr("menos de 1 min")
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def clock(seconds: float) -> str:
    """Duración de una canción: «4:12»."""
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"
