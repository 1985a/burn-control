"""Lo que se recuerda entre una sesión y otra: ajustes, lista de archivos sin grabar e informes."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .i18n import SETTINGS


def _folder(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / default) / "burn-control"


# Todo vive en la carpeta personal: una actualización del sistema no lo toca.
CONFIG = _folder("XDG_CONFIG_HOME", ".config") / "config.json"
PROJECT = _folder("XDG_DATA_HOME", ".local/share") / "proyecto.json"
REPORTS = _folder("XDG_STATE_HOME", ".local/state") / "informes"
WORK = _folder("XDG_CACHE_HOME", ".cache")   # archivos temporales grandes; /tmp suele ser memoria RAM
KEEP_REPORTS = 30
SWITCHES = {"verify": True, "eject": True, "cdtext": True}


def read_json(path: Path) -> dict:
    """Lee un archivo; si no existe o está dañado devuelve un diccionario vacío y el programa arranca igual."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict) -> None:
    """Guarda un archivo de una vez: nunca queda a medias aunque se vaya la luz."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def load() -> dict:
    """Ajustes guardados sobre los de fábrica. Lo que no se entienda se ignora."""
    saved = read_json(CONFIG)
    language = saved.get("language")
    switches = {k: saved[k] if isinstance(saved.get(k), bool) else default for k, default in SWITCHES.items()}
    return {"language": language if isinstance(language, str) and language in SETTINGS else "auto", **switches}


def save(cfg: dict) -> None:
    """Guarda los ajustes."""
    write_json(CONFIG, cfg)


def save_report(text: str) -> Path:
    """Guarda el informe de una grabación y borra los más antiguos."""
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / time.strftime("%Y-%m-%d_%H-%M-%S.txt")
    path.write_text(text, encoding="utf-8")
    for old in sorted(REPORTS.glob("*.txt"))[:-KEEP_REPORTS]:
        old.unlink(missing_ok=True)
    return path
