"""Piezas de la interfaz: textos, botones, avisos y el dibujo del disco."""
from __future__ import annotations

import math
import threading
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from .i18n import tr

ACCENT, WARN, PLANNED, EMPTY = (1.0, 0.58, 0.34), (0.97, 0.82, 0.33), (0.42, 0.27, 0.19), (0.133, 0.157, 0.2)
PANEL, EDGE, HOLE = (0.086, 0.102, 0.129), (0.224, 0.255, 0.306), (0.055, 0.067, 0.086)
SPIN_MS, SPIN_STEP = 100, 0.16                # el brillo gira despacio: 10 dibujos por segundo bastan


def in_thread(work, done) -> None:
    """Ejecuta `work()` fuera de la interfaz y entrega `done(resultado, error)` en ella."""
    def run():
        try:
            result, error = work(), None
        except Exception as e:  # noqa: BLE001 — el error se enseña al usuario; nunca se pierde
            result, error = None, e
        GLib.idle_add(lambda: done(result, error) and False)
    threading.Thread(target=run, daemon=True).start()


def label(text="", css="", *, wrap=False, xalign=0.0, **kw) -> Gtk.Label:
    """Un texto."""
    out = Gtk.Label(label=text, xalign=xalign, css_classes=css.split(), **kw)
    if wrap:
        out.set_wrap(True)
        out.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if "max_width_chars" not in kw:       # con ancho fijado, el texto no ensancha su panel
            out.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
    return out


def short(text="", css="", **kw) -> Gtk.Label:
    """Un texto de una línea que se corta con «…» si no cabe."""
    return label(text, css, ellipsize=Pango.EllipsizeMode.MIDDLE, hexpand=True, **kw)


def icon(name: str, size=16, css="") -> Gtk.Image:
    """Icono propio de data/icons, sin el sufijo «-symbolic»; toma el color del texto."""
    return Gtk.Image(icon_name=f"burnc-{name}-symbolic", pixel_size=size, css_classes=css.split(),
                     valign=Gtk.Align.CENTER)


def set_icon(image: Gtk.Image, name: str) -> None:
    """Cambia el dibujo de un icono."""
    image.set_from_icon_name(f"burnc-{name}-symbolic")


def column(*children, spacing=0, css="", **kw) -> Gtk.Box:
    """Coloca piezas una debajo de otra."""
    return _box(Gtk.Orientation.VERTICAL, children, spacing, css, kw)


def row(*children, spacing=8, css="", **kw) -> Gtk.Box:
    """Coloca piezas una al lado de otra."""
    return _box(Gtk.Orientation.HORIZONTAL, children, spacing, css, kw)


def _box(orientation, children, spacing, css, kw) -> Gtk.Box:
    out = Gtk.Box(orientation=orientation, spacing=spacing, css_classes=css.split(), **kw)
    for child in children:
        out.append(child)
    return out


def clear(box: Gtk.Box) -> None:
    """Vacía una caja."""
    while child := box.get_first_child():
        box.remove(child)


def button(text: str, name="", css="", on_click: Callable | None = None, **kw) -> Gtk.Button:
    """Botón con texto y, si se quiere, un icono."""
    out = Gtk.Button(css_classes=css.split(), **kw)
    if name:
        out.set_child(Adw.ButtonContent(label=text, icon_name=f"burnc-{name}-symbolic"))
    else:
        out.set_label(text)
    if on_click:
        out.connect("clicked", lambda *_: on_click())
    return out


def icon_button(name: str, tooltip: str, on_click: Callable) -> Gtk.Button:
    """Botón pequeño solo con icono; el texto sale al pasar el ratón y lo lee el lector de pantalla."""
    out = Gtk.Button(icon_name=f"burnc-{name}-symbolic", tooltip_text=tooltip, css_classes=["flat"],
                     valign=Gtk.Align.CENTER)
    out.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    out.connect("clicked", lambda *_: on_click())
    return out


def option(text: str, control: Gtk.Widget) -> Gtk.Box:
    """Una opción: su nombre a la izquierda y su control a la derecha."""
    control.set_valign(Gtk.Align.CENTER)
    name = label(text, "small", hexpand=True, wrap=True, mnemonic_widget=control)
    control.update_property([Gtk.AccessibleProperty.LABEL], [text])
    return row(name, control, spacing=12)


def drop_area(widget: Gtk.Widget, on_paths: Callable[[list[str]], None]) -> None:
    """Permite soltar archivos y carpetas encima de `widget`."""
    target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)

    def dropped(_target, value, _x, _y) -> bool:
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            on_paths(paths)
        return bool(paths)
    target.connect("drop", dropped)

    def entered(*_) -> Gdk.DragAction:
        widget.add_css_class("drop-active")
        return Gdk.DragAction.COPY
    target.connect("enter", entered)
    target.connect("leave", lambda *_: widget.remove_css_class("drop-active"))
    widget.add_controller(target)


def _chosen(finish: Callable, on_paths: Callable[[list[str]], None]) -> Callable:
    """Recoge lo elegido en una ventana de archivos; si se cancela, no hace nada."""
    def done(_dialog, result):
        try:
            files = finish(result)
        except GLib.Error:
            return
        files = [files] if hasattr(files, "get_path") else list(files)
        paths = [f.get_path() for f in files if f and f.get_path()]
        if paths:
            on_paths(paths)
    return done


def choose_files(win, title: str, on_paths, patterns: tuple[str, ...] = ()) -> None:
    """Pide uno o varios archivos."""
    dialog = Gtk.FileDialog(title=title)
    if patterns:
        only = Gtk.FileFilter(name=", ".join("*." + p for p in patterns[:6]))
        for suffix in patterns:
            only.add_suffix(suffix)
        dialog.set_default_filter(only)
    dialog.open_multiple(win, None, _chosen(dialog.open_multiple_finish, on_paths))


def choose_folders(win, title: str, on_paths) -> None:
    """Pide una o varias carpetas."""
    dialog = Gtk.FileDialog(title=title)
    dialog.select_multiple_folders(win, None, _chosen(dialog.select_multiple_folders_finish, on_paths))


def choose_target(win, title: str, name: str, on_paths) -> None:
    """Pide dónde guardar un archivo."""
    dialog = Gtk.FileDialog(title=title, initial_name=name)
    dialog.save(win, None, _chosen(dialog.save_finish, on_paths))


def ask(win, title: str, body: str, accept: str, on_accept: Callable[[], None], *, danger=False,
        extra: Gtk.Widget | None = None) -> Adw.AlertDialog:
    """Pregunta antes de hacer algo. Escape o «Cancelar» no hacen nada."""
    dialog = Adw.AlertDialog(heading=title, body=body, extra_child=extra)
    dialog.add_response("no", tr("Cancelar"))
    dialog.add_response("yes", accept)
    dialog.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE if danger else
                                   Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("no" if danger else "yes")
    dialog.set_close_response("no")
    dialog.connect("response", lambda _d, answer: on_accept() if answer == "yes" else None)
    dialog.present(win)
    return dialog


class Disc(Gtk.DrawingArea):
    """El disco dibujado. Se llena de dentro hacia fuera, como al grabar, y el área pintada equivale a los datos."""

    INNER, OUTER = 0.317, 0.90                # radios de la zona de datos, respecto al del dibujo

    def __init__(self, side=190):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.IMG)
        self.planned, self.burned, self.over, self.angle, self.timer = 0.0, 0.0, False, 0.0, 0
        self.busy = False
        self.set_side(side)
        self.set_draw_func(self._draw)
        self.connect("unmap", lambda *_: self.spin(False))

    def set_side(self, side: int) -> None:
        """Cambia el tamaño del dibujo."""
        self.set_content_width(side)
        self.set_content_height(side)

    def fill(self, planned: float, burned=0.0, over=False, busy=False) -> None:
        """`planned`: parte que ocuparán los datos. `burned`: parte ya grabada. `over`: no caben."""
        values = (min(1.0, planned), min(1.0, burned), over, busy)
        if values != (self.planned, self.burned, self.over, self.busy):
            self.planned, self.burned, self.over, self.busy = values
            self.update_property([Gtk.AccessibleProperty.LABEL],
                                 [tr("Disco ocupado al {n} %", n=round(planned * 100))])
            self.queue_draw()

    def spin(self, on: bool) -> None:
        """Hace girar el brillo mientras se graba, salvo que el sistema tenga las animaciones apagadas."""
        if on and not self.timer and self.get_settings().get_property("gtk-enable-animations"):
            self.timer = GLib.timeout_add(SPIN_MS, self._turn)
        elif not on and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def _turn(self) -> bool:
        self.angle = (self.angle + SPIN_STEP) % (2 * math.pi)
        self.queue_draw()
        return True

    def _draw(self, _area, cr, width, height) -> None:
        radius = min(width, height) / 2
        cr.translate(width / 2, height / 2)
        inner, outer = radius * self.INNER, radius * self.OUTER

        def disc(r, color):
            cr.set_source_rgb(*color)
            cr.arc(0, 0, r, 0, 2 * math.pi)
            cr.fill()

        def reach(part):                      # radio hasta el que llega una parte del área
            return math.sqrt(inner ** 2 + part * (outer ** 2 - inner ** 2))
        disc(radius * 0.94, EMPTY)
        if self.planned > 0:
            disc(reach(self.planned), WARN if self.over else PLANNED if self.busy else ACCENT)
        if self.burned > 0:
            disc(reach(self.burned), ACCENT)
        cr.save()
        cr.rotate(self.angle)
        cr.set_source_rgba(1, 1, 1, 0.09)
        for start in (0.0, math.pi):          # dos brillos opuestos
            cr.move_to(0, 0)
            cr.arc(0, 0, radius * 0.94, start, start + 0.45)
            cr.fill()
        cr.restore()
        if self.over:                         # borde discontinuo: los datos se salen
            cr.set_source_rgb(*WARN)
            cr.set_line_width(radius * 0.035)
            cr.set_dash([radius * 0.06, radius * 0.05])
            cr.arc(0, 0, radius * 0.975, 0, 2 * math.pi)
            cr.stroke()
            cr.set_dash([])
        disc(radius * 0.30, EDGE)
        disc(radius * 0.285, PANEL)
        disc(radius * 0.13, EDGE)
        disc(radius * 0.115, HOLE)
