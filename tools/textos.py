#!/usr/bin/env python3
"""Lista los textos en español que aún no tienen traducción en i18n/en.json (y los que sobran)."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "burncontrol"
sys.path.insert(0, str(ROOT.parent))


def used() -> set[str]:
    """Todo lo que pasa por tr(), más los textos guardados en tablas que se traducen al mostrarlos."""
    found = set()
    for path in ROOT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                found |= {c.value for c in ast.walk(node.args[0]) if isinstance(c, ast.Constant)
                          and isinstance(c.value, str)}
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Need" and node.args \
                    and isinstance(node.args[0], ast.Constant):
                found.add(node.args[0].value)
    from burncontrol import app, engine, i18n, page_data, requirements
    found |= {title for _, title, _ in app.SECTIONS} | set(engine.STEP_NAMES.values()) | set(i18n.SETTINGS.values())
    found |= {name for _, name in page_data.STYLES} | {p[2] for p in requirements.PROGRAMS}
    found.add("Prueba de grabación simulada")
    return found


def catalog() -> set[str]:
    path = ROOT / "i18n" / "en.json"
    return set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()


if __name__ == "__main__":
    missing, extra = used() - catalog(), catalog() - used()
    print(*sorted(missing), sep="\n")
    print("sobran:", sorted(extra))
    sys.exit(bool(missing or extra))
