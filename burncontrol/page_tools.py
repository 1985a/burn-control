"""Secciones «Imagen», «Copiar disco», «Borrar disco» y «Requisitos»."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from gi.repository import Gtk

from . import config, requirements
from .discs import BLOCK, CD
from .engine import CueJob, EraseJob, ImageJob, ReadDiscJob
from .i18n import size, tr
from .page import BurnPanel, Page, refill
from .runner import Stage
from .widgets import (
    ask,
    button,
    choose_files,
    choose_target,
    column,
    drop_area,
    icon,
    in_thread,
    label,
    option,
    row,
    short,
)

PLAIN, SHEETS = ("iso", "img"), ("cue", "toc")


class ImagePage(Page):
    """Graba una imagen ya hecha."""

    def __init__(self, win):
        super().__init__(win)
        self.path, self.size = "", 0
        self.name, self.detail = short("", "strong"), short("", "small dim")
        self.chosen = row(icon("iso", 20, "accent"), column(self.name, self.detail, hexpand=True), spacing=12)
        self.panel = BurnPanel(win, tr("Grabar imagen"), self.burn)
        zone = column(label(tr("Arrastra aquí una imagen o elígela"), xalign=0.5, wrap=True),
                      button(tr("Elegir imagen"), "plus", halign=Gtk.Align.CENTER, on_click=lambda: choose_files(
                          self.win, tr("Elegir imagen"), self.choose, PLAIN + SHEETS)), spacing=10, css="drop")
        card = column(label(tr("Imagen de disco"), "h1"),
                      label(tr("Graba una imagen .iso o .img, por ejemplo la de un sistema operativo, o la de un CD "
                               "con su hoja .cue o .toc. Para crear una imagen con tus archivos, usa Datos."), "dim",
                            wrap=True), zone, self.chosen, self.panel, spacing=14, css="panel")
        drop_area(card, self.choose)
        self.body.append(card)
        self.refresh()

    def choose(self, paths: list[str]) -> None:
        """Elige la imagen."""
        path = Path(paths[0])
        if path.suffix.lower().lstrip(".") not in PLAIN + SHEETS:
            hint = tr("Elige la hoja .cue o .toc, no el archivo .bin.") if path.suffix.lower() == ".bin" else \
                tr("Este tipo de archivo no es una imagen que se pueda grabar.")
            self.win.toast(hint)
            return
        try:
            self.size = path.stat().st_size
            if self.sheet(path):              # el tamaño de verdad es el de sus archivos de datos
                self.size = sum(f.stat().st_size for f in path.parent.iterdir()
                                if f.stem == path.stem and f.suffix.lower() in (".bin", ".img", ".wav"))
        except OSError as e:
            self.win.toast(tr("No se puede leer la imagen.") + f" {e.strerror}")
            return
        self.path = str(path)
        self.refresh()

    @staticmethod
    def sheet(path: Path) -> bool:
        """¿Es la hoja de un CD, y no una imagen normal?"""
        return path.suffix.lower().lstrip(".") in SHEETS

    def refresh(self) -> None:
        """Actualiza la imagen elegida y el botón."""
        self.chosen.set_visible(bool(self.path))
        self.name.set_label(Path(self.path).name)
        self.detail.set_label(size(self.size))
        self.panel.set_state(self.size, self._reason())

    def _reason(self) -> str:
        """Por qué no se puede grabar todavía; vacío si se puede."""
        if not self.path:
            return tr("Elige una imagen para continuar.")
        if self.sheet(Path(self.path)):
            if not self.win.works("images"):
                return tr("Falta cdrdao para este tipo de imagen. Mira en Requisitos.")
            return self.blank_reason(CD)
        reason = self.blank_reason()
        return reason or (tr("No cabe en este disco.") if self.drive and self.size > self.drive.space else "")

    def burn(self) -> None:
        """Graba la imagen."""
        path, speed, verify = self.path, self.panel.speed.value, self.win.cfg["verify"]

        def make(drive, report):
            if self.sheet(Path(path)):
                return CueJob(drive, config.WORK, path, speed=speed, on_status=report)
            return ImageJob(drive, config.WORK, path, speed=speed, verify=verify, on_status=report)
        stage = Stage(tr("Imagen grabada"), make, blocks=-(-self.size // BLOCK))
        self.confirm_erase(lambda: self.win.run([stage]))


class CopyPage(Page):
    """Copia un disco en otro, o lo guarda en el equipo."""

    def __init__(self, win):
        super().__init__(win)
        steps = column(*(row(label(str(n), "mono accent"), label(text, wrap=True), spacing=12) for n, text in (
            (1, tr("Mete el disco original y pulsa Copiar.")),
            (2, tr("Cuando termine de leerlo, te pediré uno vacío.")),
            (3, tr("Se graba la copia y se borra el archivo temporal.")))), spacing=8)
        self.note = label("", "notice", wrap=True)
        self.copy = button(tr("Copiar disco"), css="suggested-action go", on_click=self.start)
        self.keep = button(tr("Solo guardarlo en el equipo"), css="go", on_click=self.save)
        self.verify = Gtk.Switch(active=win.cfg["verify"])
        self.verify.connect("notify::active", lambda s, _p: win.set_option("verify", s.get_active()))
        self.body.append(column(
            label(tr("Copiar disco"), "h1"),
            label(tr("Hace una copia exacta de un CD, DVD o Blu-ray con una sola grabadora. No copia películas ni "
                     "juegos con protección anticopia."), "dim", wrap=True), steps, self.note,
            option(tr("Comprobar al terminar"), self.verify), row(self.copy, self.keep, spacing=10), spacing=14,
            css="panel"))
        self.refresh()

    def refresh(self) -> None:
        """Comprueba si hay un disco que se pueda leer."""
        reason = self._reason()
        self.note.set_label(reason)
        self.note.set_visible(bool(reason))
        self.verify.set_active(self.win.cfg["verify"])
        self.copy.set_sensitive(not reason and self.win.works("burn"))
        self.keep.set_sensitive(not reason)

    def _reason(self) -> str:
        """Por qué no se puede copiar todavía; vacío si se puede."""
        drive = self.drive
        if not drive:
            return tr("Conecta una grabadora.")
        if not drive.loaded:
            return tr("Mete el disco que quieres copiar.")
        if drive.blank:
            return tr("El disco que hay está vacío. Mete el que quieres copiar.")
        if drive.audio_tracks and not self.win.works("images"):
            return tr("Falta cdrdao para copiar CD de música. Mira en Requisitos.")
        return ""

    def start(self) -> None:
        """Lee el original, pide el disco vacío y graba la copia."""
        drive, folder = self.drive, config.WORK / f"copia-{time.time_ns()}"
        if not drive:
            return
        audio, verify = bool(drive.audio_tracks), self.win.cfg["verify"]
        target = folder / ("disco.toc" if audio else "disco.iso")

        def write(new, report):
            if audio:
                return CueJob(new, config.WORK, str(target), on_status=report)
            return ImageJob(new, config.WORK, str(target), verify=verify, on_status=report)
        read = Stage(tr("Disco leído"), lambda original, report: ReadDiscJob(original, config.WORK, target, audio=audio,
                                                                             on_status=report))
        burn = Stage(tr("Copia terminada"), write, prompt=tr("Saca el original y mete un disco vacío"),
                     family=drive.kind.family, blocks=0 if audio else -(-drive.used // BLOCK))
        self.win.run([read, burn], lambda: shutil.rmtree(folder, ignore_errors=True))

    def save(self) -> None:
        """Guarda el disco como archivo."""
        source = self.drive
        if not source:
            return
        audio = bool(source.audio_tracks)
        suffix = ".toc" if audio else ".iso"
        name = (source.label or tr("disco")).replace("/", "-")

        def chosen(paths: list[str]) -> None:
            target = Path(paths[0]).with_suffix(suffix)
            stage = Stage(tr("Disco guardado en el equipo"), lambda drive, report: ReadDiscJob(
                drive, config.WORK, target, audio=audio, on_status=report), eject=False)
            self.win.run([stage])
        choose_target(self.win, tr("Guardar el disco"), name + suffix, chosen)


class ErasePage(Page):
    """Borra un disco regrabable."""

    def __init__(self, win):
        super().__init__(win)
        self.content, self.note = label("", wrap=True), label("", "notice", wrap=True)
        self.full = Gtk.Switch()
        self.go = button(tr("Borrar disco"), css="destructive-action go", on_click=self.confirm)
        self.body.append(column(
            label(tr("Borrar disco"), "h1"),
            label(tr("Deja como nuevo un CD-RW, DVD±RW, DVD-RAM o BD-RE para volver a usarlo."), "dim", wrap=True),
            self.content, self.note,
            option(tr("Borrado completo: más lento, para que no se pueda recuperar con facilidad"), self.full),
            row(self.go), spacing=14, css="panel"))
        self.refresh()

    def refresh(self) -> None:
        """Enseña qué contiene el disco."""
        drive, reason = self.drive, ""
        if not drive:
            reason = tr("Conecta una grabadora.")
        elif not drive.loaded:
            reason = tr("Mete el disco que quieres borrar.")
        elif not drive.kind.rewritable:
            reason = tr("Este disco es {name}: solo se graba una vez y no se puede borrar.", name=drive.kind.name)
        elif not self.win.works("burn"):
            reason = tr("Falta un programa para grabar. Mira en Requisitos.")
        self.content.set_visible(not reason)
        if drive and not reason:
            self.content.set_label(tr("{name} vacío.", name=drive.kind.name) if drive.blank else
                                   tr("{name} «{label}», con {size}.", name=drive.kind.name,
                                      label=drive.label or tr("sin nombre"), size=size(drive.used)))
        self.note.set_label(reason)
        self.note.set_visible(bool(reason))
        self.go.set_sensitive(not reason)

    def confirm(self) -> None:
        """Pregunta y borra."""
        full = self.full.get_active()
        stage = Stage(tr("Disco borrado"), lambda drive, report: EraseJob(drive, config.WORK, full=full,
                                                                          on_status=report), eject=False)
        ask(self.win, tr("¿Borrar este disco?"), self.content.get_label() + "\n" + tr("No se puede deshacer."),
            tr("Borrar"), lambda: self.win.run([stage]), danger=True)


class NeedsPage(Page):
    """Qué necesita el programa y qué falta."""

    def __init__(self, win):
        super().__init__(win)
        self.rows = column()
        self.install_button = button(tr("Instalar lo que falta"), css="suggested-action", on_click=win.install)
        self.again = button(tr("Volver a comprobar"), "refresh", on_click=win.check_needs)
        self.body.append(column(
            label(tr("Requisitos"), "h1"),
            label(tr("Se revisan cada vez que abres el programa, con una grabación simulada que no usa la grabadora."),
                  "dim", wrap=True), self.rows, row(self.install_button, self.again, spacing=10), spacing=14,
            css="panel"))
        self.refresh()

    def refresh(self) -> None:
        """Vuelve a pintar la lista."""
        refill(self.rows, need_rows(self.win.needs))
        self.install_button.set_visible(bool(requirements.packages(self.win.needs)) and requirements.can_install())
        self.again.set_sensitive(not self.win.checking)


def need_rows(needs) -> list[Gtk.Box]:
    """Una línea por requisito, con lo que hay que hacer si falta."""
    rows = []
    for need in needs:
        css = "good" if need.ok else "bad"
        text = column(label(tr(need.title), "strong", wrap=True),
                      label(need.detail, "small dim mono", wrap=True), hexpand=True)
        if not need.ok and need.fix:
            text.append(label(need.fix, "small", wrap=True, selectable=True))
        rows.append(row(icon("ok" if need.ok else "fail", 18, css), text,
                        label(tr("Listo") if need.ok else tr("Falta"), f"small {css}"), spacing=12, css="file-row"))
    return rows


def install_missing(win) -> None:
    """Instala los paquetes que faltan y vuelve a comprobar."""
    names = requirements.packages(win.needs)

    def done(_result, error) -> None:
        win.toast(str(error) if error else tr("Instalado."))
        win.check_needs()
    in_thread(lambda: requirements.install(names), done)
