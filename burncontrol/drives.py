"""Qué grabadoras hay y qué disco tienen dentro. Lo cuenta UDisks2, que además avisa cuando algo cambia."""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import replace

from gi.repository import Gio, GLib

from .discs import Drive
from .engine import ENVIRONMENT, burner
from .i18n import tr

BUS, ROOT = "org.freedesktop.UDisks2", "/org/freedesktop/UDisks2"
TIMEOUT = 60_000                              # expulsar un disco puede tardar
SPEED = re.compile(r"Write speed\s*\w?\s*:\s*(\d+)k\s*,\s*([\d.]+)x")


class DriveError(Exception):
    """Mensaje ya listo para enseñar al usuario."""


def _call(path: str, interface: str, method: str, args: GLib.Variant | None = None):
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        return bus.call_sync(BUS, path, interface, method, args, None,
                             Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, TIMEOUT, None).unpack()
    except GLib.Error as e:
        name = Gio.DBusError.get_remote_error(e) or ""
        Gio.DBusError.strip_remote_error(e)
        if "ServiceUnknown" in name:
            raise DriveError(tr("El servicio UDisks2 no está instalado o no arranca.")) from e
        if name.endswith("DeviceBusy"):
            raise DriveError(tr("Otro programa está usando el disco. Ciérralo e inténtalo de nuevo.")) from e
        raise DriveError(e.message) from e


def _objects() -> dict:
    return _call(ROOT, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")[0]


def _path(raw: list[int]) -> str:
    return bytes(raw).rstrip(b"\0").decode(errors="replace")


def parse(objects: dict) -> list[Drive]:
    """Saca las grabadoras de la respuesta de UDisks2."""
    devices: dict[str, dict] = {}
    for interfaces in objects.values():
        block = interfaces.get(f"{BUS}.Block")
        if block and f"{BUS}.Partition" not in interfaces:
            devices.setdefault(block.get("Drive", "/"), block)
    found = []
    for path, interfaces in objects.items():
        drive = interfaces.get(f"{BUS}.Drive")
        if not drive or path not in devices:
            continue
        if not any(m.startswith("optical") for m in drive.get("MediaCompatibility", [])):
            continue
        block, blank = devices[path], bool(drive.get("OpticalBlank"))
        media = drive.get("Media", "") if drive.get("MediaAvailable") else ""
        name = " ".join(f"{drive.get('Vendor', '').title()} {drive.get('Model', '')}".split())
        found.append(Drive(device=_path(block["Device"]), name=name.replace("BD-RW ", "").replace("DVDRAM ", ""),
                           firmware=drive.get("Revision", ""), media=media, blank=blank,
                           label="" if blank else block.get("IdLabel", ""),
                           used=0 if blank or not media else drive.get("Size", 0),
                           audio_tracks=0 if blank else drive.get("OpticalNumAudioTracks", 0), path=path))
    return sorted(found, key=lambda d: d.device)


def list_drives() -> list[Drive]:
    """Las grabadoras conectadas."""
    return parse(_objects())


def parse_speeds(text: str) -> tuple[tuple[int, str], ...]:
    """Velocidades que ofrece la grabadora para el disco puesto, de más a menos."""
    speeds = {int(kb): f"{float(x):g}" for kb, x in SPEED.findall(text) if int(kb)}
    return tuple(sorted(speeds.items(), reverse=True))


def inspect(drive: Drive) -> Drive:
    """Pregunta a la grabadora cuánto cabe y a qué velocidades. No llamar mientras graba."""
    if not drive.ready:
        return drive

    def ask(option: str) -> str:
        answer = subprocess.run(burner(drive, option), capture_output=True, text=True, errors="replace", timeout=60,
                                env=ENVIRONMENT, check=False)
        return answer.stdout + "\n" + answer.stderr
    try:                                      # cada opción anula a la otra: hay que preguntar dos veces
        sizes = re.findall(r"^\s*(\d+)\s*$", ask("--tell_media_space"), re.MULTILINE)
        return replace(drive, capacity=int(sizes[-1]) if sizes else 0, speeds=parse_speeds(ask("--list_speeds")))
    except (OSError, subprocess.TimeoutExpired):
        return drive                          # se usarán los valores normales de ese tipo de disco


def release(drive: Drive) -> None:
    """Desmonta el disco si el escritorio lo abrió solo; si no, la grabadora estaría ocupada."""
    for path, interfaces in _objects().items():
        if interfaces.get(f"{BUS}.Block", {}).get("Drive") == drive.path and \
                interfaces.get(f"{BUS}.Filesystem", {}).get("MountPoints"):
            _call(path, f"{BUS}.Filesystem", "Unmount", GLib.Variant("(a{sv})", ({},)))


def eject(drive: Drive) -> None:
    """Expulsa el disco."""
    release(drive)
    _call(drive.path, f"{BUS}.Drive", "Eject", GLib.Variant("(a{sv})", ({},)))


class Watcher:
    """Avisa cuando se mete o saca un disco o una grabadora. No consulta nada: espera el aviso de UDisks2."""

    DELAY_MS = 600                            # UDisks2 manda varios avisos seguidos: se atienden juntos

    def __init__(self, on_change: Callable[[], None]):
        self.on_change, self.pending, self.bus, self.ids = on_change, 0, None, list[int]()
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        except GLib.Error:
            return                            # sin D-Bus no hay avisos; los requisitos ya lo explican
        for interface, signal, argument in (("org.freedesktop.DBus.Properties", "PropertiesChanged", f"{BUS}.Drive"),
                                            ("org.freedesktop.DBus.ObjectManager", None, None)):
            self.ids.append(self.bus.signal_subscribe(BUS, interface, signal, None, argument,
                                                      Gio.DBusSignalFlags.NONE, self._signal))

    def _signal(self, *_) -> None:
        if not self.pending:
            self.pending = GLib.timeout_add(self.DELAY_MS, self._notify)

    def _notify(self) -> bool:
        self.pending = 0
        self.on_change()
        return False

    def stop(self) -> None:
        """Deja de escuchar."""
        if self.bus:
            for number in self.ids:
                self.bus.signal_unsubscribe(number)
        self.ids.clear()
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
