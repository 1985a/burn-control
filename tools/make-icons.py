#!/usr/bin/env python3
"""Genera los iconos simbólicos en data/icons/. Solo rellenos, para que GTK los recoloree.

Ejecutar desde la raíz del proyecto:  python3 tools/make-icons.py
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "icons"


# --- primitivas: cada una devuelve un trozo de «d» para <path> -------------
def n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def rect(x, y, w, h) -> str:
    return f"M{n(x)} {n(y)} H{n(x + w)} V{n(y + h)} H{n(x)} Z "


def rrect(x, y, w, h, r) -> str:
    return (f"M{n(x + r)} {n(y)} H{n(x + w - r)} A{n(r)} {n(r)} 0 0 1 {n(x + w)} {n(y + r)} "
            f"V{n(y + h - r)} A{n(r)} {n(r)} 0 0 1 {n(x + w - r)} {n(y + h)} H{n(x + r)} "
            f"A{n(r)} {n(r)} 0 0 1 {n(x)} {n(y + h - r)} V{n(y + r)} A{n(r)} {n(r)} 0 0 1 {n(x + r)} {n(y)} Z ")


def circle(cx, cy, r) -> str:
    return f"M{n(cx - r)} {n(cy)} a{n(r)} {n(r)} 0 1 0 {n(2 * r)} 0 a{n(r)} {n(r)} 0 1 0 {n(-2 * r)} 0 Z "


def poly(*pts) -> str:
    head, *rest = pts
    return f"M{n(head[0])} {n(head[1])} " + " ".join(f"L{n(x)} {n(y)}" for x, y in rest) + " Z "


def line(pts, w) -> str:
    """Polilínea gruesa como relleno: un cuadrilátero por tramo y un círculo en cada vértice."""
    d, h = "", w / 2
    for (x1, y1), (x2, y2) in itertools.pairwise(pts):
        length = math.hypot(x2 - x1, y2 - y1) or 1
        ox, oy = -(y2 - y1) / length * h, (x2 - x1) / length * h
        d += poly((x1 + ox, y1 + oy), (x2 + ox, y2 + oy), (x2 - ox, y2 - oy), (x1 - ox, y1 - oy))
    for x, y in pts:
        d += circle(x, y, h)
    return d


def arc_band(cx, cy, r_out, r_in, a0, a1) -> str:
    """Banda de anillo entre los ángulos a0 y a1 (grados, 0 = derecha, sentido horario)."""
    def pt(r, a):
        return cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
    large = 1 if (a1 - a0) % 360 > 180 else 0
    (x0, y0), (x1, y1) = pt(r_out, a0), pt(r_out, a1)
    (x2, y2), (x3, y3) = pt(r_in, a1), pt(r_in, a0)
    return (f"M{n(x0)} {n(y0)} A{n(r_out)} {n(r_out)} 0 {large} 1 {n(x1)} {n(y1)} L{n(x2)} {n(y2)} "
            f"A{n(r_in)} {n(r_in)} 0 {large} 0 {n(x3)} {n(y3)} Z ")


def hole(*parts: str) -> tuple[str, str]:
    """Trozo en el que cada figura interior abre un hueco en la exterior."""
    return "".join(parts), "evenodd"


def check(cx=8.0, cy=8.0) -> str:
    pts = ((-3.8, 0.1), (-2.6, -1.1), (-0.9, 0.6), (2.7, -3), (3.9, -1.8), (-0.9, 3))
    return poly(*((cx + x, cy + y) for x, y in pts))


RING = circle(8, 8, 7.2)
DOC = "M4 0.8 H9.6 L13.4 4.6 V13.8 A1.4 1.4 0 0 1 12 15.2 H4 A1.4 1.4 0 0 1 2.6 13.8 V2.2 A1.4 1.4 0 0 1 4 0.8 Z "
CROSS = poly((4.6, 5.8), (5.8, 4.6), (8, 6.8), (10.2, 4.6), (11.4, 5.8), (9.2, 8), (11.4, 10.2), (10.2, 11.4),
             (8, 9.2), (5.8, 11.4), (4.6, 10.2), (6.8, 8))
TRIANGLE = ("M8 1 C8.5 1 8.9 1.25 9.15 1.7 L15.2 12.8 C15.7 13.7 15.05 14.8 14.05 14.8 H1.95 "
            "C0.95 14.8 0.3 13.7 0.8 12.8 L6.85 1.7 C7.1 1.25 7.5 1 8 1 Z ")
FOLDER = ("M2.2 2.4 H6.2 L8 4.4 H13.8 A1.4 1.4 0 0 1 15.2 5.8 V12.2 A1.4 1.4 0 0 1 13.8 13.6 H2.2 "
          "A1.4 1.4 0 0 1 0.8 12.2 V3.8 A1.4 1.4 0 0 1 2.2 2.4 Z ")

# Cada icono es una lista de trozos: «d» suelto, o hole(...) si lleva huecos.
ICONS = {
    # secciones
    "data": [FOLDER],
    "music": [line([(6, 12.4), (6, 3.2), (13.6, 1.8), (13.6, 11)], 1.6) + circle(4.2, 12.6, 2.4) + circle(11.8, 11.2, 2.4)],
    "iso": [hole(DOC, circle(8, 9.4, 3.4)), hole(circle(8, 9.4, 2.4), circle(8, 9.4, 0.9))],
    "copy": [hole(circle(6.6, 8, 5.8), circle(6.6, 8, 1.7)), arc_band(9.4, 8, 5.8, 4.3, -75, 75)],
    "erase": [hole(poly((8.8, 1.4), (14.6, 7.2), (8.2, 13.6), (4.6, 13.6), (1.4, 10.4), (1.4, 8.8)),
                   poly((6, 6.4), (9.6, 10), (7.5, 12), (5.3, 12), (3.2, 9.7), (3.2, 9.2))), rrect(8.4, 13.2, 6.6, 1.5, 0.7)],
    "tool": [hole(rrect(0.8, 1.6, 14.4, 10, 1.6), rrect(2.5, 3.3, 11, 6.6, 0.4)), rrect(4.6, 13, 6.8, 1.6, 0.8)],
    # archivos y acciones
    "file": [hole(DOC, rrect(4.8, 7, 6.4, 1.4, 0.7), rrect(4.8, 10.2, 6.4, 1.4, 0.7))],
    "plus": [line([(8, 2.6), (8, 13.4)], 1.8) + line([(2.6, 8), (13.4, 8)], 1.8)],
    "close": [line([(3.6, 3.6), (12.4, 12.4)], 1.7) + line([(12.4, 3.6), (3.6, 12.4)], 1.7)],
    "up": [line([(3, 10.4), (8, 5.4), (13, 10.4)], 1.8)],
    "down": [line([(3, 5.6), (8, 10.6), (13, 5.6)], 1.8)],
    "eject": [poly((8, 2), (14, 9.4), (2, 9.4)), rrect(2, 11.6, 12, 2, 0.8)],
    "refresh": [arc_band(8, 8, 6.5, 4.8, 20, 300) + poly((10.2, 0.6), (14, 3.6), (9.6, 5.8))],
    "menu": ["".join(rrect(1.6, y, 12.8, 1.7, 0.85) for y in (2.8, 7.15, 11.5))],
    "globe": [hole(RING, circle(8, 8, 5.8)), rect(1.6, 7.3, 12.8, 1.4),
              hole("M8 1 C11.6 4.6 11.6 11.4 8 15 C4.4 11.4 4.4 4.6 8 1 Z ",
                   "M8 3.2 C10 6 10 10 8 12.8 C6 10 6 6 8 3.2 Z ")],
    # estado
    "ok": [hole(RING, check())],
    "warn": [hole(TRIANGLE, "M7.1 5 H8.9 L8.6 10 H7.4 Z ", circle(8, 12.2, 1.05))],
    "fail": [hole(RING, CROSS)],
    "wait": [hole(RING, circle(8, 8, 5.7))],
    "now": [hole(RING, circle(8, 8, 5.7)), circle(8, 8, 3)],
}


def svg(parts: list[str | tuple[str, str]]) -> str:
    body = ""
    for part in parts:
        d, rule = (part, "") if isinstance(part, str) else part
        body += f'<path fill="#2e3436"{f' fill-rule="{rule}"' if rule else ""} d="{d.strip()}"/>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">{body}</svg>\n'


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, parts in ICONS.items():
        (OUT / f"burnc-{name}-symbolic.svg").write_text(svg(parts))
    print(f"{len(ICONS)} iconos en {OUT}")


if __name__ == "__main__":
    main()
