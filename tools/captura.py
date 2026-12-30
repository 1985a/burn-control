#!/usr/bin/env python3
"""Capturas PNG de cada pantalla con un equipo simulado: python3 tools/captura.py CARPETA [es|en] [ancho] [alto]

La grabadora, los archivos y los discos son inventados: no toca la grabadora real ni los datos del usuario.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

DATA = tempfile.TemporaryDirectory(prefix="burn-control-demo-")
for name in ("DATA", "CONFIG", "STATE", "CACHE"):   # antes de importar la aplicación
    os.environ[f"XDG_{name}_HOME"] = DATA.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Gio, GLib, Gtk

from burncontrol import app, drives, engine, i18n, project, requirements
from burncontrol.discs import Drive

GB = 10 ** 9
DISC = Path(DATA.name) / "disco.img"


class Machine:
    """El equipo inventado: una grabadora cuyo disco es un archivo."""

    def __init__(self):
        self.ejected = 0
        self.insert("optical_bd_r", 48_878_592)

    def insert(self, media: str, blocks=0, **kw):
        DISC.write_bytes(b"")
        self.drive = Drive(f"stdio:{DISC}", "Demo BD-100", "1.00", media, blank=kw.pop("blank", bool(media)), path="/demo", **kw)
        self.blocks = blocks

    def list_drives(self):
        return [self.drive]

    def inspect(self, drive):
        return replace(drive, capacity=self.blocks, speeds=((17_980, "4"), (8_990, "2")))

    def eject(self, _drive):
        self.ejected += 1


def simulate(machine: Machine) -> None:
    """Cambia la grabadora real por la inventada."""
    drives.list_drives, drives.inspect = machine.list_drives, machine.inspect
    drives.eject, drives.release = machine.eject, lambda _drive: None
    drives.Watcher = lambda _on_change: type("Quiet", (), {"stop": lambda _self: None})()
    real = requirements.check_all
    requirements.check_all = lambda _d, _e, folder: [*real([], "x", folder)[:-1],
                                                     requirements.Need("Grabadora conectada", "Demo BD-100", "access", True)]


def demo_entries(english: bool, big=False) -> list[project.Entry]:
    names = (("Photos 2019-2026", 12480, 61.4), ("Family videos", 214, 25.9), ("Documents", 3902, 3.1), ("Laptop backup", 48115, 13.7)) \
        if english else (("Fotos 2019-2026", 12480, 61.4), ("Vídeos de familia", 214, 25.9), ("Documentos", 3902, 3.1), ("Copia del portátil", 48115, 13.7))
    return [project.Entry(f"/home/demo/{n}", n, True, files, 40, int(gb * GB), gb * GB / 2048 + files * 1.7) for n, files, gb in names[:4 if big else 3]]


class Shots(app.App):
    """Recorre las pantallas y guarda cada una."""

    def __init__(self, out: str, language="es", width=1180, height=800):
        self.english = language == "en"
        os.environ["BURN_CONTROL_LANG"] = language
        super().__init__()
        self.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.out, self.width, self.height, self.failed = Path(out), int(width), int(height), ""
        self.out.mkdir(parents=True, exist_ok=True)

    def do_activate(self):
        i18n.setup("auto")
        self.machine = Machine()
        simulate(self.machine)
        self.win = app.MainWindow(self)
        self.win.set_default_size(self.width, self.height)
        self.win.present()
        song = engine.Song
        self.win.music.songs = [song("/a.flac", "Demo 1", "Demo", 252, "FLAC"), song("/b.mp3", "Demo 2", "Demo", 228, "MP3"), song("/c.ogg", "Demo 3", "Demo", 331, "VORBIS")]
        self.todo = [("datos", self.data), ("no-cabe", self.over), ("musica", lambda: self.win.go("music")), ("imagen", lambda: self.win.go("image")),
                     ("copiar", lambda: self.win.go("copy")), ("borrar", lambda: self.win.go("erase")), ("requisitos", lambda: self.win.go("needs")),
                     ("grabando", self.burning), ("terminado", self.finished), ("falta", self.missing)]
        GLib.timeout_add(1500, self._next)

    def data(self, big=False):
        self.win.go("data")
        self.win.data.name.set_text("Family backup 2026" if self.english else "Copia familiar 2026")
        self.win.data.entries = demo_entries(self.english, big)
        self.win.data.refresh()

    def over(self):
        self.data(big=True)

    def burning(self):
        self.data()
        view = self.win.runner
        view.stages = [self.win.data._stage(project.pieces(self.win.data.entries), "x", i18n.tr("Disco grabado"))]
        view.job, view.running = view.stages[0].make(self.win.drive, lambda _s: None), True
        self.win.content.set_visible_child_name("burn")
        view._draw_start()
        view.latest = engine.Status("write", 0.38, int(34.4 * GB), int(90.5 * GB), 8.99e6, 6240, 98)
        view._draw_status()

    def finished(self):
        self.win.runner.running = False
        self.win.runner.disc.spin(False)
        self.win.runner._draw_end(None)

    def missing(self):
        self.win.show_pages()
        self.win.needs = [replace(n, ok=False) if n.package == "ffmpeg" else n for n in self.win.needs]
        self.win._show_missing([n for n in self.win.needs if not n.ok])

    def _next(self):
        if not self.todo:
            self.quit()
            return False
        self.todo[0][1]()
        GLib.timeout_add(700, self._shot)
        return False

    def _shot(self):
        w, h = self.win.get_width(), self.win.get_height()
        snap = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(self.win).snapshot(snap, w, h)
        texture = self.win.get_renderer().render_texture(snap.to_node(), None)
        texture.save_to_png(str(self.out / f"{self.todo.pop(0)[0]}.png"))
        return self._next()


if __name__ == "__main__":
    time.tzset()
    sys.exit(Shots(*sys.argv[1:]).run(None))
