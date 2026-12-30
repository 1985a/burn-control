"""Base común de las secciones de la ventana."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk

from . import discs
from .discs import Drive
from .i18n import duration, tr
from .widgets import ask, button, clear, column, label, option


class Page(Gtk.ScrolledWindow):
    """Sección desplazable; `body` es su columna de contenido."""

    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.win = win
        self.body = column(spacing=14, margin_bottom=18, margin_start=22, margin_end=22)
        self.set_child(self.body)

    @property
    def drive(self) -> Drive | None:
        """La grabadora elegida."""
        return self.win.drive

    def refresh(self) -> None:
        """Pone al día la sección cuando cambia el disco, los ajustes o los requisitos."""

    def set_layout(self, narrow: bool, low: bool) -> None:
        """Se adapta a ventanas estrechas (`narrow`) o bajas (`low`)."""

    def blank_reason(self, *families: str) -> str:
        """Por qué no se puede grabar ahora con el disco que hay; vacío si se puede."""
        drive, wanted = self.drive, " / ".join({discs.CD: "CD-R", discs.DVD: "DVD", discs.BD: "Blu-ray"}[f]
                                               for f in families)
        if not self.win.works("burn"):
            return tr("Falta un programa para grabar. Mira en Requisitos.")
        if not drive:
            return tr("Conecta una grabadora.")
        if not drive.loaded:
            return tr("Mete un disco vacío.")
        if self.win.inspecting:
            return tr("Leyendo el disco…")
        if not drive.ready:
            return tr("Este disco ya está grabado y no se puede reutilizar.")
        if families and drive.kind.family not in families:
            return tr("Hace falta un {wanted}; ahora hay un {name}.", wanted=wanted, name=drive.kind.name)
        return ""

    def confirm_erase(self, on_accept) -> None:
        """Si el disco es regrabable y tiene algo, avisa de que se borrará."""
        drive = self.drive
        if drive and drive.kind.rewritable and not drive.blank:
            name = f"«{drive.label}»" if drive.label else drive.kind.name
            ask(self.win, tr("Se borrará el disco"),
                tr("{name} ya tiene datos. Al grabar se pierde todo lo que contiene.", name=name),
                tr("Borrar y grabar"), on_accept, danger=True)
        else:
            on_accept()


class SpeedChoice(Gtk.DropDown):
    """Lista de velocidades del disco puesto. «Automática» usa la máxima que ofrece la grabadora."""

    def __init__(self):
        super().__init__(model=Gtk.StringList.new([tr("Automática")]))
        self.shown: tuple | None = None

    def fill(self, drive: Drive | None) -> None:
        """Cambia las velocidades si cambió el disco."""
        speeds = drive.speeds if drive else ()
        if speeds != self.shown:
            self.shown = speeds
            self.set_model(Gtk.StringList.new([tr("Automática"), *(f"{x}×" for _, x in speeds)]))

    @property
    def value(self) -> str:
        """Velocidad elegida para la grabadora; vacío si es automática."""
        chosen = self.get_selected()
        return self.shown[chosen - 1][1] if self.shown and 0 < chosen <= len(self.shown) else ""

    def seconds(self, amount: int) -> float | None:
        """Cuánto tardaría en grabar `amount` bytes."""
        if not self.shown:
            return None
        chosen = self.get_selected()
        rate = self.shown[max(0, chosen - 1)][0] if chosen <= len(self.shown) else self.shown[0][0]
        return amount / (rate * 1000)


class BurnPanel(Gtk.Box):
    """Botón de grabar con sus opciones y, si no se puede, el motivo."""

    def __init__(self, win, text: str, on_burn, *, verify=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.win, self.verify = win, verify
        self.switches = {}
        names = {"verify": tr("Comprobar al terminar"), "eject": tr("Expulsar al terminar")}
        for key, name in names.items():
            if key == "verify" and not verify:
                continue
            switch = Gtk.Switch(active=win.cfg[key])
            switch.connect("notify::active", lambda s, _p, key=key: win.set_option(key, s.get_active()))
            self.switches[key] = switch
            self.append(option(name, switch))
        self.speed = SpeedChoice()
        self.speed.connect("notify::selected", lambda *_: self.set_state(*self.state))
        self.append(option(tr("Velocidad"), self.speed))
        self.note = label("", "small dim", wrap=True, xalign=0.5, justify=Gtk.Justification.CENTER,
                          max_width_chars=34)
        self.go = button(text, css="suggested-action go", on_click=on_burn)
        self.state: tuple[int, str] = (0, "")
        self.append(self.note)
        self.append(self.go)

    def set_state(self, amount: int, reason: str) -> None:
        """`amount`: bytes que se grabarán. `reason`: por qué no se puede, o vacío."""
        self.state = (amount, reason)
        for key, switch in self.switches.items():
            switch.set_active(self.win.cfg[key])
        self.speed.fill(self.win.drive)
        self.go.set_sensitive(not reason)
        seconds = None if reason else self.speed.seconds(amount)
        if reason:
            text = reason
        elif seconds is None:
            text = ""
        elif self.verify and self.win.cfg["verify"]:
            text = tr("Tardará unos {time}, más la comprobación", time=duration(seconds))
        else:
            text = tr("Tardará unos {time}", time=duration(seconds))
        self.note.set_label(text)
        self.note.set_visible(bool(text))


def refill(box: Gtk.Box, children) -> None:
    """Cambia el contenido de una caja."""
    clear(box)
    for child in children:
        box.append(child)
