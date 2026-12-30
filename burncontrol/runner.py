"""Pantalla que se ve mientras se graba, y el encargado de llevar uno o varios trabajos seguidos."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Adw, GLib, Gtk

from . import __version__, config, drives
from .discs import BLOCK, Drive
from .engine import CLOSE, READ, STEP_NAMES, VERIFY, WRITE, BurnError, Job, Status
from .i18n import duration, number, size, tr
from .page import refill
from .power import Awake
from .project import CancelledError
from .widgets import Disc, ask, button, column, icon, in_thread, label, row


@dataclass
class Stage:
    """Un trabajo pendiente. `prompt` es lo que se pide antes de empezarlo, por ejemplo cambiar de disco."""

    title: str
    make: Callable[[Drive | None, Callable[[Status], None]], Job]
    prompt: str = ""
    needs_disc: bool = True
    blocks: int = 0
    family: str = ""                          # tipo de disco obligatorio: "cd", o vacío si da igual
    eject: bool | None = None                 # expulsar al terminar; None = lo que diga el ajuste


@dataclass
class Figure:
    """Un dato con su nombre debajo: velocidad, cantidad…"""

    name: Gtk.Label
    value: Gtk.Label


class BurnView(Gtk.ScrolledWindow):
    """Enseña el avance y el resultado. Solo hay un trabajo a la vez."""

    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.win = win
        self.stages: list[Stage] = []
        self.index = 0
        self.job: Job | None = None
        self.running = False                  # hay un trabajo en marcha ahora mismo
        self.waiting = False                  # se espera a que el usuario cambie el disco
        self.cleanup: Callable[[], None] = lambda: None
        self.latest: Status | None = None
        self.queued = False
        self.report = ""

        self.disc = Disc(300)
        self.title = label("", "h1", wrap=True)
        self.percent = label("", "percent mono")
        self.message = label("", wrap=True)
        self.steps = column(spacing=9, margin_top=8, margin_bottom=8)
        self.figures = {k: Figure(label(n, "small dim"), label("", "mono figure")) for k, n in
                        (("speed", tr("Velocidad")), ("done", tr("Hecho")), ("buffer", tr("Memoria de reserva")))}
        self.stats = row(*(column(f.name, f.value) for f in self.figures.values()), spacing=28)
        self.awake = label(tr("El equipo no se suspenderá hasta que termine."), "small dim", wrap=True)
        self.buttons = row(margin_top=6)
        text = column(self.title, self.percent, self.message, self.steps, self.stats, self.awake, self.buttons,
                      spacing=8, hexpand=True, valign=Gtk.Align.CENTER)
        self.sides = row(self.disc, text, spacing=36, css="panel", vexpand=True, margin_top=16, margin_bottom=18,
                         margin_start=22, margin_end=22)
        self.set_child(self.sides)

    def set_layout(self, narrow: bool, low: bool) -> None:
        """Adapta el dibujo a la ventana."""
        self.sides.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
        self.disc.set_side(170 if narrow else 230 if low else 300)

    # --- marcha de los trabajos ---
    def start(self, stages: list[Stage], cleanup: Callable[[], None] = lambda: None) -> None:
        """Empieza una serie de trabajos. `cleanup` se llama al final, pase lo que pase."""
        self.stages, self.index, self.cleanup = stages, 0, cleanup
        self._begin()

    def _begin(self) -> None:
        """Hace el trabajo actual en otro hilo."""
        stage, drive = self.stages[self.index], self.win.drive
        self.running, self.waiting, self.latest = True, False, None
        try:
            self.job = stage.make(drive, self._from_thread)
        except BurnError as e:
            self._finished(None, e)
            return
        self._draw_start()
        job = self.job

        def work() -> None:
            with Awake(tr("Grabando un disco")):
                if drive and stage.needs_disc:
                    drives.release(drive)
                job.run()
        in_thread(work, self._finished)

    def _from_thread(self, status: Status) -> None:
        """Recibe el avance desde el otro hilo. Solo se dibuja el último: así nunca se acumulan."""
        self.latest = status
        if not self.queued:
            self.queued = True
            GLib.idle_add(self._draw_status)

    def _finished(self, _result, error) -> None:
        self.running = False
        self.disc.spin(False)
        self._save_report(error)
        stage = self.stages[self.index]
        if not error and self.index + 1 < len(self.stages):
            self.index += 1
            self._after(True, self._ask_disc)
            return
        self.cleanup()
        self.cleanup = lambda: None
        self._draw_end(error)
        self._notify(error)
        if error or not stage.needs_disc:
            self.win.reload()
        else:
            self._after(self.win.cfg["eject"] if stage.eject is None else stage.eject, self.win.reload)

    def _after(self, eject: bool, then: Callable[[], None]) -> None:
        """Expulsa el disco si toca y sigue."""
        drive = self.win.drive
        if not drive or not eject:
            then()
            return

        def done(_result, error) -> None:
            if error:                         # no es grave: el disco está bien y se puede sacar a mano
                self.win.toast(tr("Saca el disco a mano: {error}", error=error))
            then()
        in_thread(lambda: drives.eject(drive), done)

    def cancel(self) -> None:
        """Pregunta y cancela."""
        if self.waiting:
            self.abandon()
            return
        drive, step = self.win.drive, self.latest.step if self.latest else ""
        lost = drive and self.stages[self.index].needs_disc and not drive.kind.rewritable and step in (WRITE, CLOSE)
        ask(self.win, tr("¿Cancelar la grabación?"),
            tr("El disco solo se graba una vez: quedará inservible.") if lost else
            tr("Se detendrá en cuanto la grabadora lo permita."), tr("Cancelar la grabación"), self.stop, danger=True)

    def stop(self) -> None:
        """Cancela sin preguntar."""
        if self.running and self.job:
            self.message.set_label(tr("Cancelando…"))
            in_thread(self.job.cancel, lambda *_: None)

    def abandon(self) -> None:
        """Se deja la serie a medias mientras se esperaba un disco."""
        self.waiting = False
        self.cleanup()
        self.cleanup = lambda: None
        self._draw_end(CancelledError())

    # --- cambio de disco ---
    def _ask_disc(self) -> None:
        """Pide el siguiente disco y espera."""
        self.waiting = True
        self.win.reload()
        self.title.set_label(self.stages[self.index].prompt)
        for widget in (self.percent, self.stats, self.awake):
            widget.set_visible(False)
        refill(self.steps, [])
        self.go = button(tr("Continuar"), css="suggested-action", on_click=self._begin)
        refill(self.buttons, [self.go, button(tr("Cancelar"), on_click=self.cancel)])
        self.disc.fill(0)
        self.disc_changed()

    def disc_changed(self) -> None:
        """La ventana avisa de que cambió el disco. No empieza solo: podría no ser el disco que se quería gastar."""
        if not self.waiting:
            return
        stage, drive = self.stages[self.index], self.win.drive
        if not drive or not drive.loaded:
            reason = tr("Cambia el disco y pulsa Continuar.")
        elif self.win.inspecting:
            reason = tr("Leyendo el disco…")
        elif not drive.ready or (stage.family and drive.kind.family != stage.family):
            reason = tr("Este disco no sirve. Hace falta uno vacío del tipo adecuado.")
        elif stage.blocks > drive.blocks:
            reason = tr("En este disco no cabe.")
        else:
            reason = ""
        note = "" if not drive or drive.blank else tr("Tiene datos: se borrarán.")
        self.message.set_label(reason or f"{drive.kind.name}. {note or tr('Listo para grabar.')}")
        self.go.set_sensitive(not reason)

    # --- dibujo ---
    def _draw_start(self) -> None:
        self.title.set_visible(len(self.stages) > 1)
        self.title.set_label(tr("Paso {n} de {total}", n=self.index + 1, total=len(self.stages)))
        for widget in (self.percent, self.awake, self.steps):
            widget.set_visible(True)
        self.percent.set_label("")
        self.message.set_label(tr("Empezando…"))
        self.stats.set_visible(False)
        refill(self.buttons, [button(tr("Cancelar"), on_click=self.cancel)])
        self.disc.fill(self._planned(), 0, busy=True)
        self.disc.spin(True)
        self._draw_steps("")

    def _planned(self) -> float:
        """Parte del disco que ocupará este trabajo."""
        stage, drive = self.stages[self.index], self.win.drive
        if not stage.needs_disc or not drive or not drive.blocks:
            return 1.0
        return min(1.0, stage.blocks / drive.blocks) or 1.0

    def _draw_steps(self, current: str, *, done=False) -> None:
        steps = self.job.steps if self.job else ()
        now = steps.index(current) if current in steps else 0
        rows = []
        for number_, step in enumerate(steps):
            state = "done" if done or number_ < now else "now" if number_ == now else ""
            image = {"done": "ok", "now": "now", "": "wait"}[state]
            css = {"done": "good", "now": "accent", "": ""}[state]
            rows.append(row(icon(image, 18, css), label(tr(STEP_NAMES[step])), spacing=11, css=f"step {state}"))
        refill(self.steps, rows)

    def _draw_status(self) -> bool:
        """Pinta el último avance recibido."""
        self.queued = False
        status = self.latest
        if not status or not self.running:
            return False
        known = status.fraction is not None
        self.percent.set_visible(known)
        if status.fraction is not None:
            self.percent.set_label(tr("{n} %", n=int(status.fraction * 100)))
        name = tr(STEP_NAMES[status.step])
        if status.left is not None:
            self.message.set_label(tr("{step}: quedan {time}", step=name, time=duration(status.left)))
        else:
            self.message.set_label(tr("{step}… Puede tardar unos minutos.", step=name) if not known else f"{name}…")
        planned = self._planned()
        written = {WRITE: status.fraction or 0, READ: status.fraction or 0, CLOSE: 1, VERIFY: 1}.get(status.step, 0)
        self.disc.fill(planned, planned * written, busy=True)
        self.stats.set_visible(status.speed > 0)
        self.figures["speed"].value.set_label(f"{number(status.speed / 1e6)} MB/s")
        self.figures["done"].value.set_label(size(status.done))
        buffer = self.figures["buffer"]
        buffer.value.set_label(tr("{n} %", n=status.buffer or 0))
        for part in (buffer.name, buffer.value):
            part.set_visible(status.buffer is not None)
        self._draw_steps(status.step)
        return False

    def _draw_end(self, error) -> None:
        """Resultado final, con el informe a mano."""
        stage, cancelled = self.stages[self.index], isinstance(error, CancelledError)
        self.title.set_visible(True)
        for widget in (self.percent, self.stats, self.awake):
            widget.set_visible(False)
        if cancelled:
            self.title.set_label(tr("Cancelado"))
            self.message.set_label(tr("No se terminó. Tu lista sigue guardada."))
        elif error:
            self.title.set_label(str(error))
            self.message.set_label(getattr(error, "detail", "") or tr("En el informe están los detalles."))
        else:
            self.title.set_label(stage.title)
            if self.job and VERIFY in self.job.steps:
                self.message.set_label(tr("Se ha vuelto a leer todo y es idéntico a los originales."))
            else:
                self.message.set_label(tr("Terminó sin errores."))
            if self.job and self.job.warnings:
                self.message.set_label(self.message.get_label() + "\n" + "\n".join(self.job.warnings[:5]))
        if error:
            self.steps.set_visible(False)
        else:
            self._draw_steps("", done=True)
        planned = self._planned()
        self.disc.fill(0 if error else planned, 0 if error else planned)
        refill(self.buttons, [button(tr("Volver"), css="suggested-action", on_click=self.win.show_pages),
                              button(tr("Ver el informe"), on_click=self.show_report)])

    # --- informe ---
    def _save_report(self, error) -> None:
        """Guarda qué se hizo y qué dijeron los programas."""
        drive, job = self.win.drive, self.job
        result = "OK" if not error else "CANCEL" if isinstance(error, CancelledError) else f"ERROR: {error}"
        head = [f"Burn Control {__version__}", time.strftime("%Y-%m-%d %H:%M:%S"),
                f"{drive.name} {drive.firmware}, {drive.kind.name}, {drive.blocks} x {BLOCK}" if drive else "-",
                f"{type(job).__name__ if job else '-'}: {result}", getattr(error, "detail", ""), ""]
        self.report = "\n".join([*head, *(job.tools.log if job else [])])
        try:
            config.save_report(self.report)
        except OSError as e:
            self.win.toast(tr("No se pudo guardar: {error}", error=e))

    def show_report(self) -> None:
        """Enseña el informe del último trabajo."""
        text = Gtk.TextView(editable=False, monospace=True, css_classes=["report"], wrap_mode=Gtk.WrapMode.WORD_CHAR)
        text.get_buffer().set_text(self.report)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=text, vexpand=True))
        view.add_top_bar(Adw.HeaderBar())
        view.add_bottom_bar(label(tr("Guardado en {folder}", folder=config.REPORTS), "small dim", xalign=0.5,
                                  margin_top=8, margin_bottom=8, wrap=True))
        Adw.Dialog(title=tr("Informe"), child=view, content_width=760, content_height=560).present(self.win)

    def _notify(self, error) -> None:
        """Avisa en el escritorio si la ventana no está a la vista."""
        if self.win.is_active() or isinstance(error, CancelledError):
            return
        self.win.notify_desktop(tr("La grabación falló") if error else self.stages[self.index].title,
                                str(error) if error else tr("Terminó sin errores."))
