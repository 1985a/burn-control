"""Lo que hace falta para que el programa funcione. Se revisa en cada arranque.

Además de mirar si los programas están, hace una grabación diminuta sobre un archivo: si una actualización del sistema
cambia una herramienta y deja de funcionar, se sabe antes de gastar un disco.
"""
from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .discs import Drive
from .engine import ENVIRONMENT, BurnError, DataJob
from .i18n import tr
from .project import measure, pieces

BURN, MUSIC, IMAGES, ACCESS = "burn", "music", "images", "access"


@dataclass(frozen=True)
class Need:
    """Un requisito. `area` es la parte del programa que no funciona si falta."""

    title: str
    detail: str
    area: str
    ok: bool
    package: str = ""                         # paquete de Arch que lo arregla
    fix: str = ""                             # qué hacer cuando no es un paquete


# programas, paquete de Arch, para qué sirve, parte que no funciona sin ellos
PROGRAMS = ((("cdrskin",), "libburn", "Grabar CD, DVD y Blu-ray", BURN),
            (("mkisofs",), "cdrtools", "Preparar los archivos y crear imágenes", BURN),
            (("ffmpeg", "ffprobe"), "ffmpeg", "Convertir música", MUSIC),
            (("cdrdao",), "cdrdao", "Copiar CD de música y grabar imágenes CUE", IMAGES))


def check_programs() -> list[Need]:
    """¿Están instalados los programas de apoyo?"""
    return [Need(title, package, area, all(shutil.which(n) for n in names), package)
            for names, package, title, area in PROGRAMS]


def self_test(work_folder: Path) -> Need:
    """Graba un disco simulado de principio a fin, con las mismas órdenes que uno real, y lo comprueba."""
    title = "Prueba de grabación simulada"
    try:
        work_folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="prueba-", dir=work_folder) as folder:
            sample, disc = Path(folder) / "prueba.txt", Path(folder) / "disco.img"
            sample.write_bytes(b"Burn Control\n" * 5000)
            disc.touch()
            drive = Drive(f"stdio:{disc}", "simulada", media="optical_dvd_plus_r", blank=True)
            DataJob(drive, Path(folder), pieces([measure(str(sample))]), "PRUEBA").run()
    except (BurnError, OSError) as e:
        detail = getattr(e, "detail", "") or str(e)
        return Need(title, detail, BURN, False,
                    fix=tr("Una herramienta de grabación no responde como debe; puede ser por una actualización. "
                           "No gastes discos hasta que se arregle."))
    return Need(title, "mkisofs, cdrskin", BURN, True)


def check_access(drives: list[Drive], service_error: str) -> list[Need]:
    """¿Responde el servicio que vigila las unidades y se puede usar la grabadora?"""
    needs = [Need("Detectar la grabadora", service_error or "udisks2", ACCESS, not service_error, "udisks2")]
    if service_error:
        return needs
    if not drives:
        return [*needs, Need("Grabadora conectada", tr("No se ve ninguna"), ACCESS, False,
                             fix=tr("Conecta una grabadora. Mientras tanto puedes crear imágenes ISO."))]
    names = ", ".join(d.name for d in drives)
    needs.append(Need("Grabadora conectada", names, ACCESS, True))
    blocked = [d.device for d in drives if not os.access(d.device, os.R_OK | os.W_OK)]
    needs.append(Need("Permiso para usar la grabadora", ", ".join(blocked or [d.device for d in drives]), ACCESS,
                      not blocked, fix=tr("Ejecuta «{command}», cierra la sesión y vuelve a entrar.",
                                          command=f"sudo usermod -aG optical {getpass.getuser()}")))
    return needs


def check_all(drives: list[Drive], service_error: str, work_folder: Path) -> list[Need]:
    """Todos los requisitos. La prueba simulada solo se hace si están sus programas."""
    needs = check_programs()
    if all(n.ok for n in needs if n.area == BURN):
        needs.append(self_test(work_folder))
    return needs + check_access(drives, service_error)


def packages(needs: list[Need]) -> list[str]:
    """Paquetes que faltan."""
    return sorted({n.package for n in needs if not n.ok and n.package})


def can_install() -> bool:
    """¿Se puede instalar desde la propia ventana? Solo en Arch y derivadas, y con polkit para pedir la contraseña."""
    return bool(shutil.which("pacman") and shutil.which("pkexec"))


def install(names: list[str], run: Callable = subprocess.run) -> None:
    """Instala paquetes con pacman; polkit pide la contraseña."""
    result = run(["pkexec", "pacman", "-S", "--needed", "--noconfirm", *names], capture_output=True, text=True,
                 env=ENVIRONMENT, check=False)
    if result.returncode in (126, 127):       # códigos de pkexec: cancelado o sin agente que pida la contraseña
        raise BurnError(tr("No se autorizó la instalación."), result.stderr)
    if result.returncode:
        raise BurnError(tr("No se pudo instalar. Prueba en un terminal: {command}",
                           command="sudo pacman -Syu " + " ".join(names)), result.stderr)
