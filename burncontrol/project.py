"""La lista de lo que se va a grabar: medirla, guardarla, repartirla en discos y escribirla para mkisofs."""
from __future__ import annotations

import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .discs import BLOCK

# Lo que ocupa el índice del disco, además de los propios archivos (medido con mkisofs, redondeado hacia arriba).
FIXED_BLOCKS, FILE_BLOCKS, FOLDER_BLOCKS = 700, 1.25, 5


class CancelledError(Exception):
    """El usuario pidió parar."""


@dataclass(frozen=True)
class Entry:
    """Un archivo o carpeta de la lista, ya medido. `name` es el nombre que tendrá en el disco."""

    source: str
    name: str
    is_dir: bool = False
    files: int = 0
    folders: int = 0
    size: int = 0                             # bytes de los archivos
    blocks: float = 0                         # bloques que ocupará en el disco, con su parte del índice
    unreadable: tuple[str, ...] = ()
    links: int = 0                            # accesos directos (enlaces simbólicos)
    missing: bool = False


@dataclass(frozen=True)
class Piece:
    """Una ruta del equipo y el lugar que ocupará en el disco."""

    target: str
    source: str
    blocks: float


@dataclass
class DiscPlan:
    """Lo que irá en un disco cuando hay que repartir en varios."""

    pieces: list[Piece] = field(default_factory=list)
    blocks: float = 0

    def add(self, piece: Piece) -> None:
        """Añade algo a este disco."""
        self.pieces.append(piece)
        self.blocks += piece.blocks


def file_blocks(size: int) -> float:
    """Bloques que ocupa un archivo: los de su contenido, enteros, y los de su ficha en el índice."""
    return -(-size // BLOCK) + FILE_BLOCKS


def measure(source: str, name: str = "",  # noqa: C901 — un solo recorrido, que se lee de arriba abajo
            cancelled: Callable[[], bool] = lambda: False) -> Entry:
    """Recorre un archivo o carpeta y anota cuánto ocupa y qué no se puede leer. No sigue enlaces."""
    source = os.path.abspath(source)          # noqa: PTH100 — resolve() seguiría los enlaces
    name = name or Path(source).name or "disco"
    entry = Entry(source, name)
    try:
        info = Path(source).stat()            # lo que el usuario elige a mano sí se sigue, aunque sea un enlace
    except OSError:
        return replace(entry, missing=True)
    if not stat.S_ISDIR(info.st_mode):
        blocked = () if os.access(source, os.R_OK) and stat.S_ISREG(info.st_mode) else (source,)
        return replace(entry, files=1, size=info.st_size, blocks=file_blocks(info.st_size), unreadable=blocked)
    files, folders, size, blocks, links = 0, 1, 0, float(FOLDER_BLOCKS), 0
    unreadable: list[str] = []
    pending = [source]
    while pending:
        if cancelled():
            raise CancelledError
        folder = pending.pop()
        try:
            with os.scandir(folder) as found:
                items = list(found)
        except OSError:
            unreadable.append(folder)
            continue
        for item in items:
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                unreadable.append(item.path)
                continue
            if stat.S_ISDIR(info.st_mode):
                folders, blocks = folders + 1, blocks + FOLDER_BLOCKS
                pending.append(item.path)
            elif stat.S_ISLNK(info.st_mode):
                links, blocks = links + 1, blocks + FILE_BLOCKS
            elif stat.S_ISREG(info.st_mode) and os.access(item.path, os.R_OK):
                files, size, blocks = files + 1, size + info.st_size, blocks + file_blocks(info.st_size)
            else:
                unreadable.append(item.path)
    return replace(entry, is_dir=True, files=files, folders=folders, size=size, blocks=blocks,
                   unreadable=tuple(unreadable), links=links)


def unique_name(name: str, taken: set[str]) -> str:
    """Evita dos cosas con el mismo nombre en el disco: «Fotos», «Fotos (2)»… Windows no distingue mayúsculas."""
    used = {t.casefold() for t in taken}
    if name.casefold() not in used:
        return name
    stem, dot, extension = name.rpartition(".")
    if not stem:
        stem, dot, extension = name, "", ""
    number = 2
    while (candidate := f"{stem} ({number}){dot}{extension}").casefold() in used:
        number += 1
    return candidate


def total_blocks(entries: list[Entry]) -> float:
    """Bloques que ocupará el disco entero, con su índice."""
    return FIXED_BLOCKS + sum(e.blocks for e in entries) if entries else 0


def pieces(entries: list[Entry]) -> list[Piece]:
    """Las entradas de la lista, colocadas en la raíz del disco."""
    return [Piece("/" + e.name, e.source, e.blocks) for e in entries]


def escape(path: str) -> str:
    """Escribe una ruta como la entiende mkisofs, donde «=» y «\\» tienen un significado especial."""
    return path.replace("\\", "\\\\").replace("=", "\\=")


def path_list(items: list[Piece]) -> str:
    """El texto con todas las rutas que lee mkisofs, una por línea."""
    lines = []
    for item in items:
        if "\n" in item.target + item.source:
            raise ValueError(item.source)     # rompería la lista: se rechaza antes de empezar
        lines.append(f"{escape(item.target)}={escape(item.source)}\n")
    return "".join(lines)


def split(entries: list[Entry], capacity: int) -> list[DiscPlan]:
    """Reparte la lista en los discos que hagan falta, sin separar una carpeta si cabe entera.

    Lanza ValueError con la ruta si un solo archivo es mayor que el disco.
    """
    room = capacity - FIXED_BLOCKS
    plans = [DiscPlan()]

    def place(piece: Piece) -> None:
        plan = next((p for p in plans if p.blocks + piece.blocks <= room), None)
        if plan is None:
            plan = DiscPlan()
            plans.append(plan)
        plan.add(piece)

    def add(piece: Piece, is_dir: bool) -> None:
        if piece.blocks <= room:
            place(piece)
            return
        if not is_dir:
            raise ValueError(piece.source)
        with os.scandir(piece.source) as found:
            children = sorted(found, key=lambda c: c.name)
        for child in children:                # la carpeta no cabe: se reparte lo que hay dentro
            folder = child.is_dir(follow_symlinks=False)
            size = FILE_BLOCKS if child.is_symlink() else measure(child.path).blocks
            add(Piece(f"{piece.target}/{child.name}", child.path, size + FOLDER_BLOCKS), folder)

    for entry in sorted(entries, key=lambda e: -e.blocks):   # primero lo grande: se aprovecha mejor el espacio
        add(Piece("/" + entry.name, entry.source, entry.blocks), entry.is_dir)
    return [p for p in plans if p.pieces]


def to_json(entries: list[Entry], label: str) -> dict:
    """La lista tal como se guarda para la próxima vez."""
    return {"version": 1, "label": label, "items": [{"source": e.source, "name": e.name} for e in entries]}


def from_json(data: dict) -> tuple[list[tuple[str, str]], str]:
    """Recupera la lista guardada; lo que no se entienda se ignora."""
    items, label = data.get("items"), data.get("label")
    good = [(i["source"], Path(i["name"]).name) for i in (items if isinstance(items, list) else [])
            if isinstance(i, dict) and isinstance(i.get("source"), str) and isinstance(i.get("name"), str)
            and i["name"]]
    return good, label if isinstance(label, str) else ""
