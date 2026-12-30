"""Sección «Datos»: elegir archivos y carpetas, ver si caben y grabarlos."""
from __future__ import annotations

from pathlib import Path

from gi.repository import Gtk

from . import config, project
from .discs import BLOCK, DVD
from .engine import DataJob, SaveImageJob, volume_name
from .i18n import number, size, tr
from .page import BurnPanel, Page, refill
from .project import CancelledError, Entry
from .runner import Stage
from .widgets import (
    Disc,
    ask,
    button,
    choose_files,
    choose_folders,
    choose_target,
    column,
    drop_area,
    icon,
    icon_button,
    in_thread,
    label,
    option,
    row,
    short,
)

STYLES = (("universal", "Universal (cualquier equipo)"), ("iso", "ISO 9660 (equipos antiguos)"),
          ("video", "DVD de vídeo (carpeta VIDEO_TS)"))
MAX_LISTED = 12                               # rutas con problemas que se enseñan antes de resumir


class DataPage(Page):
    """La lista de archivos a la izquierda y el disco a la derecha."""

    def __init__(self, win):
        super().__init__(win)
        self.entries: list[Entry] = []
        self.measuring = 0
        self.closed = False
        saved, name = project.from_json(config.read_json(config.PROJECT))
        self.name = Gtk.Entry(text=name or tr("Mi disco"), hexpand=True, max_length=32)
        self.name.connect("changed", lambda *_: self.save())
        self.body.append(self._build())
        if saved:
            self.add([path for path, _ in saved], [n for _, n in saved])
        self.refresh()

    def _build(self) -> Gtk.Box:
        tools = row(label(tr("Qué vas a grabar"), "h2", hexpand=True),
                    button(tr("Archivos"), "plus", on_click=lambda: choose_files(self.win, tr("Añadir archivos"),
                                                                                self.add)),
                    button(tr("Carpeta"), "plus", on_click=lambda: choose_folders(self.win, tr("Añadir carpetas"),
                                                                                 self.add)))
        self.clean = icon_button("erase", tr("Vaciar la lista"), self.ask_clear)
        tools.append(self.clean)
        self.rows = column()
        hint = label(tr("Arrastra aquí archivos o carpetas"), "drop", xalign=0.5, vexpand=True, valign=Gtk.Align.END)
        left = column(tools, option(tr("Nombre del disco"), self.name), self.rows, hint, spacing=10, css="panel",
                      hexpand=True)
        drop_area(left, self.add)

        self.disc = Disc()
        self.total, self.room = label("", "mono figure", xalign=0.5), label("", "small dim", xalign=0.5, wrap=True)
        self.over_text = label("", wrap=True, max_width_chars=30)
        self.split_button = button("", css="", on_click=self.split)
        self.over = column(self.over_text, self.split_button, spacing=9, css="notice")
        self.style = Gtk.DropDown(model=Gtk.StringList.new([tr(name) for _, name in STYLES]))
        self.style.connect("notify::selected", lambda *_: self.refresh())
        self.panel = BurnPanel(self.win, tr("Grabar disco"), self.burn)
        self.image = button(tr("Guardar como imagen ISO"), css="flat", on_click=self.save_image)
        # El formato va en su propia línea: sus nombres son largos.
        style = column(label(tr("Formato"), "small"), self.style, spacing=4)
        self.right = column(self.disc, column(self.total, self.room), self.over, style, self.panel, self.image,
                            spacing=10, css="panel", width_request=320, hexpand=False)
        self.sides = row(left, self.right, spacing=14)
        return self.sides

    def set_layout(self, narrow: bool, low: bool) -> None:
        """En ventanas estrechas el disco va debajo; en las bajas se dibuja más pequeño."""
        self.sides.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
        self.disc.set_side(120 if low else 190)

    # --- la lista ---
    def add(self, paths: list[str], names: list[str] | None = None) -> None:
        """Mide y añade archivos o carpetas. Lo que ya está en la lista no se repite."""
        known = {e.source for e in self.entries}
        wanted = [(p, n) for p, n in zip(paths, names or [""] * len(paths), strict=True) if p not in known]
        if not wanted:
            return
        self.measuring += 1
        self.refresh()

        def done(found, error) -> None:
            self.measuring -= 1
            if self.closed or isinstance(error, CancelledError):
                return
            for entry in found or []:
                if entry.source not in {e.source for e in self.entries}:
                    name = project.unique_name(entry.name, {e.name for e in self.entries})
                    self.entries.append(Entry(**{**entry.__dict__, "name": name}))
            if error:
                self.win.toast(str(error))
            self.save()
            self.refresh()
        in_thread(lambda: [project.measure(p, n, lambda: self.closed) for p, n in wanted], done)

    def remove(self, entry: Entry) -> None:
        """Quita algo de la lista. No toca el archivo original."""
        self.entries.remove(entry)
        self.save()
        self.refresh()

    def ask_clear(self) -> None:
        """Pregunta y vacía la lista."""
        ask(self.win, tr("¿Vaciar la lista?"), tr("Tus archivos no se borran; solo se quitan de la lista."),
            tr("Vaciar"), self.clear)

    def clear(self) -> None:
        """Vacía la lista."""
        self.entries.clear()
        self.save()
        self.refresh()

    def save(self) -> None:
        """Recuerda la lista para la próxima vez, aunque el programa se cierre de golpe."""
        try:
            config.write_json(config.PROJECT, project.to_json(self.entries, self.name.get_text()))
        except OSError as e:
            self.win.toast(tr("No se pudo guardar: {error}", error=e))

    # --- dibujo ---
    @property
    def blocks(self) -> int:
        """Bloques que ocupará todo."""
        return round(project.total_blocks(self.entries))

    @property
    def format(self) -> str:
        """Clave del formato elegido."""
        return STYLES[self.style.get_selected()][0]

    def refresh(self) -> None:
        """Actualiza la lista, el disco y el botón."""
        rows = [self._row(e) for e in self.entries]
        if self.measuring:
            rows.append(row(Gtk.Spinner(spinning=True), label(tr("Midiendo…"), "dim"), css="file-row"))
        refill(self.rows, rows)
        self.clean.set_sensitive(bool(self.entries))
        drive, amount = self.drive, self.blocks * BLOCK
        room = drive.blocks if drive and drive.ready and not self.win.inspecting else 0
        over = bool(room) and self.blocks > room
        self.disc.fill(self.blocks / room if room else 0, over=over)
        self.total.set_label(size(amount) if self.entries else size(0))
        self.room.set_label(tr("de {n}", n=size(room * BLOCK)) if room else
                            tr("Mete un disco para ver si cabe"))
        self.over.set_visible(over)
        if over:
            discs = max(2, -(-self.blocks // room))
            self.over_text.set_label(tr("Sobran {n}. Quita algo de la lista o usa varios discos.",
                                        n=size((self.blocks - room) * BLOCK)))
            self.split_button.set_label(tr("Repartir en {n} discos", n=discs))
            self.split_button.set_visible(self.format != "video")
        self.panel.set_state(amount, self._reason(over))
        self.image.set_sensitive(bool(self.entries) and not self.measuring and self.win.works("burn"))

    def _row(self, entry: Entry) -> Gtk.Box:
        if entry.missing:
            detail, css = tr("Ya no está en su sitio: {path}", path=entry.source), "small caution"
        elif entry.unreadable:
            detail, css = tr("{n} elementos no se pueden leer", n=len(entry.unreadable)), "small caution"
        elif entry.is_dir:
            detail, css = (tr("1 archivo") if entry.files == 1 else tr("{n} archivos", n=entry.files)), "small dim"
        else:
            detail, css = str(Path(entry.source).parent), "small dim"
        text = column(short(entry.name, "strong", tooltip_text=entry.source), short(detail, css), hexpand=True)
        return row(icon("data" if entry.is_dir else "file", css="accent"), text, label(size(entry.size), "mono"),
                   icon_button("close", tr("Quitar {name}", name=entry.name), lambda: self.remove(entry)), spacing=12,
                   css="file-row")

    def _reason(self, over: bool) -> str:
        """Por qué no se puede grabar todavía; vacío si se puede."""
        if self.measuring:
            return tr("Midiendo los archivos…")
        if not any(not e.missing for e in self.entries):
            return tr("Añade archivos para empezar.")
        if self.format == "video":
            return self.blank_reason(DVD) or (tr("No cabe en este disco.") if over else "")
        return self.blank_reason() or (tr("No cabe en este disco.") if over else "")

    # --- acciones ---
    def _check(self, then) -> None:
        """Si algo no se puede leer lo enseña y pregunta antes de seguir."""
        bad = [p for e in self.entries for p in ((e.source,) if e.missing else e.unreadable)]
        links = sum(e.links for e in self.entries)
        if not bad:
            if links:
                self.win.toast(tr("{n} enlaces simbólicos se guardan como enlaces, sin su contenido.", n=links))
            then()
            return
        listed = "\n".join(bad[:MAX_LISTED]) + (f"\n… (+{len(bad) - MAX_LISTED})" if len(bad) > MAX_LISTED else "")
        ask(self.win, tr("Hay archivos que no se grabarán"), tr("No existen o no tienes permiso para leerlos:"),
            tr("Seguir sin ellos"), then, danger=True, extra=label(listed, "small mono", wrap=True, selectable=True))

    def _present(self) -> list[Entry]:
        return [e for e in self.entries if not e.missing]

    def _stage(self, items, label_text: str, title: str, prompt="") -> Stage:
        style, speed, verify = self.format, self.panel.speed.value, self.win.cfg["verify"]
        blocks = sum(p.blocks for p in items) + project.FIXED_BLOCKS
        return Stage(title, lambda drive, report: DataJob(drive, config.WORK, items, label_text, style=style,
                                                          speed=speed, verify=verify, on_status=report),
                     prompt=prompt, blocks=round(blocks))

    def burn(self) -> None:
        """Graba la lista en el disco puesto."""
        stage = self._stage(project.pieces(self._present()), self.name.get_text(), tr("Disco grabado"))
        self._check(lambda: self.confirm_erase(lambda: self.win.run([stage])))

    def split(self) -> None:
        """Calcula el reparto en varios discos y lo enseña antes de grabar."""
        if not self.drive:
            return
        capacity, entries = self.drive.blocks, self._present()

        def done(plans, error) -> None:
            if isinstance(error, ValueError):
                self.win.toast(tr("«{name}» es más grande que un disco y no se puede repartir.",
                                  name=Path(str(error)).name))
            elif error:
                self.win.toast(str(error))
            else:
                self._offer_split(plans)
        in_thread(lambda: project.split(entries, capacity), done)

    def _offer_split(self, plans) -> None:
        name, count = self.name.get_text(), len(plans)
        stages = [self._stage(plan.pieces, f"{volume_name(name)[:28]} {n}", tr("Discos grabados"),
                              tr("Mete el disco {n} de {total}", n=n, total=count) if n > 1 else "")
                  for n, plan in enumerate(plans, 1)]
        listed = "\n".join(tr("Disco {n}: {size}", n=n, size=size(p.blocks * BLOCK)) for n, p in enumerate(plans, 1))
        body = tr("Harán falta {n} discos como este. Las carpetas solo se separan si no caben enteras. "
                  "Te pediré cada disco cuando toque.", n=number(count, 0))
        ask(self.win, tr("Repartir en {n} discos", n=count), body, tr("Grabar el primero"),
            lambda: self._check(lambda: self.confirm_erase(lambda: self.win.run(stages))),
            extra=label(listed, "mono", xalign=0.5))

    def save_image(self) -> None:
        """Crea un archivo .iso con la lista."""
        items, name, style = project.pieces(self._present()), self.name.get_text(), self.format

        def chosen(paths: list[str]) -> None:
            stage = Stage(tr("Imagen guardada"), lambda _drive, report: SaveImageJob(
                config.WORK, items, name, paths[0], style=style, on_status=report), needs_disc=False,
                          blocks=self.blocks)
            self._check(lambda: self.win.run([stage]))
        choose_target(self.win, tr("Guardar como imagen ISO"), f"{volume_name(name).replace('/', '-')}.iso", chosen)

    def stop(self) -> None:
        """Al cerrar la ventana deja de medir."""
        self.closed = True
