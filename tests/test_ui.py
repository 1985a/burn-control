"""Maneja la ventana de verdad con una grabadora inventada. Necesita una pantalla (sirve una virtual)."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import captura
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from burncontrol import app, config, drives, engine, requirements


def wait(condition, seconds=15.0):
    """Deja trabajar a la ventana hasta que se cumpla la condición."""
    end, context = time.monotonic() + seconds, GLib.MainContext.default()
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return False


def texts(widget):
    """Todos los textos visibles dentro de una pieza."""
    found = [widget.get_label()] if isinstance(widget, Gtk.Label) and widget.get_mapped() else []
    child = widget.get_first_child()
    while child:
        found += texts(child)
        child = child.get_next_sibling()
    return found


@unittest.skipUnless(Gdk.Display.get_default(), "no hay pantalla")
class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop("BURN_CONTROL_LANG", None)
        cls.machine = captura.Machine()
        cls.real_check = requirements.check_all
        captura.simulate(cls.machine)
        config.save({**config.load(), "language": "es"})
        cls.app = app.App()
        cls.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)

    def setUp(self):
        self.machine.insert("optical_dvd_plus_r", 100_000)
        self.machine.ejected = 0
        config.PROJECT.unlink(missing_ok=True)
        config.save({"language": "es"})
        self.toasts, self.questions = [], []
        self.answer = True
        self.files = Path(captura.DATA.name) / f"origen-{self._testMethodName}"
        self.files.mkdir()
        (self.files / "uno.txt").write_text("hola")
        self.open()

        def ask(_win, title, _body, _accept, accepted, **_kw):
            self.questions.append(title)
            if self.answer:
                accepted()
        for module in ("page", "page_data", "page_tools", "runner"):
            patcher = mock.patch(f"burncontrol.{module}.ask", ask)
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self):
        self.win = app.MainWindow(self.app)
        self.win.toast = self.toasts.append
        self.win.present()
        self.settle()

    def settle(self):
        self.assertTrue(wait(lambda: self.win.drive and self.win.needs and not self.win.inspecting and not self.win.checking))

    def tearDown(self):
        for win in self.app.get_windows():
            win.close()
        self.assertTrue(wait(lambda: not self.app.get_windows()))
        self.assertEqual(list(config.WORK.glob("trabajo-*")) + list(config.WORK.glob("copia-*")), [])

    def add(self, *paths):
        self.win.data.add([str(p) for p in paths or (self.files,)])
        self.assertTrue(wait(lambda: not self.win.data.measuring))

    def finish(self):
        self.assertTrue(wait(lambda: not self.win.runner.running))
        wait(lambda: False, 0.3)
        return self.win.runner.title.get_label()

    def test_burns_from_the_window_and_verifies(self):
        self.assertFalse(self.win.data.panel.go.get_sensitive())
        self.add()
        self.assertTrue(self.win.data.panel.go.get_sensitive(), self.win.data.panel.note.get_label())
        self.win.data.panel.go.emit("clicked")
        self.assertEqual(self.win.content.get_visible_child_name(), "burn")
        self.assertFalse(self.win.nav.get_sensitive())
        self.assertEqual(self.finish(), "Disco grabado")
        self.assertIn("idéntico", self.win.runner.message.get_label())
        self.assertGreater(captura.DISC.stat().st_size, 0)
        self.assertEqual(self.machine.ejected, 1)
        self.assertIn("DataJob: OK", self.win.runner.report)
        self.win.runner.show_report()
        self.win.show_pages()
        self.assertTrue(self.win.nav.get_sensitive())
        self.win.get_visible_dialog().force_close()

    def test_error_is_explained_and_the_list_is_kept(self):
        self.add()
        with mock.patch.object(engine.DataJob, "work", side_effect=engine.BurnError("Falló <b>", "detalle")):
            self.win.data.burn()
            self.assertEqual(self.finish(), "Falló <b>")
        self.assertEqual(self.win.runner.message.get_label(), "detalle")
        self.win.show_pages()
        self.assertEqual(len(self.win.data.entries), 1)

    def test_the_list_survives_a_restart(self):
        self.add()
        self.win.data.name.set_text("Verano")
        self.win.close()
        wait(lambda: False, 0.1)
        self.open()
        self.assertTrue(wait(lambda: self.win.data.entries))
        self.assertEqual((self.win.data.entries[0].source, self.win.data.name.get_text()), (str(self.files), "Verano"))

    def test_too_much_data_is_split_across_discs(self):
        for name in ("a", "b"):
            (self.files / name).mkdir()
            (self.files / name / "x.bin").write_bytes(bytes(3_000_000))
        self.machine.insert("optical_dvd_plus_r", 2400)
        self.win.reload(force=True)
        wait(lambda: False, 0.2)
        self.settle()
        self.add()
        data, runner = self.win.data, self.win.runner
        self.assertTrue(data.over.get_visible())
        self.assertFalse(data.panel.go.get_sensitive())
        data.split_button.emit("clicked")
        self.assertTrue(wait(lambda: runner.waiting))
        self.assertIn("Mete el disco 2 de 2", texts(runner))
        self.assertTrue(wait(runner.go.get_sensitive), runner.message.get_label())
        self.machine.insert("optical_dvd_plus_r", 100)          # un disco en el que no cabe
        self.win.reload(force=True)
        self.assertTrue(wait(lambda: "no cabe" in runner.message.get_label()))
        self.assertFalse(runner.go.get_sensitive())
        self.machine.insert("optical_dvd_plus_r", 2400)
        self.win.reload(force=True)
        self.assertTrue(wait(runner.go.get_sensitive))
        runner.go.emit("clicked")
        self.assertEqual(self.finish(), "Discos grabados")
        self.win.show_pages()

    def test_copy_asks_for_the_blank_disc_and_cleans_up(self):
        self.machine.insert("optical_dvd", blank=False, label="ORIGINAL", used=2048 * 500)
        captura.DISC.write_bytes(os.urandom(2048 * 500))
        original = captura.DISC.read_bytes()
        self.win.reload(force=True)
        self.win.go("copy")
        copy, runner = self.win.pages["copy"], self.win.runner
        self.assertTrue(wait(copy.copy.get_sensitive))
        copy.start()
        self.assertTrue(wait(lambda: runner.waiting))
        self.assertFalse(runner.go.get_sensitive())
        self.machine.insert("optical_dvd_plus_r", 100_000)
        self.win.reload(force=True)
        self.assertTrue(wait(runner.go.get_sensitive), runner.message.get_label())
        runner.go.emit("clicked")
        self.assertEqual(self.finish(), "Copia terminada")
        self.assertEqual(captura.DISC.read_bytes(), original)
        self.win.show_pages()

    def test_abandoned_copy_leaves_nothing_behind(self):
        self.machine.insert("optical_dvd", blank=False, used=2048 * 50)
        captura.DISC.write_bytes(bytes(2048 * 50))
        self.win.reload(force=True)
        self.assertTrue(wait(lambda: self.win.drive.media == "optical_dvd"))
        self.win.pages["copy"].start()
        self.assertTrue(wait(lambda: self.win.runner.waiting))
        self.win.runner.cancel()
        self.assertEqual(self.win.runner.title.get_label(), "Cancelado")
        self.win.show_pages()

    def test_rewritable_with_data_asks_first(self):
        self.machine.insert("optical_dvd_plus_rw", 100_000, blank=False, label="VIEJO", used=5000)
        self.win.reload(force=True)
        self.assertTrue(wait(lambda: self.win.drive.label == "VIEJO" and not self.win.inspecting))
        self.add()
        self.answer = False
        self.win.data.burn()
        self.assertEqual(self.questions, ["Se borrará el disco"])
        self.assertFalse(self.win.runner.running)
        self.answer = True
        self.win.pages["erase"].confirm()
        self.assertEqual(self.finish(), "Disco borrado")
        self.win.show_pages()

    def test_closing_while_burning_asks(self):
        self.add()
        self.answer = False
        with mock.patch.object(engine.DataJob, "work", lambda job: job.tools.stopping.wait(10) and job.tools.check_cancel()):
            self.win.data.burn()
            self.win.close()
            self.assertEqual(self.questions, ["¿Cancelar la grabación?"])
            self.assertTrue(self.win.get_visible())
            self.assertTrue(self.win.runner.running)
            self.win.runner.stop()
            self.assertEqual(self.finish(), "Cancelado")

    def test_unreadable_files_are_listed_before_burning(self):
        self.add(self.files, Path("/no/existe"))
        self.win.data.burn()
        self.assertEqual(self.questions, ["Hay archivos que no se grabarán"])
        self.assertEqual(self.finish(), "Disco grabado")

    def test_no_disc_and_no_drive(self):
        self.machine.insert("")
        self.win.reload(force=True)
        self.add()
        self.assertIn("No hay ningún disco", texts(self.win))
        self.assertFalse(self.win.data.panel.go.get_sensitive())
        self.assertTrue(self.win.data.image.get_sensitive())    # crear una imagen no necesita disco
        with mock.patch.object(drives, "list_drives", side_effect=drives.DriveError("<sin & servicio>")):
            self.win.reload(force=True)
            self.assertTrue(wait(lambda: "<sin & servicio>" in texts(self.win)))
            for key, *_ in app.SECTIONS:
                self.win.go(key)
        self.win.reload(force=True)

    def test_missing_program_opens_the_explanation(self):
        self.win.close()
        broken = [requirements.Need("Convertir música", "ffmpeg", "music", False, "ffmpeg")]
        with mock.patch.object(requirements, "check_all", return_value=broken):
            self.open()
        dialog = self.win.get_visible_dialog()
        self.assertIsInstance(dialog, Adw.AlertDialog)
        self.assertTrue(self.win.alert.get_visible())
        self.assertIn("ffmpeg", texts(dialog))
        self.win.music.add([str(self.files / "uno.txt")])
        self.assertIn("ffmpeg", self.toasts[-1])
        dialog.force_close()

    def test_music_list(self):
        music = self.win.music
        self.win.go("music")
        sound = self.files / "tono.wav"
        engine.Tools(lambda _: None).run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=5", str(sound)])
        music.add([str(self.files)])
        self.assertTrue(wait(lambda: not music.reading))
        music.add([str(self.files / "uno.txt")])
        self.assertTrue(wait(lambda: not music.reading))
        self.assertEqual([s.title for s in music.songs], ["tono"])
        self.assertIn("1 archivos no son de música.", self.toasts)
        self.assertIn("CD-R", music.panel.note.get_label())
        music.songs = [*music.songs, captura.engine.Song("/b", "otra", "", 9)]
        music.move(1, -1)
        self.assertEqual([s.title for s in music.songs], ["otra", "tono"])
        music.remove(0)
        self.assertEqual(len(music.songs), 1)

    def test_language_changes_and_keeps_the_place(self):
        self.add()
        self.win.go("music")
        self.win.music.songs = [captura.engine.Song("/b", "otra", "", 9)]
        self.win.switch_language("en")
        self.assertTrue(wait(lambda: len(self.app.get_windows()) == 1))
        self.win = self.app.get_active_window()
        self.settle()
        self.assertTrue(wait(lambda: self.win.data.entries))
        self.assertEqual((self.win.section, len(self.win.music.songs)), ("music", 1))
        self.assertIn("Burn music CD", self.win.music.panel.go.get_label())
        self.win.switch_language("es")

    def test_opened_with_an_image_from_another_program(self):
        image = self.files / "disco.iso"
        image.write_bytes(bytes(2048 * 200))
        self.app.do_open([Gio.File.new_for_path(str(image))], 1, "")
        self.assertEqual((self.win.section, self.win.pages["image"].path), ("image", str(image)))
        self.assertFalse(self.win.runner.running)
        self.win.runner.running = True
        self.win.go("data")
        self.win.open_image(str(image))
        self.win.runner.running = False
        self.assertEqual((self.win.section, len(self.toasts)), ("data", 1))

    def test_wrong_kind_of_image_is_refused(self):
        page = self.win.pages["image"]
        page.choose([str(self.files / "uno.txt")])
        page.choose([str(self.files / "x.bin")])
        self.assertEqual((len(self.toasts), page.path), (2, ""))
        (self.files / "x.iso").write_bytes(bytes(9000))
        page.choose([str(self.files / "x.iso")])
        self.assertTrue(page.panel.go.get_sensitive())
        page.burn()
        self.assertEqual(self.finish(), "Imagen grabada")


if __name__ == "__main__":
    unittest.main()
