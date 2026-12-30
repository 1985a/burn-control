"""Impide que el equipo se suspenda o se apague mientras se graba."""
from __future__ import annotations

import os

from gi.repository import Gio, GLib


class Awake:
    """Se usa con `with`: al salir, el equipo vuelve a poder suspenderse. Si no hay systemd, no hace nada."""

    def __init__(self, reason: str):
        self.reason, self.fd = reason, -1

    def __enter__(self) -> Awake:
        """Pide al sistema que no se suspenda."""
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            _, files = bus.call_with_unix_fd_list_sync(
                "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "Inhibit",
                GLib.Variant("(ssss)", ("sleep:shutdown:idle", "Burn Control", self.reason, "block")),
                GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, 5000, None, None)
            self.fd = files.get(0) if files else -1
        except GLib.Error:
            self.fd = -1
        return self

    @property
    def active(self) -> bool:
        """¿Está el equipo obligado a seguir despierto?"""
        return self.fd >= 0

    def __exit__(self, *_) -> None:
        """Deja que vuelva a suspenderse."""
        if self.active:
            os.close(self.fd)                 # cerrar el archivo es la forma de soltar el bloqueo
            self.fd = -1
