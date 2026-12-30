"""Sección «Música»: ordenar canciones y grabar un CD que suene en cualquier reproductor."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from gi.repository import Gtk

from . import config
from .discs import AUDIO_BLOCK, BLOCKS_PER_SECOND, CD
from .engine import ENVIRONMENT, AudioJob, Song, audio_blocks
from .i18n import clock, tr
from .page import BurnPanel, Page, refill
from .runner import Stage
from .widgets import (
    button,
    choose_files,
    choose_folders,
    column,
    drop_area,
    icon_button,
    in_thread,
    label,
    option,
    row,
    short,
)

SUFFIXES = ("flac", "mp3", "ogg", "opus", "wav", "m4a", "aac", "wma", "aiff", "aif", "ape", "wv", "oga")
MAX_TRACKS = 99                               # límite de la norma del CD de música
STANDARD_BLOCKS = 359_849                     # CD de 80 minutos, si no hay disco puesto


def read_song(path: str) -> Song | None:
    """Lee la duración, el título y el artista. Devuelve None si no es un archivo de sonido."""
    try:
        answer = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                 "stream=codec_name,duration:stream_tags=title,artist:format=duration:"
                                 "format_tags=title,artist", "-of", "json", "file:" + path], capture_output=True,
                                env=ENVIRONMENT, timeout=30, check=False)
        data = json.loads(answer.stdout or b"{}")
        stream = data["streams"][0]
        whole = data.get("format", {})
        seconds = float(stream.get("duration") or whole.get("duration") or 0)
    except (OSError, ValueError, LookupError, subprocess.TimeoutExpired):
        return None
    if seconds <= 0:
        return None
    tags = {k.lower(): str(v) for part in (stream, whole) for k, v in part.get("tags", {}).items()}
    return Song(path, tags.get("title") or Path(path).stem, tags.get("artist", ""), seconds,
                str(stream.get("codec_name", "")).upper().split("_")[0])


def expand(paths: list[str]) -> list[str]:
    """De las carpetas saca las canciones que tengan dentro, por orden de nombre."""
    found: list[str] = []
    for path in map(Path, paths):
        if path.is_dir():
            found += sorted(str(f) for f in path.rglob("*") if f.suffix.lower().lstrip(".") in SUFFIXES)
        else:
            found.append(str(path))
    return found


class MusicPage(Page):
    """Lista de canciones, con su orden, y el botón de grabar."""

    def __init__(self, win):
        super().__init__(win)
        self.songs: list[Song] = []
        self.reading = 0
        tools = row(label(tr("Canciones"), "h2", hexpand=True),
                    button(tr("Archivos"), "plus", on_click=lambda: choose_files(
                        self.win, tr("Añadir canciones"), self.add, SUFFIXES)),
                    button(tr("Carpeta"), "plus", on_click=lambda: choose_folders(
                        self.win, tr("Añadir carpetas"), self.add)))
        self.album = Gtk.Entry(hexpand=True, max_length=80, placeholder_text=tr("Opcional"))
        self.rows = column()
        hint = label(tr("Arrastra aquí canciones: FLAC, MP3, OGG, WAV, M4A y más"), "drop", xalign=0.5, wrap=True,
                     vexpand=True, valign=Gtk.Align.END)
        left = column(tools, option(tr("Título del CD"), self.album), self.rows, hint, spacing=10, css="panel",
                      hexpand=True)
        drop_area(left, self.add)
        self.total, self.room = label("", "mono figure", xalign=0.5), label("", "small dim", xalign=0.5, wrap=True)
        self.bar = Gtk.ProgressBar(css_classes=["bar"])
        self.titles = Gtk.Switch(active=win.cfg["cdtext"])
        self.titles.connect("notify::active", lambda s, _p: win.set_option("cdtext", s.get_active()))
        self.panel = BurnPanel(win, tr("Grabar CD de música"), self.burn, verify=False)
        right = column(label(tr("CD de música"), "h2"),
                       label(tr("Suena en cualquier reproductor, también en el del coche. Las canciones se convierten "
                                "solas; tus archivos no cambian."), "small dim", wrap=True, max_width_chars=34),
                       self.total, self.room, self.bar, option(tr("Incluir títulos (CD-TEXT)"), self.titles),
                       self.panel, spacing=10, css="panel", width_request=320, hexpand=False)
        self.sides = row(left, right, spacing=14)
        self.body.append(self.sides)
        self.refresh()

    def set_layout(self, narrow: bool, low: bool) -> None:  # noqa: ARG002
        """En ventanas estrechas las opciones van debajo."""
        self.sides.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)

    def add(self, paths: list[str]) -> None:
        """Lee y añade canciones; dice cuáles no son de sonido."""
        if not self.win.works("music"):
            self.win.toast(tr("Falta ffmpeg para leer la música. Mira en Requisitos."))
            return
        self.reading += 1
        self.refresh()

        def done(found, error) -> None:
            self.reading -= 1
            songs = [s for s in found or [] if s]
            bad = len(found or []) - len(songs)
            if error or bad or not songs:
                self.win.toast(str(error) if error else tr("{n} archivos no son de música.", n=bad))
            self.songs = (self.songs + songs)[:MAX_TRACKS]
            self.refresh()
        in_thread(lambda: [read_song(p) for p in expand(paths)], done)

    def move(self, index: int, step: int) -> None:
        """Sube o baja una canción."""
        other = index + step
        if 0 <= other < len(self.songs):
            self.songs[index], self.songs[other] = self.songs[other], self.songs[index]
            self.refresh()

    def remove(self, index: int) -> None:
        """Quita una canción de la lista."""
        del self.songs[index]
        self.refresh()

    def _row(self, index: int, song: Song) -> Gtk.Box:
        text = column(short(song.title, "strong", tooltip_text=song.path),
                      short(" · ".join(filter(None, (song.artist, song.format))), "small dim"), hexpand=True)
        up = icon_button("up", tr("Subir {name}", name=song.title), lambda: self.move(index, -1))
        down = icon_button("down", tr("Bajar {name}", name=song.title), lambda: self.move(index, 1))
        up.set_sensitive(index > 0)
        down.set_sensitive(index < len(self.songs) - 1)
        return row(label(str(index + 1), "mono dim", width_chars=2), text, label(clock(song.seconds), "mono"),
                   row(up, down, icon_button("close", tr("Quitar {name}", name=song.title),
                                             lambda: self.remove(index)), spacing=0), spacing=12, css="file-row")

    @property
    def blocks(self) -> int:
        """Bloques de CD que ocupan todas las canciones."""
        return sum(audio_blocks(s.seconds) for s in self.songs)

    def refresh(self) -> None:
        """Actualiza la lista y el tiempo total."""
        rows = [self._row(i, s) for i, s in enumerate(self.songs)]
        if self.reading:
            rows.append(row(Gtk.Spinner(spinning=True), label(tr("Leyendo canciones…"), "dim"), css="file-row"))
        refill(self.rows, rows)
        drive = self.drive
        room = drive.blocks if drive and drive.ready and drive.kind.family == CD else STANDARD_BLOCKS
        over = self.blocks > room
        self.total.set_label(clock(self.blocks / BLOCKS_PER_SECOND))
        self.room.set_label(tr("Sobran {n} minutos", n=clock((self.blocks - room) / BLOCKS_PER_SECOND)) if over else
                            tr("de {n} minutos", n=clock(room / BLOCKS_PER_SECOND)))
        self.bar.set_fraction(min(1.0, self.blocks / room))
        self.bar.set_css_classes(["bar", *(["caution"] if over else [])])
        self.panel.set_state(self.blocks * AUDIO_BLOCK, self._reason(over))

    def _reason(self, over: bool) -> str:
        """Por qué no se puede grabar todavía; vacío si se puede."""
        if not self.win.works("music"):
            return tr("Falta ffmpeg para leer la música. Mira en Requisitos.")
        if self.reading:
            return tr("Leyendo canciones…")
        if not self.songs:
            return tr("Añade canciones para empezar.")
        return self.blank_reason(CD) or (tr("No cabe en este disco.") if over else "")

    def burn(self) -> None:
        """Graba el CD."""
        songs, album, titles, speed = list(self.songs), self.album.get_text(), self.win.cfg["cdtext"], \
            self.panel.speed.value
        stage = Stage(tr("CD de música grabado"), lambda drive, report: AudioJob(
            drive, config.WORK, songs, album, titles=titles, speed=speed, on_status=report), blocks=self.blocks)
        self.confirm_erase(lambda: self.win.run([stage]))
