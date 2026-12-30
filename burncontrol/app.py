"""Ventana principal: el menú a la izquierda, la grabadora arriba y la sección elegida."""
from __future__ import annotations

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from . import APP_ID, __version__, config, drives, requirements
from .discs import Drive, nominal
from .i18n import SETTINGS, resolve, setup, tr
from .page import Page, refill
from .page_data import DataPage
from .page_music import MusicPage
from .page_tools import CopyPage, ErasePage, ImagePage, NeedsPage, install_missing, need_rows
from .requirements import Need
from .runner import BurnView, Stage
from .widgets import ask, button, column, icon, icon_button, in_thread, label, row, short

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
# clave interna, nombre en el menú, icono
SECTIONS = (("data", "Datos", "data"), ("music", "Música", "music"), ("image", "Imagen de disco", "iso"),
            ("copy", "Copiar disco", "copy"), ("erase", "Borrar disco", "erase"), ("needs", "Requisitos", "tool"))
NARROW, LOW = "max-width: 900px", "max-height: 780px"


class MainWindow(Adw.ApplicationWindow):
    """La ventana del programa. Sabe qué grabadora hay, qué falta por instalar y qué sección se ve."""

    def __init__(self, app):
        super().__init__(application=app, title="Burn Control", default_width=1180, default_height=860,
                         css_classes=["burn"], width_request=420, height_request=400)
        self.cfg = config.load()
        self.drives: list[Drive] = []
        self.drive: Drive | None = None
        self.needs: list[Need] = []
        self.service_error = ""
        self.inspecting = False               # se está preguntando a la grabadora por el disco
        self.known: tuple = ()                # último disco inspeccionado, para no repetirlo
        self.checking = False
        self.warned = False                   # la ventana de requisitos sale sola una vez, no más
        self.closing = False

        self.data, self.music, self.image = DataPage(self), MusicPage(self), ImagePage(self)
        self.pages: dict[str, Page] = {"data": self.data, "music": self.music, "image": self.image,
                                       "copy": CopyPage(self), "erase": ErasePage(self), "needs": NeedsPage(self)}
        self.runner = BurnView(self)
        self._build()
        self.watcher = drives.Watcher(self.reload)
        self.connect("close-request", self._close)
        self.go("data")
        self.reload()
        self.check_needs()

    # --- construcción de la ventana ---
    def _build(self) -> None:
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Burn Control",
                                                            subtitle=tr("versión {n}", n=__version__)))
        self.menu_button = Gtk.ToggleButton(icon_name="burnc-menu-symbolic", tooltip_text=tr("Secciones"),
                                            visible=False)
        header.pack_start(self.menu_button)
        self.language = self._language_button()
        header.pack_end(self.language)

        self.nav = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.BROWSE,
                               margin_top=12)
        self.stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        for key, title, icon_name in SECTIONS:
            self.stack.add_named(self.pages[key], key)
            line = row(icon(icon_name), label(tr(title), hexpand=True), spacing=12)
            if key == "needs":
                self.alert = icon("warn", css="caution")
                self.alert.set_visible(False)
                self.alert.set_tooltip_text(tr("Falta algo"))
                line.append(self.alert)
            self.nav.append(line)
        self.nav.connect("row-selected", self._section)

        self.disc_icon = icon("copy", 20, "accent")
        self.disc_name, self.disc_detail = short("", "strong"), short("", "small dim")
        self.picker = Gtk.DropDown(visible=False, valign=Gtk.Align.CENTER, tooltip_text=tr("Grabadora"))
        self.picker.connect("notify::selected", self._pick)
        self.eject_button = button(tr("Expulsar"), "eject", valign=Gtk.Align.CENTER, on_click=self.eject)
        card = row(self.disc_icon, column(self.disc_name, self.disc_detail, hexpand=True), self.picker,
                   icon_button("refresh", tr("Leer el disco otra vez (F5)"), lambda: self.reload(force=True)),
                   self.eject_button, spacing=12, css="panel", margin_top=16, margin_bottom=14, margin_start=22,
                   margin_end=22)

        self.content = Gtk.Stack(hexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.content.add_named(column(card, self.stack), "pages")
        self.content.add_named(self.runner, "burn")
        self.split = Adw.OverlaySplitView(content=self.content, sidebar=column(self.nav, css="sidebar"),
                                          min_sidebar_width=190, max_sidebar_width=210)
        self.split.bind_property("show-sidebar", self.menu_button, "active",
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        view = Adw.ToolbarView(content=self.split)
        view.add_top_bar(header)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)
        # GTK aplica una sola regla a la vez y gana la última: por eso hay una para «estrecha y baja».
        for condition, narrow, low in ((LOW, False, True), (NARROW, True, False), (f"{NARROW} and {LOW}", True, True)):
            rule = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(condition))
            rule.connect("apply", lambda _r, narrow=narrow, low=low: self._layout(narrow, low))
            rule.connect("unapply", lambda _r: self._layout(False, False))
            self.add_breakpoint(rule)

    def _layout(self, narrow: bool, low: bool) -> None:
        """Adapta la ventana: estrecha (menú escondido) o baja (todo más junto)."""
        self.split.set_collapsed(narrow)
        self.menu_button.set_visible(narrow)
        (self.add_css_class if low else self.remove_css_class)("compact")
        for page in self.pages.values():
            page.set_layout(narrow, low)
        self.runner.set_layout(narrow, low)

    def _language_button(self) -> Gtk.MenuButton:
        """Botón «ES» o «EN» de la barra de título con los idiomas disponibles."""
        menu = Gio.Menu()
        for key, name in SETTINGS.items():
            menu.append(tr(name), f"win.language::{key}")
        action = Gio.SimpleAction.new_stateful("language", GLib.VariantType.new("s"),
                                               GLib.Variant("s", self.cfg["language"]))
        # En idle: cambiar de idioma cierra esta ventana y antes debe cerrarse el menú.
        action.connect("activate", lambda _, value: GLib.idle_add(self.switch_language, value.get_string()))
        self.add_action(action)
        out = Gtk.MenuButton(menu_model=menu, tooltip_text=tr("Idioma"), always_show_arrow=True)
        out.set_child(Adw.ButtonContent(icon_name="burnc-globe-symbolic", label=resolve(self.cfg["language"]).upper()))
        out.update_property([Gtk.AccessibleProperty.LABEL], [tr("Idioma")])
        return out

    # --- menú ---
    @property
    def section(self) -> str:
        """Clave de la sección que se está viendo."""
        return self.stack.get_visible_child_name() or "data"

    def go(self, key: str) -> None:
        """Abre una sección por su clave."""
        self.nav.select_row(self.nav.get_row_at_index([s[0] for s in SECTIONS].index(key)))

    def _section(self, _list, chosen) -> None:
        if chosen:
            key = SECTIONS[chosen.get_index()][0]
            self.stack.set_visible_child_name(key)
            self.pages[key].refresh()
            if self.split.get_collapsed():
                self.split.set_show_sidebar(False)

    # --- grabadora y disco ---
    def reload(self, force=False) -> None:
        """Vuelve a mirar qué grabadoras y discos hay. Mientras se graba no se molesta a la grabadora."""
        if self.runner.running or self.closing:
            return

        def done(found, error) -> None:
            if self.closing or self.runner.running:
                return
            self.service_error = str(error) if error else ""
            self.drives = found or []
            before = self.drive.device if self.drive else ""
            chosen = next((d for d in self.drives if d.device == before), self.drives[0] if self.drives else None)
            names = [d.name for d in self.drives]
            self.picker.set_visible(len(names) > 1)
            if chosen and len(names) > 1:
                self.picker.set_model(Gtk.StringList.new(names))
                self.picker.set_selected(self.drives.index(chosen))
            self._use(chosen, force)
        in_thread(drives.list_drives, done)

    def _pick(self, *_) -> None:
        """El usuario eligió otra grabadora."""
        chosen = self.picker.get_selected()
        if chosen < len(self.drives) and self.drive and self.drives[chosen].device != self.drive.device:
            self._use(self.drives[chosen])

    def _use(self, drive: Drive | None, force=False) -> None:
        """Pasa a usar una grabadora; si hay un disco nuevo, pregunta cuánto cabe en él."""
        state = (drive.device, drive.media, drive.blank, drive.used, drive.label) if drive else ()
        if state == self.known and not force:
            return
        self.known, self.drive = state, drive
        self.inspecting = bool(drive and drive.ready and self.works("burn"))
        self._draw()
        if not drive or not self.inspecting:
            return

        def done(result, _error) -> None:
            if self.known != state:           # cambió mientras se preguntaba: ya viene otra respuesta
                return
            self.inspecting = False
            self.drive = result or drive
            self._draw()
        in_thread(lambda: drives.inspect(drive), done)

    def _draw(self) -> None:
        """Pone al día la tarjeta de la grabadora y la sección visible."""
        drive = self.drive
        if not drive:
            title, detail = tr("No hay ninguna grabadora"), self.service_error or tr("Conéctala y aparecerá aquí.")
        elif not drive.loaded:
            title, detail = tr("No hay ningún disco"), drive.name
        else:
            kind = drive.kind
            if self.inspecting:
                state = tr("leyendo el disco…")
            elif drive.blank:
                state = tr("{size}, vacío", size=nominal(drive))
            elif drive.audio_tracks:
                state = tr("CD de música, {n} pistas", n=drive.audio_tracks)
            else:
                state = f"«{drive.label}»" if drive.label else tr("con datos")
            title = f"{kind.name}: {state}"
            use = tr("regrabable") if kind.rewritable else tr("se graba una sola vez") if kind.writable else \
                tr("solo lectura")
            detail = f"{drive.name} · {use}"
        self.disc_name.set_label(title)
        self.disc_detail.set_label(detail)
        self.eject_button.set_sensitive(bool(drive and drive.loaded and not self.inspecting))
        self.pages[self.section].refresh()
        self.runner.disc_changed()

    def eject(self) -> None:
        """Expulsa el disco."""
        drive = self.drive
        if not drive:
            return
        self.eject_button.set_sensitive(False)

        def done(_result, error) -> None:
            if error:
                self.toast(str(error))
            self.reload(force=True)
        in_thread(lambda: drives.eject(drive), done)

    # --- requisitos ---
    def works(self, area: str) -> bool:
        """¿Está todo lo que necesita una parte del programa? Hasta comprobarlo se supone que sí."""
        return all(n.ok for n in self.needs if n.area == area)

    def check_needs(self) -> None:
        """Revisa lo que hace falta sin congelar la ventana."""
        if self.checking or self.runner.running:
            return
        self.checking = True
        self.pages["needs"].refresh()

        def work():
            try:
                found, error = drives.list_drives(), ""
            except drives.DriveError as e:
                found, error = [], str(e)
            return requirements.check_all(found, error, config.WORK)
        in_thread(work, self._checked)

    def _checked(self, needs, error) -> None:
        self.checking = False
        if self.closing:
            return
        if error:
            self.toast(str(error))
        self.needs = needs or []
        serious = [n for n in self.needs if not n.ok and (n.area != requirements.ACCESS or n.package or
                                                          self.drives)]
        self.alert.set_visible(bool(serious))
        self.pages["needs"].refresh()
        self.pages[self.section].refresh()
        if serious and not self.warned:       # no tener grabadora no es grave: ya lo dice la tarjeta de arriba
            self.warned = True
            self._show_missing(serious)

    def _show_missing(self, missing: list[Need]) -> None:
        """Ventana que explica qué falta al abrir el programa."""
        names = requirements.packages(missing)
        rows = column()
        refill(rows, need_rows(missing))
        body = tr("Lo demás funciona. Esto es lo que falta y para qué sirve:")
        if any(n.area == requirements.BURN for n in missing):
            body = tr("Sin esto no se puede grabar:")
        if names and requirements.can_install():
            ask(self, tr("Falta algo para funcionar del todo"), body, tr("Instalar"), self.install, extra=rows)
            return
        if names:
            rows.append(label(tr("Instala estos paquetes con tu gestor: {names}", names=", ".join(names)), wrap=True,
                              selectable=True, margin_top=8))
        dialog = Adw.AlertDialog(heading=tr("Falta algo para funcionar del todo"), body=body, extra_child=rows)
        dialog.add_response("ok", tr("Entendido"))
        dialog.present(self)

    def install(self) -> None:
        """Instala lo que falta; el sistema pide la contraseña."""
        self.toast(tr("Instalando… Escribe tu contraseña cuando se te pida."))
        install_missing(self)

    # --- grabar ---
    def open_image(self, path: str) -> None:
        """Va a «Imagen de disco» con un archivo ya elegido. No graba nada: eso lo decide el usuario."""
        if self.runner.running or self.runner.waiting:
            self.toast(tr("Hay una grabación en marcha. Abre la imagen cuando termine."))
            return
        self.show_pages()
        self.go("image")
        self.image.choose([path])

    def run(self, stages: list[Stage], cleanup=lambda: None) -> None:
        """Cambia a la pantalla de grabación y empieza."""
        if self.runner.running:
            return
        self.nav.set_sensitive(False)
        self.language.set_sensitive(False)
        self.content.set_visible_child_name("burn")
        self.runner.start(stages, cleanup)

    def show_pages(self) -> None:
        """Vuelve a las secciones."""
        self.nav.set_sensitive(True)
        self.language.set_sensitive(True)
        self.content.set_visible_child_name("pages")
        self.pages[self.section].refresh()

    # --- ajustes y mensajes ---
    def set_option(self, key: str, value: bool) -> None:
        """Cambia un ajuste y lo guarda."""
        if self.cfg[key] != value:
            self.cfg[key] = value
            self.save_config()
            self.pages[self.section].refresh()

    def save_config(self) -> None:
        """Guarda los ajustes; si no se puede (por ejemplo, disco lleno), lo dice."""
        try:
            config.save(self.cfg)
        except OSError as e:
            self.toast(tr("No se pudo guardar: {error}", error=e))

    def switch_language(self, setting: str) -> None:
        """Guarda el idioma y vuelve a crear la ventana en la misma sección."""
        app = self.get_application()
        if setting == self.cfg["language"] or not app or self.runner.running or self.runner.waiting:
            return
        self.cfg["language"] = setting
        self.save_config()
        setup(setting)
        songs, section = self.music.songs, self.section
        new = MainWindow(app)
        new.warned = True
        new.music.songs = songs
        new.go(section)
        new.present()
        self.close()

    def toast(self, text: str) -> None:
        """Mensaje breve en la parte de abajo de la ventana."""
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=6))

    def notify_desktop(self, title: str, body: str) -> None:
        """Aviso del escritorio."""
        note = Gio.Notification.new(title)
        note.set_body(body)
        if app := self.get_application():
            app.send_notification("fin", note)

    def _close(self, *_) -> bool:
        """Al cerrar. Si se está grabando, pregunta: devolver True impide que se cierre."""
        if self.runner.running:
            self.runner.cancel()
            return True
        if self.runner.waiting:
            self.runner.abandon()             # borra los archivos temporales de la copia a medias
        self.closing = True
        self.watcher.stop()
        self.runner.disc.spin(False)
        self.data.stop()
        return False


class App(Adw.Application):
    """El programa: carga idioma, colores, iconos y atajos de teclado, y abre la ventana."""

    def __init__(self, **kw):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN, **kw)

    def do_startup(self):
        """Preparativos; GTK lo llama una sola vez, al arrancar."""
        Adw.Application.do_startup(self)
        setup(config.load()["language"])
        display = Gdk.Display.get_default()
        if not display:                       # sin pantalla no hay nada que enseñar
            sys.exit(tr("No hay ninguna pantalla disponible."))
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_string((Path(__file__).parent / "style.css").read_text(encoding="utf-8"))
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        icons = Gtk.IconTheme.get_for_display(display)
        icons.add_search_path(str(DATA_DIR / "icons"))
        icons.add_search_path(str(DATA_DIR))
        for name, handler, keys in (("close", lambda win: win.close(), ["<Control>q", "<Control>w"]),
                                    ("refresh", lambda win: win.reload(force=True), ["F5", "<Control>r"])):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, handler=handler: self._with_window(handler))
            self.add_action(action)
            self.set_accels_for_action(f"app.{name}", keys)

    def _with_window(self, handler) -> None:
        """Hace algo con la ventana abierta, si la hay."""
        win = self.get_active_window()
        if isinstance(win, MainWindow):
            handler(win)

    def do_activate(self):
        """Abre la ventana, o trae al frente la que ya estaba abierta."""
        (self.get_active_window() or MainWindow(self)).present()

    def do_open(self, files, _count, _hint):
        """Abre el programa con una imagen ya elegida, por ejemplo desde Mount Control."""
        self.do_activate()
        path = next((f.get_path() for f in files if f.get_path()), None)
        if path:
            self._with_window(lambda win: win.open_image(path))


def main(argv=None) -> int:
    """Punto de entrada del programa."""
    return App().run(argv)
