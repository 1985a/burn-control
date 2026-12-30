"""Qué es cada tipo de disco: su nombre, cuánto cabe y si se puede volver a usar. Solo reglas, sin leer nada."""
from __future__ import annotations

from dataclasses import dataclass

BLOCK = 2048                                  # los discos de datos se dividen en bloques de 2048 bytes
AUDIO_BLOCK = 2352                            # en un CD de música cada bloque lleva más datos…
BLOCKS_PER_SECOND = 75                        # …y 75 bloques son un segundo de sonido
CD, DVD, BD = "cd", "dvd", "bd"


@dataclass(frozen=True)
class Kind:
    """Un tipo de disco. `blocks` es su capacidad normal, por si la grabadora no la dice."""

    name: str
    family: str
    writable: bool = False
    rewritable: bool = False
    blocks: int = 0


# Los nombres de la izquierda son los que usa UDisks2, el servicio de Linux que vigila las unidades.
KINDS = {
    "optical_cd": Kind("CD", CD),
    "optical_cd_r": Kind("CD-R", CD, True, blocks=359_849),
    "optical_cd_rw": Kind("CD-RW", CD, True, True, 333_000),
    "optical_dvd": Kind("DVD", DVD),
    "optical_dvd_r": Kind("DVD-R", DVD, True, blocks=2_298_496),
    "optical_dvd_r_dl": Kind("DVD-R DL", DVD, True, blocks=4_171_712),
    "optical_dvd_rw": Kind("DVD-RW", DVD, True, True, 2_297_888),
    "optical_dvd_ram": Kind("DVD-RAM", DVD, True, True, 2_236_704),
    "optical_dvd_plus_r": Kind("DVD+R", DVD, True, blocks=2_295_104),
    "optical_dvd_plus_r_dl": Kind("DVD+R DL", DVD, True, blocks=4_173_824),
    "optical_dvd_plus_rw": Kind("DVD+RW", DVD, True, True, 2_295_104),
    "optical_dvd_plus_rw_dl": Kind("DVD+RW DL", DVD, True, True, 4_173_824),
    "optical_bd": Kind("Blu-ray", BD),
    "optical_bd_r": Kind("BD-R", BD, True, blocks=12_219_392),
    "optical_bd_re": Kind("BD-RE", BD, True, True, 11_826_176),
}
UNKNOWN = Kind("Disco", "")


@dataclass(frozen=True)
class Drive:
    """Una grabadora y el disco que tiene dentro. `media` vacío significa que no hay disco."""

    device: str
    name: str
    firmware: str = ""
    media: str = ""
    blank: bool = False
    label: str = ""
    used: int = 0                             # bytes que ocupa lo que ya hay en el disco
    capacity: int = 0                         # bloques que admite; 0 = la grabadora no lo dijo
    speeds: tuple[tuple[int, str], ...] = ()  # (kB por segundo, texto «8×»)
    audio_tracks: int = 0                     # pistas de música, si es un CD
    path: str = ""                            # dirección de la unidad en UDisks2

    @property
    def kind(self) -> Kind:
        """Ficha del tipo de disco."""
        return KINDS.get(self.media, UNKNOWN)

    @property
    def loaded(self) -> bool:
        """¿Hay un disco dentro?"""
        return bool(self.media)

    @property
    def ready(self) -> bool:
        """¿Se puede grabar en él? Sirve si está vacío o si es regrabable."""
        return self.kind.writable and (self.blank or self.kind.rewritable)

    @property
    def blocks(self) -> int:
        """Bloques que caben: los que dice la grabadora o los normales de ese tipo de disco."""
        return self.capacity or self.kind.blocks

    @property
    def space(self) -> int:
        """Bytes que caben en el disco."""
        return self.blocks * BLOCK


def nominal(drive: Drive) -> str:
    """Tamaño tal como viene en la caja: «25 GB», «4.7 GB», «700 MB»."""
    if drive.kind.family == CD:
        return "700 MB" if drive.blocks > 340_000 else "650 MB"
    sizes = (4.7, 8.5, 25, 50, 100, 128)
    space = drive.space / 1e9
    return f"{min(sizes, key=lambda s: abs(s - space)):g} GB"
