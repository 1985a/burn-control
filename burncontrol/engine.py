"""El motor: prepara los datos, los manda a la grabadora y comprueba el resultado. No sabe nada de ventanas.

La grabación la hace `cdrskin` (libburn) y el contenido del disco lo prepara `mkisofs`. Los datos van de uno a otro
pasando por aquí, sin archivo intermedio, y al pasar se anota su huella para comparar después con lo que lee el disco.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from .discs import AUDIO_BLOCK, BLOCK, BLOCKS_PER_SECOND, CD, Drive
from .i18n import tr
from .project import CancelledError, Piece, path_list
from .sectors import BLOCKS_AT_ONCE, Reader, ReadError

CHUNK = 1 << 20                               # los datos se mueven de 1 en 1 MiB…
GROUP = 64                                    # …y se anota una huella cada 64 MiB
FIFO_MB = 64                                  # memoria de reserva para que la grabadora nunca espere datos
SPACE_MARGIN = 200_000_000                    # espacio libre que siempre se deja en el disco duro
PREPARE, ERASE, READ, WRITE, CLOSE, VERIFY = "prepare", "erase", "read", "write", "close", "verify"
STEP_NAMES = {PREPARE: "Preparar", ERASE: "Borrar", READ: "Leer el original", WRITE: "Grabar",
              CLOSE: "Cerrar el disco", VERIFY: "Comprobar"}
# mkisofs y cdrskin escriben en el idioma del sistema si pueden: así sus mensajes son siempre los mismos.
ENVIRONMENT = {**os.environ, "LC_ALL": "C.UTF-8"}
WRITTEN = re.compile(r"Track (\d+):\s+(\d+) of\s+(\d+) MB written(?:.*?\[buf\s+(\d+)%\])?")
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?%\s+done")
CDRDAO = re.compile(r"Wrote (\d+) of (\d+) MB")
PROBLEM = re.compile(r"(?:FATAL|SORRY|FAILURE|ERROR)\s*:\s*(.+)", re.IGNORECASE)


class BurnError(Exception):
    """Algo salió mal. El texto ya se puede enseñar; `detail` es lo que dijo el programa que falló."""

    def __init__(self, message: str, detail=""):
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True)
class Status:
    """Cómo va el trabajo, para que la ventana lo enseñe."""

    step: str
    fraction: float | None = 0.0              # None: en marcha, sin saber cuánto queda
    done: int = 0                             # bytes
    total: int = 0
    speed: float = 0.0                        # bytes por segundo
    left: float | None = None                 # segundos que faltan de este paso
    buffer: int | None = None                 # memoria interna de la grabadora, en %


class Pace:
    """Calcula la velocidad y el tiempo que falta mirando los últimos segundos."""

    def __init__(self, window=20.0):
        self.window, self.points = window, deque([(time.monotonic(), 0)])

    def update(self, done: int, total: int) -> tuple[float, float | None]:
        """Anota lo hecho hasta ahora; devuelve bytes por segundo y segundos que faltan."""
        now = time.monotonic()
        self.points.append((now, done))
        while len(self.points) > 2 and now - self.points[0][0] > self.window:
            self.points.popleft()
        (start, before) = self.points[0]
        speed = (done - before) / (now - start) if now > start else 0.0
        return speed, (total - done) / speed if speed > 0 and now - start > 2 else None


class Tools:
    """Lanza los programas de apoyo, guarda lo que dicen y permite pararlos."""

    def __init__(self, report: Callable[[Status], None]):
        self.report = report
        self.log: list[str] = []
        self.running: list[subprocess.Popen] = []
        self.lock = threading.Lock()
        self.stopping = threading.Event()

    def note(self, line: str) -> None:
        """Añade una línea al informe."""
        self.log.append(line)

    def check_cancel(self) -> None:
        """Se detiene aquí si el usuario lo pidió."""
        if self.stopping.is_set():
            raise CancelledError

    def cancel(self) -> None:
        """Pide parar. A cdrskin se le deja terminar bien: matarlo dejaría la grabadora bloqueada."""
        self.stopping.set()
        with self.lock:
            for process in self.running:
                with contextlib.suppress(OSError):
                    process.send_signal(signal.SIGTERM)

    @contextlib.contextmanager
    def start(self, args: list[str], **kw):
        """Abre un programa y lo recoge al acabar, pase lo que pase."""
        self.check_cancel()
        self.note("$ " + " ".join(args))
        try:
            process: subprocess.Popen[bytes] = subprocess.Popen(args, env=ENVIRONMENT, **kw)
        except OSError as e:
            raise BurnError(tr("No se puede ejecutar {name}.", name=args[0]), str(e)) from e
        with self.lock:
            self.running.append(process)
        if self.stopping.is_set():            # se canceló justo mientras arrancaba
            process.send_signal(signal.SIGTERM)
        try:
            yield process
        except BaseException:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            raise
        finally:
            if process.stdin:
                with contextlib.suppress(OSError):
                    process.stdin.close()
            process.wait()
            for stream in (process.stdout, process.stderr):
                if stream:
                    stream.close()
            with self.lock:
                self.running.remove(process)

    def lines(self, stream: IO[bytes], on_line: Callable[[str], bool] | None = None) -> list[str]:
        """Lee lo que dice un programa. `on_line` devuelve True si la línea es solo progreso y no va al informe."""
        said, rest = [], b""
        while data := os.read(stream.fileno(), 65536):
            *whole, rest = re.split(rb"[\r\n\b]+", rest + data)
            for raw in whole:
                text = raw.decode(errors="replace").strip()
                if text and not (on_line and on_line(text)):
                    said.append(text)
                    self.note(text)
        if text := rest.decode(errors="replace").strip():
            said.append(text)
            self.note(text)
        return said

    def run(self, args: list[str], on_line: Callable[[str], bool] | None = None, **kw) -> tuple[int, list[str]]:
        """Ejecuta un programa hasta el final; devuelve su resultado y lo que dijo."""
        with self.start(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        **kw) as process:
            said = self.lines(process.stdout, on_line) if process.stdout else []
        self.check_cancel()
        return process.returncode, said


def problem(said: list[str]) -> str:
    """La frase más útil de todo lo que dijo un programa al fallar."""
    found = [m.group(1) for line in said if (m := PROBLEM.search(line))]
    return found[0] if found else (said[-1] if said else "")


def burner(drive: Drive, *extra: str) -> list[str]:
    """Orden para la grabadora con lo que siempre hace falta."""
    simulated = ["--allow_emulated_drives"] if drive.device.startswith("stdio:") else []
    return ["cdrskin", "--no_rc", "-v", *simulated, f"dev={drive.device}", *extra]


# --- de dónde salen los datos -------------------------------------------------------------------------------------

class TreeSource:
    """Archivos y carpetas del equipo, convertidos en el contenido de un disco por mkisofs."""

    def __init__(self, tools: Tools, items: list[Piece], label: str, style: str, folder: Path):
        self.tools, self.style = tools, style
        self.list = folder / "lista.txt"
        try:
            self.list.write_text(path_list(items), encoding="utf-8", errors="surrogateescape")
        except ValueError as e:
            raise BurnError(tr("Este nombre tiene un salto de línea y no se puede grabar: {name}",
                               name=repr(str(e)))) from e
        self.label = volume_name(label)
        self.args: list[str] = []
        self.blocks = self._measure()
        self.warnings: list[str] = []

    def _options(self, joliet: bool) -> list[str]:
        """Formato del disco. «universal» lo lee cualquier equipo; «video» es para reproductores de DVD."""
        names = ["-J", "-joliet-long"] if joliet else []
        formats = {"universal": ["-udf", *names], "iso": names, "video": ["-dvd-video"]}[self.style]
        return ["mkisofs", "-quiet", "-r", "-D", "-iso-level", "3", "-no-cache-inodes", *formats, "-V", self.label,
                "-graft-points", "-path-list", str(self.list)]

    def _measure(self) -> int:
        """Pregunta a mkisofs el tamaño exacto. Si los nombres son demasiado largos para Joliet, va sin él."""
        for joliet in (True, False):
            self.args = self._options(joliet)
            code, said = self.tools.run([self.args[0], "-print-size", *self.args[1:]])
            sizes = [line for line in said if line.isdigit()]
            if code == 0 and sizes:
                return int(sizes[-1])
            if not any("Joliet" in line for line in said):
                break
        if self.style == "video":
            raise BurnError(tr("No es un DVD de vídeo: hace falta una carpeta VIDEO_TS con sus archivos IFO y VOB."),
                            problem(said))
        raise BurnError(tr("No se pudieron preparar los archivos."), problem(said))

    @contextlib.contextmanager
    def open(self):
        """Empieza a producir el contenido; al terminar comprueba que no faltó nada."""
        with self.tools.start(self.args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            said: list[str] = []
            listener = threading.Thread(target=lambda: said.extend(self.tools.lines(process.stderr)), daemon=True)
            listener.start()
            yield process.stdout
            leftover = process.stdout.read(1)
            process.wait()
            listener.join()
        if process.returncode or leftover:
            raise BurnError(tr("Los archivos cambiaron o dejaron de poder leerse durante la grabación."), problem(said))
        self.warnings = [s for s in said if re.search(r"shrunk|grew|cannot read|input/output", s, re.IGNORECASE)]


class FileSource:
    """Una imagen de disco ya hecha (.iso o .img)."""

    def __init__(self, path: str):
        self.path, self.warnings = path, list[str]()
        try:
            size = Path(path).stat().st_size
        except OSError as e:
            raise BurnError(tr("No se puede leer la imagen."), str(e)) from e
        if not size:
            raise BurnError(tr("La imagen está vacía."))
        self.blocks = -(-size // BLOCK)

    @contextlib.contextmanager
    def open(self):
        """Abre la imagen."""
        try:
            with open(self.path, "rb") as image:   # noqa: PTH123 — se usa como una tubería
                yield image
        except OSError as e:
            raise BurnError(tr("No se puede leer la imagen."), str(e)) from e


Source = TreeSource | FileSource


def volume_name(label: str) -> str:
    """Nombre del disco: como mucho 32 bytes, sin partir una letra acentuada."""
    clean = "".join(c for c in label if c.isprintable()).strip() or "DISCO"
    return clean.encode()[:32].decode(errors="ignore")


def feed(source: Source, tools: Tools, write: Callable[[bytes], Any], on_bytes: Callable[[int], None]) -> list[bytes]:
    """Pasa los datos de `source` a `write` y devuelve las huellas de lo que pasó."""
    total, sent, prints, current = source.blocks * BLOCK, 0, [], hashlib.sha256()
    with source.open() as stream:
        while sent < total:
            tools.check_cancel()
            data = stream.read(min(CHUNK, total - sent))
            if not data:
                missing = total - sent
                if not isinstance(source, FileSource) or missing >= BLOCK:
                    raise BurnError(tr("Los archivos cambiaron o dejaron de poder leerse durante la grabación."))
                data = bytes(missing)         # la imagen no acaba en un bloque justo: se completa con ceros
            write(data)
            for part, ends in _groups(data, sent):
                current.update(part)
                if ends:
                    prints.append(current.digest())
                    current = hashlib.sha256()
            sent += len(data)
            on_bytes(sent)
    if sent % (GROUP * CHUNK):
        prints.append(current.digest())
    return prints


def _groups(data: bytes, start: int) -> Iterable[tuple[bytes, bool]]:
    """Parte los datos donde termina cada grupo de huella, da igual de qué tamaño lleguen."""
    limit = GROUP * CHUNK
    while data:
        room = limit - start % limit
        yield data[:room], len(data) >= room
        start, data = start + min(room, len(data)), data[room:]


# --- trabajos -----------------------------------------------------------------------------------------------------

class Job:
    """Un trabajo completo. Cada tipo dice sus pasos en `steps` y los hace en `work`."""

    steps: tuple[str, ...] = ()

    def __init__(self, drive: Drive | None, work_folder: Path, on_status: Callable[[Status], None] = lambda _: None):
        self.target = drive
        self.parent = work_folder
        self.tools = Tools(on_status)
        self.folder = work_folder             # se cambia por una carpeta propia al empezar
        self.warnings: list[str] = []
        self.started = 0.0

    @property
    def drive(self) -> Drive:
        """La grabadora de este trabajo."""
        if self.target is None:
            raise BurnError(tr("No hay ninguna grabadora conectada."))
        return self.target

    def work(self) -> None:
        """Lo que hace el trabajo."""
        raise NotImplementedError

    def run(self) -> None:
        """Hace el trabajo con una carpeta temporal que se borra al terminar, vaya bien o mal."""
        self.started = time.monotonic()
        self.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="trabajo-", dir=self.parent) as folder:
            self.folder = Path(folder)
            try:
                self.work()
            except (OSError, ValueError) as e:
                self.tools.check_cancel()     # al cancelar se rompen tuberías: no es un error
                raise BurnError(tr("Ocurrió un error inesperado."), str(e)) from e
            except BurnError:
                self.tools.check_cancel()
                raise

    def cancel(self) -> None:
        """Pide parar el trabajo."""
        self.tools.cancel()

    def status(self, step: str, fraction: float | None = None, **kw) -> None:
        """Cuenta cómo va."""
        self.tools.report(Status(step, fraction, **kw))

    def need_space(self, amount: int) -> None:
        """Comprueba que hay sitio en el disco duro para un archivo temporal."""
        free = shutil.disk_usage(self.parent).free
        if free < amount + SPACE_MARGIN:
            raise BurnError(tr("Hacen falta {need} libres en {folder} y solo hay {free}.",
                               need=f"{(amount + SPACE_MARGIN) / 1e9:.1f} GB", folder=self.parent,
                               free=f"{free / 1e9:.1f} GB"))

    # --- pasos que comparten varios trabajos ---
    def prepare_disc(self) -> int:
        """Deja el disco listo (borrando si es regrabable) y devuelve cuántos bloques admite."""
        kind = self.drive.kind
        if kind.rewritable:
            self.status(ERASE)
            code, said = self.tools.run(burner(self.drive, "blank=as_needed"), self._erase_progress)
            if code:
                raise BurnError(tr("No se pudo borrar el disco."), problem(said))
        code, said = self.tools.run(burner(self.drive, "--tell_media_space"))
        sizes = [int(line) for line in said if line.isdigit()]
        if code or not sizes or not sizes[-1]:
            raise BurnError(tr("El disco no se puede grabar."), problem(said))
        return sizes[-1]

    def check_fits(self, needed: int, room: int) -> None:
        """No se empieza una grabación que no va a caber."""
        if needed > room:
            raise BurnError(tr("No cabe: sobran {n} MB.", n=-(-(needed - room) * BLOCK // 1_000_000)))

    def _erase_progress(self, line: str) -> bool:
        found = PERCENT.search(line)
        if found:
            self.status(ERASE, min(1.0, float(found.group(1)) / 100))
        return bool(found)

    def write_progress(self, sizes: list[int]) -> Callable[[str], bool]:
        """Crea el lector del avance de cdrskin. `sizes` son los bytes de cada pista."""
        total, pace, last = sum(sizes), Pace(), [0.0]

        def on_line(line: str) -> bool:
            found = WRITTEN.search(line)
            if not found:
                if "Writing  time" in line or "Total bytes read/written" in line:
                    self.status(CLOSE)
                return False
            track, part, whole = int(found.group(1)), int(found.group(2)), int(found.group(3))
            if time.monotonic() - last[0] < 0.4:
                return True
            last[0] = time.monotonic()
            before = sum(sizes[:track - 1])
            now = sizes[min(track, len(sizes)) - 1]
            done = min(total, before + round(now * part / max(1, whole)))
            speed, left = pace.update(done, total)
            self.status(WRITE if done < total else CLOSE, done / total if done < total else None, done=done,
                        total=total, speed=speed, left=left,
                        buffer=int(found.group(4)) if found.group(4) else None)
            return True
        return on_line

    def write_data(self, source: Source, speed="") -> list[bytes]:
        """Graba los datos y devuelve sus huellas."""
        size = source.blocks * BLOCK
        self.status(WRITE, 0.0, total=size)
        args = burner(self.drive, "gracetime=0", "driveropts=burnfree", "--pacifier_with_newline",
                      f"fs={FIFO_MB}m", *([f"speed={speed}"] if speed else []), "-sao", f"tsize={source.blocks}s", "-")
        said: list[str] = []
        with self.tools.start(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            listener = threading.Thread(target=lambda: said.extend(
                self.tools.lines(process.stdout, self.write_progress([size]))), daemon=True)
            listener.start()
            try:
                prints = feed(source, self.tools, process.stdin.write, lambda _: None)
                process.stdin.close()
            except BrokenPipeError:           # cdrskin se fue antes de tiempo: su mensaje dice por qué
                prints = []
            process.wait()
            listener.join()
        self.tools.check_cancel()
        if process.returncode or not prints:
            raise BurnError(tr("La grabadora no pudo terminar."), problem(said))
        self.warnings += source.warnings
        return prints

    def verify(self, blocks: int, prints: list[bytes]) -> None:
        """Lee el disco entero y compara sus huellas con las de los datos originales."""
        self.status(VERIFY, 0.0)
        pace, last = Pace(), 0.0
        total, lba, current, group = blocks * BLOCK, 0, hashlib.sha256(), GROUP * CHUNK // BLOCK
        found = []
        with self.reading(tr("El disco se grabó, pero no se puede leer entero.")), Reader(self.drive.device) as disc:
            disc.wait_ready()
            while lba < blocks:
                self.tools.check_cancel()
                count = min(BLOCKS_AT_ONCE, blocks - lba)
                current.update(disc.read(lba, count))
                lba += count
                if lba % group == 0 or lba == blocks:
                    found.append(current.digest())
                    current = hashlib.sha256()
                if time.monotonic() - last > 0.4:
                    last = time.monotonic()
                    speed, left = pace.update(lba * BLOCK, total)
                    self.status(VERIFY, lba / blocks, done=lba * BLOCK, total=total, speed=speed, left=left)
        if found != prints:
            wrong = sum(a != b for a, b in zip(found, prints, strict=False)) + abs(len(found) - len(prints))
            raise BurnError(tr("El disco no es igual que los originales. No te fíes de esta copia."),
                            tr("Zonas distintas: {n} de {total}, de 64 MB cada una.", n=wrong, total=len(prints)))
        self.tools.note(tr("Comprobado: {n} bloques idénticos a los originales.", n=blocks))

    @contextlib.contextmanager
    def reading(self, message: str):
        """Convierte los fallos de lectura en una explicación."""
        try:
            yield
        except ReadError as e:
            if e.protected:
                raise BurnError(tr("Este disco tiene protección anticopia y no se puede copiar."), str(e)) from e
            raise BurnError(message, str(e)) from e


class DataJob(Job):
    """Graba archivos y carpetas en un disco de datos."""

    def __init__(self, drive, work_folder, items: list[Piece], label: str, *, style="universal", speed="", verify=True,
                 on_status=lambda _: None):
        super().__init__(drive, work_folder, on_status)
        self.items, self.label, self.style, self.speed, self.checks = items, label, style, speed, verify
        self.steps = tuple(s for s in (PREPARE, ERASE, WRITE, CLOSE, VERIFY)
                           if (s != ERASE or drive.kind.rewritable) and (s != VERIFY or verify))

    def source(self) -> Source:
        """Lo que se va a grabar."""
        return TreeSource(self.tools, self.items, self.label, self.style, self.folder)

    def work(self) -> None:
        """Prepara, graba y comprueba."""
        self.status(PREPARE)
        source = self.source()
        self.check_fits(source.blocks, self.drive.blocks)   # antes de borrar nada
        self.check_fits(source.blocks, self.prepare_disc())
        prints = self.write_data(source, self.speed)
        self.status(CLOSE)
        if self.checks:
            self.verify(source.blocks, prints)


class ImageJob(DataJob):
    """Graba una imagen .iso o .img."""

    def __init__(self, drive, work_folder, image: str, **kw):
        super().__init__(drive, work_folder, [], "", **kw)
        self.image = image

    def source(self) -> Source:
        """La imagen elegida."""
        return FileSource(self.image)


class SaveImageJob(Job):
    """Guarda los archivos como imagen .iso, sin gastar un disco."""

    steps = (PREPARE, WRITE)

    def __init__(self, work_folder, items: list[Piece], label: str, target: str, *, style="universal",
                 on_status=lambda _: None):
        super().__init__(None, work_folder, on_status)
        self.items, self.label, self.style, self.output = items, label, style, Path(target)

    def work(self) -> None:
        """Escribe la imagen con otro nombre y solo al final le pone el bueno."""
        self.status(PREPARE)
        source = TreeSource(self.tools, self.items, self.label, self.style, self.folder)
        size, pace = source.blocks * BLOCK, Pace()
        free = shutil.disk_usage(self.output.parent).free
        if size > free:
            raise BurnError(tr("No hay sitio para la imagen en {folder}.", folder=self.output.parent))
        partial = self.output.with_name(self.output.name + ".parte")

        def progress(done: int) -> None:
            speed, left = pace.update(done, size)
            self.status(WRITE, done / size, done=done, total=size, speed=speed, left=left)
        try:
            with partial.open("wb") as out:
                feed(source, self.tools, out.write, progress)
            partial.replace(self.output)
        finally:
            partial.unlink(missing_ok=True)


@dataclass(frozen=True)
class Song:
    """Una canción de la lista."""

    path: str
    title: str
    artist: str
    seconds: float
    format: str = ""


def audio_blocks(seconds: float) -> int:
    """Bloques que ocupa una canción en un CD. La norma exige al menos 4 segundos."""
    return max(4 * BLOCKS_PER_SECOND, -(-round(seconds * 44_100) // 588))


def cd_text(songs: list[Song], album: str) -> str:
    """Los títulos que enseñan los reproductores, en el formato que lee cdrskin. Solo admite letras latinas."""
    def clean(text: str) -> str:
        return " ".join(text.encode("latin-1", "replace").decode("latin-1").split())[:120]
    artists = {s.artist for s in songs}
    lines = ["Text Code = 8859", "Language Code = English", f"Album Title = {clean(album) or 'CD'}",
             f"Artist Name = {clean(artists.pop() if len(artists) == 1 else '') or '-'}"]
    for number, song in enumerate(songs, 1):
        lines += [f"Track {number:02d} Title = {clean(song.title) or number}",
                  f"Track {number:02d} Artist = {clean(song.artist) or '-'}"]
    return "\n".join(lines) + "\n"


class AudioJob(Job):
    """Graba un CD de música a partir de canciones en cualquier formato."""

    def __init__(self, drive, work_folder, songs: list[Song], album="", *, titles=True, speed="",
                 on_status=lambda _: None):
        super().__init__(drive, work_folder, on_status)
        self.songs, self.album, self.titles, self.speed = songs, album, titles, speed
        self.steps = (PREPARE, *((ERASE,) if drive.kind.rewritable else ()), WRITE, CLOSE)

    def decode(self) -> list[Path]:
        """Convierte cada canción al sonido de un CD: 44 100 muestras por segundo, 16 bits, estéreo."""
        tracks = []
        for number, song in enumerate(self.songs, 1):
            self.status(PREPARE, (number - 1) / len(self.songs))
            track = self.folder / f"{number:02d}.cdr"
            code, said = self.tools.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror", "-i",
                                         "file:" + song.path, "-map", "0:a:0", "-ac", "2", "-ar", "44100", "-f",
                                         "s16be", str(track)])
            size = track.stat().st_size if track.exists() else 0
            if code or not size:
                raise BurnError(tr("No se pudo convertir «{name}».", name=Path(song.path).name), problem(said))
            blocks = max(4 * BLOCKS_PER_SECOND, -(-size // AUDIO_BLOCK))
            os.truncate(track, blocks * AUDIO_BLOCK)   # se rellena con silencio hasta un bloque justo
            tracks.append(track)
        return tracks

    def work(self) -> None:
        """Convierte, comprueba que cabe y graba."""
        self.need_space(sum(audio_blocks(s.seconds) for s in self.songs) * AUDIO_BLOCK)
        tracks = self.decode()
        sizes = [t.stat().st_size for t in tracks]
        needed, room = sum(sizes) // AUDIO_BLOCK, self.prepare_disc()
        if needed > room:
            raise BurnError(tr("No cabe: sobran {n} segundos de música.",
                               n=-(-(needed - room) // BLOCKS_PER_SECOND)))
        self.burn_tracks(tracks, sizes)

    def burn_tracks(self, tracks: list[Path], sizes: list[int]) -> None:
        """Graba las pistas; con los títulos si se pidieron."""
        text = []
        if self.titles:
            sheet = self.folder / "titulos.v07t"
            sheet.write_text(cd_text(self.songs, self.album), encoding="latin-1")
            text = [f"input_sheet_v07t={sheet}"]
        self.status(WRITE, 0.0, total=sum(sizes))
        code, said = self.tools.run(
            burner(self.drive, "gracetime=0", "driveropts=burnfree", "--pacifier_with_newline", "fs=16m",
                   *([f"speed={self.speed}"] if self.speed else []), *text, "-sao", "-audio", *map(str, tracks)),
            self.write_progress(sizes))
        if code:
            raise BurnError(tr("La grabadora no pudo terminar."), problem(said))


def needs_swap(sheet: Path) -> bool:
    """¿Hay que dar la vuelta a los bytes de la música? En las hojas .cue de tipo BINARY sí: cdrdao los espera al revés
    y, sin esto, el CD sonaría a ruido."""
    if sheet.suffix.lower() != ".cue":
        return False
    text = sheet.read_text(encoding="utf-8", errors="replace")
    return bool(re.search(r"^\s*FILE\s.*\sBINARY\s*$", text, re.IGNORECASE | re.MULTILINE))


class CueJob(Job):
    """Graba una imagen de CD con hoja .cue o .toc."""

    def __init__(self, drive, work_folder, sheet: str, *, speed="", on_status=lambda _: None):
        super().__init__(drive, work_folder, on_status)
        self.sheet, self.speed = Path(sheet), speed
        self.steps = (PREPARE, *((ERASE,) if drive.kind.rewritable else ()), WRITE)

    def _progress(self, line: str) -> bool:
        found = CDRDAO.search(line)
        if found:
            done, total = (int(n) << 20 for n in found.groups())
            self.status(WRITE, done / max(1, total), done=done, total=total)
        return bool(found)

    def work(self) -> None:
        """Prepara el disco y deja el resto a cdrdao, que conoce todos los tipos de pista."""
        self.status(PREPARE)
        code, said = self.tools.run(["cdrdao", "show-toc", self.sheet.name], cwd=self.sheet.parent)
        if code:
            raise BurnError(tr("La hoja del CD tiene errores o falta su archivo de datos."), problem(said))
        self.prepare_disc()
        self.status(WRITE)
        extra = ["--speed", str(round(float(self.speed)))] if self.speed else []
        extra += ["--swap"] if needs_swap(self.sheet) else []
        code, said = self.tools.run(["cdrdao", "write", "--device", self.drive.device, "-n", *extra, self.sheet.name],
                                    self._progress, cwd=self.sheet.parent)
        if code:
            raise BurnError(tr("La grabadora no pudo terminar."), problem(said))


class ReadDiscJob(Job):
    """Lee un disco y lo guarda en el equipo: `disco.iso`, o `disco.toc` + `disco.bin` si es un CD de música."""

    steps = (PREPARE, READ)

    def __init__(self, drive, work_folder, target: Path, *, audio=False, on_status=lambda _: None):
        super().__init__(drive, work_folder, on_status)
        self.output, self.audio = target, audio

    def work(self) -> None:
        """Elige la forma de leer según el disco."""
        self.status(PREPARE)
        self.output.parent.mkdir(parents=True, exist_ok=True)
        if self.audio:
            self._read_audio()
        else:
            self._read_data()

    def _read_audio(self) -> None:
        self.need_space(850_000_000)
        self.status(READ)
        toc = self.output.with_suffix(".toc")
        code, said = self.tools.run(["cdrdao", "read-cd", "--device", self.drive.device, "--datafile",
                                     toc.with_suffix(".bin").name, toc.name], cwd=self.output.parent)
        if code or not toc.exists():
            raise BurnError(tr("No se pudo leer el disco entero."), problem(said))

    def _read_data(self) -> None:
        pace, last, lba = Pace(), 0.0, 0
        partial = self.output.with_name(self.output.name + ".parte")
        try:
            with self.reading(tr("No se pudo leer el disco entero.")), Reader(self.drive.device) as disc:
                disc.wait_ready()
                blocks = disc.blocks()
                self.need_space(blocks * BLOCK)
                with partial.open("wb") as out:
                    while lba < blocks:
                        self.tools.check_cancel()
                        count = min(BLOCKS_AT_ONCE, blocks - lba)
                        try:
                            data = disc.read(lba, count)
                        except ReadError:
                            if not self._only_the_end(disc, lba, blocks, out):
                                raise
                            break
                        out.write(data)
                        lba += count
                        if time.monotonic() - last > 0.4:
                            last = time.monotonic()
                            speed, left = pace.update(lba * BLOCK, blocks * BLOCK)
                            self.status(READ, lba / blocks, done=lba * BLOCK, total=blocks * BLOCK, speed=speed,
                                        left=left)
            partial.replace(self.output)
        finally:
            partial.unlink(missing_ok=True)

    def _only_the_end(self, disc: Reader, lba: int, blocks: int, out: IO[bytes]) -> bool:
        """Muchos CD terminan en 2 bloques vacíos que ninguna grabadora puede leer: no son un error."""
        if self.drive.kind.family != CD or blocks - lba > BLOCKS_AT_ONCE:
            return False
        for number in range(lba, blocks):
            try:
                out.write(disc.read(number, 1))
            except ReadError:
                return blocks - number <= 2
        return True


class EraseJob(Job):
    """Borra un disco regrabable. Rápido: queda vacío. Completo: además se borra todo el contenido."""

    steps = (ERASE,)

    def __init__(self, drive, work_folder, *, full=False, on_status=lambda _: None):
        super().__init__(drive, work_folder, on_status)
        self.full = full

    def work(self) -> None:
        """CD-RW y DVD-RW se borran de verdad; en los demás se escriben ceros encima."""
        self.status(ERASE)
        if self.drive.media == "optical_cd_rw":
            args = [f"blank={'all' if self.full else 'fast'}"]
        elif self.drive.media == "optical_dvd_rw":
            args = [f"blank=deformat_sequential{'' if self.full else '_quickest'}"]
        else:
            self._zeros()
            return
        code, said = self.tools.run(burner(self.drive, *args), self._erase_progress)
        if code:
            raise BurnError(tr("No se pudo borrar el disco."), problem(said))

    def _zeros(self) -> None:
        """Escribe ceros: 4 MB bastan para que el disco parezca vacío."""
        blocks = self.prepare_disc() if self.full else 2048
        with Path("/dev/zero").open("rb") as zeros, self.tools.start(
                burner(self.drive, "blank=as_needed", "gracetime=0", "--pacifier_with_newline", f"tsize={blocks}s",
                       "-"),
                stdin=zeros, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            said = self.tools.lines(process.stdout, self._as_erase)
            code = process.wait()
        self.tools.check_cancel()
        if code:
            raise BurnError(tr("No se pudo borrar el disco."), problem(said))

    def _as_erase(self, line: str) -> bool:
        """Enseña la escritura de ceros como borrado."""
        found = WRITTEN.search(line)
        if found:
            self.status(ERASE, int(found.group(2)) / max(1, int(found.group(3))))
        return bool(found)
