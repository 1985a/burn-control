"""Reglas y motor, sin ventana. Las grabaciones van a un archivo que hace de disco: no se usa la grabadora."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HOME = tempfile.TemporaryDirectory(prefix="burn-control-test-")
for name in ("DATA", "CONFIG", "STATE", "CACHE"):
    os.environ[f"XDG_{name}_HOME"] = HOME.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import textos

from burncontrol import config, discs, drives, engine, i18n, project, requirements, sectors
from burncontrol.discs import BLOCK, Drive


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="burn-control-test-")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def disc(self, media="optical_dvd_plus_r", **kw):
        (self.dir / "disco.img").touch()
        return Drive(f"stdio:{self.dir / 'disco.img'}", "simulada", media=media, blank=True, **kw)

    def tree(self, files):
        root = self.dir / "origen"
        for path, data in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(data if isinstance(data, bytes) else data.encode())
        return root


class Discs(Case):
    def test_only_blank_or_rewritable_discs_are_ready(self):
        for media, blank, ready in (("optical_cd_r", True, True), ("optical_cd_r", False, False), ("optical_cd_rw", False, True),
                                    ("optical_dvd", False, False), ("optical_bd_re", True, True), ("", False, False)):
            self.assertEqual(Drive("/dev/sr0", "x", media=media, blank=blank).ready, ready, media)

    def test_every_kind_has_capacity_and_a_familiar_size(self):
        for media, kind in discs.KINDS.items():
            if kind.writable:
                self.assertGreater(kind.blocks, 0, media)
        for media, blocks, text in (("optical_bd_r", 48_878_592, "100 GB"), ("optical_dvd_plus_r", 0, "4.7 GB"),
                                    ("optical_cd_r", 0, "700 MB"), ("optical_dvd_plus_r_dl", 0, "8.5 GB")):
            self.assertEqual(discs.nominal(Drive("", "", media=media, capacity=blocks)), text)


class Drives(Case):
    def objects(self, **drive):
        block = {"Device": list(b"/dev/sr0\0"), "Drive": "/d", "IdLabel": "FOTOS"}
        info = {"Vendor": "PIONEER", "Model": "BD-RW BDR-XD08U", "Revision": "1.02", "MediaCompatibility": ["optical_cd_r"], **drive}
        return {"/d": {"org.freedesktop.UDisks2.Drive": info}, "/b": {"org.freedesktop.UDisks2.Block": block},
                "/usb": {"org.freedesktop.UDisks2.Drive": {"MediaCompatibility": []}}}

    def test_reads_drive_and_disc(self):
        drive, = drives.parse(self.objects(MediaAvailable=True, Media="optical_dvd_rw", Size=5000, OpticalBlank=False))
        self.assertEqual((drive.device, drive.name, drive.media, drive.label, drive.used), ("/dev/sr0", "Pioneer BDR-XD08U", "optical_dvd_rw", "FOTOS", 5000))

    def test_empty_drive_has_no_disc(self):
        drive, = drives.parse(self.objects(MediaAvailable=False, Media="optical_cd_r", Size=0))
        self.assertFalse(drive.loaded)

    def test_speeds(self):
        text = "Write speed  :   8990k ,  2.0xB\nWrite speed  :      0k ,  0.0xB\nWrite speed L:      0k ,  0.0xB\nWrite speed H:  17980k ,  4.0xB\n"
        self.assertEqual(drives.parse_speeds(text), ((17980, "4"), (8990, "2")))

    def test_no_answer_uses_usual_size(self):
        with mock.patch.object(subprocess, "run", side_effect=OSError):
            drive = drives.inspect(self.disc())
        self.assertEqual(drive.blocks, 2_295_104)


class ProjectTest(Case):
    def test_estimate_is_never_below_the_real_size_nor_far_above(self):
        files = {f"c{n % 40}/archivo número {n}.txt": b"x" * (n * 37 % 9000) for n in range(1500)}
        for number, sample in enumerate(({"uno.txt": "hola"}, files, {"vacío/nada": ""})):
            root = self.dir / f"m{number}"
            root.mkdir()
            self.tree(sample).rename(root / "origen")
            entry = project.measure(str(root / "origen"))
            job = engine.Job(None, self.dir)
            real = engine.TreeSource(job.tools, project.pieces([entry]), "X", "universal", self.dir).blocks
            guess = project.total_blocks([entry])
            self.assertGreaterEqual(guess, real)
            self.assertLess(guess - real, 1000 + real * 0.25)

    def test_measure_reports_problems_and_never_follows_links(self):
        root = self.tree({"bien": "1", "mal": "2"})
        (root / "mal").chmod(0)
        (root / "bucle").symlink_to(root)
        os.mkfifo(root / "tuberia")
        entry = project.measure(str(root))
        self.assertEqual((entry.files, entry.links), (1, 1))
        self.assertEqual({Path(p).name for p in entry.unreadable}, {"tuberia"} | (set() if os.getuid() == 0 else {"mal"}))
        self.assertTrue(project.measure(str(self.dir / "no existe")).missing)

    def test_names_do_not_repeat(self):
        self.assertEqual(project.unique_name("Foto.JPG", {"foto.jpg", "Foto (2).jpg"}), "Foto (3).JPG")
        self.assertEqual(project.unique_name("a", {"b"}), "a")
        self.assertEqual(project.unique_name(".oculto", {".oculto"}), ".oculto (2)")

    def test_split_keeps_everything_once_and_fits(self):
        root = self.tree({f"{folder}/{n}.bin": bytes(300_000) for folder in ("a", "b/c", "d") for n in range(12)} | {"suelto": "x"})
        (root / "enlace").symlink_to("suelto")
        entry, capacity = project.measure(str(root)), 2600
        plans = project.split([entry], capacity)
        self.assertGreater(len(plans), 1)
        targets = []
        for plan in plans:
            self.assertLessEqual(plan.blocks + project.FIXED_BLOCKS, capacity)
            job = engine.Job(None, self.dir)
            self.assertLessEqual(engine.TreeSource(job.tools, plan.pieces, "X", "universal", self.dir).blocks, capacity)
            for piece in plan.pieces:
                source = Path(piece.source)
                found = [source] if source.is_symlink() or source.is_file() else [f for f in source.rglob("*") if not f.is_dir()]
                targets += [piece.target + str(f)[len(str(source)):] for f in found]
        self.assertEqual(sorted(targets), sorted("/origen/" + str(f.relative_to(root)) for f in root.rglob("*") if not f.is_dir()))

    def test_split_rejects_a_file_larger_than_a_disc(self):
        entry = project.measure(str(self.tree({"gigante": bytes(4_000_000)}) / "gigante"))
        with self.assertRaises(ValueError):
            project.split([entry], 1500)

    def test_saved_list_survives_damage(self):
        entries = [project.Entry("/a/b", "b")]
        self.assertEqual(project.from_json(project.to_json(entries, "X")), ([("/a/b", "b")], "X"))
        for bad in ({}, {"items": 3}, {"items": [1, {"source": 2}, {"source": "/x", "name": ""}], "label": []}):
            self.assertEqual(project.from_json(bad), ([], ""))
        self.assertEqual(project.from_json({"items": [{"source": "/x", "name": "../../y"}]})[0], [("/x", "y")])


class Burning(Case):
    def burn(self, items, **kw):
        job = engine.DataJob(self.disc(), self.dir, items, "Prueba", **kw)
        job.run()
        return job

    def extract(self):
        out = self.dir / "salida"
        out.mkdir()
        subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(self.dir / "disco.img"), "-extract", "/", str(out)], check=True,
                       capture_output=True, env=engine.ENVIRONMENT)
        return out

    def test_awkward_names_come_back_identical(self):
        files = {"a=b.txt": "1", "barra\\inversa": "2", "-guion": "3", "ñandú/música 🎵.txt": "4", " espacios ": "5",
                 "x" * 120 + "1": "6", "x" * 120 + "2": "7", "Igual.txt": "8", "igual.txt": "9", "#almohadilla": "10"}
        root = self.tree(files)
        self.burn(project.pieces([project.measure(str(root), "mis=co\\sas")]))
        out = self.extract() / "mis=co\\sas"
        self.assertEqual({str(f.relative_to(out)): f.read_text() for f in out.rglob("*") if f.is_file()}, files)

    def test_every_format(self):
        root = self.tree({"VIDEO_TS/VIDEO_TS.IFO": "x"})
        self.burn(project.pieces([project.measure(str(root))]), style="iso")
        with self.assertRaisesRegex(engine.BurnError, "VIDEO_TS"):
            self.burn(project.pieces([project.measure(str(root))]), style="video")

    def test_line_break_in_a_listed_name_is_refused(self):
        root = self.tree({"mal\nnombre": "x"})
        with self.assertRaises(engine.BurnError):
            self.burn(project.pieces([project.measure(str(root / "mal\nnombre"))]))

    def test_nothing_is_written_if_it_does_not_fit(self):
        drive = Drive(self.disc().device, "x", media="optical_dvd_plus_r", blank=True, capacity=100)
        with self.assertRaisesRegex(engine.BurnError, "sobran|too much"):
            engine.DataJob(drive, self.dir, project.pieces([project.measure(str(self.tree({"a": "1"})))]), "X").run()
        self.assertEqual((self.dir / "disco.img").stat().st_size, 0)

    def test_a_bad_disc_is_detected(self):
        items = project.pieces([project.measure(str(self.tree({"a": os.urandom(3_000_000)})))])
        real = engine.DataJob.write_data

        def scratched(job, source, speed=""):
            prints = real(job, source, speed)
            with (self.dir / "disco.img").open("r+b") as disc:
                disc.seek(1_500_000)
                disc.write(b"rayado")
            return prints
        with mock.patch.object(engine.DataJob, "write_data", scratched), self.assertRaisesRegex(engine.BurnError, "no es igual|not match"):
            self.burn(items)

    def test_a_disc_that_ends_early_is_detected(self):
        items = project.pieces([project.measure(str(self.tree({"a": os.urandom(3_000_000)})))])
        real = engine.DataJob.write_data

        def short(job, source, speed=""):
            prints = real(job, source, speed)
            os.truncate(self.dir / "disco.img", 1_000_000)
            return prints
        with mock.patch.object(engine.DataJob, "write_data", short), self.assertRaises(engine.BurnError):
            self.burn(items)

    def test_cancel_stops_and_leaves_no_temporary_files(self):
        items = project.pieces([project.measure(str(self.tree({"a": os.urandom(80_000_000)})))])
        work, job = self.dir / "trabajo", None
        with mock.patch.object(engine, "feed", side_effect=lambda _source, tools, _w, _b: (time.sleep(0.5), tools.check_cancel())):
            job = engine.DataJob(self.disc(), work, items, "X")
            threading.Timer(0.3, job.cancel).start()
            with self.assertRaises(project.CancelledError):
                job.run()
        self.assertEqual(list(work.iterdir()), [])
        self.assertEqual(job.tools.running, [])

    def test_prints_do_not_depend_on_how_data_arrives(self):
        data = os.urandom(BLOCK * 1000)

        class Drip:
            blocks, warnings = 1000, ()

            def __init__(self, step):
                self.step, self.at = step, 0

            def open(self):
                return self

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def read(self, count):
                part = data[self.at:self.at + min(count, self.step)]
                self.at += len(part)
                return part
        with mock.patch.object(engine, "GROUP", 1), mock.patch.object(engine, "CHUNK", 300 * BLOCK):
            results = [engine.feed(Drip(step), engine.Tools(lambda _: None), lambda _: None, lambda _: None) for step in (7, 4096, 10 ** 9)]
        self.assertEqual(len(results[0]), 4)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def test_image_with_uneven_size_and_missing_image(self):
        image = self.dir / "a.iso"
        image.write_bytes(os.urandom(100 * BLOCK + 5))
        engine.ImageJob(self.disc(), self.dir, str(image)).run()
        self.assertEqual((self.dir / "disco.img").read_bytes()[:100 * BLOCK + 5], image.read_bytes())
        with self.assertRaises(engine.BurnError):
            engine.ImageJob(self.disc(), self.dir, str(self.dir / "no")).run()

    def test_save_image_and_read_disc(self):
        items = project.pieces([project.measure(str(self.tree({"a": "hola"})))])
        out = self.dir / "copia.iso"
        engine.SaveImageJob(self.dir, items, "X", str(out)).run()
        disc = Drive(f"stdio:{out}", "x", media="optical_dvd_plus_r")
        engine.ReadDiscJob(disc, self.dir, self.dir / "leido.iso").run()
        self.assertEqual(out.read_bytes(), (self.dir / "leido.iso").read_bytes())
        self.assertEqual(list(self.dir.glob("*.parte")), [])

    def test_erase_empties_the_start_of_a_rewritable(self):
        (self.dir / "disco.img").write_bytes(b"x" * 8_000_000)
        engine.EraseJob(self.disc("optical_dvd_plus_rw"), self.dir).run()
        self.assertEqual((self.dir / "disco.img").read_bytes()[:4 << 20], bytes(4 << 20))

    def test_missing_program_is_explained(self):
        with mock.patch.dict(engine.ENVIRONMENT, PATH="/nada"), mock.patch.dict(os.environ, PATH="/nada"), \
                self.assertRaisesRegex(engine.BurnError, "mkisofs"):
            self.burn(project.pieces([project.measure(str(self.tree({"a": "1"})))]))


class Parsing(Case):
    def test_progress(self):
        seen = []
        job = engine.Job(self.disc(), self.dir, seen.append)
        on_line = job.write_progress([100 << 20, 100 << 20])
        self.assertTrue(on_line("Track 02:   50 of  100 MB written (fifo 100%) [buf  98%]   2.0x."))
        self.assertEqual((seen[-1].step, round(seen[-1].fraction, 2), seen[-1].buffer), ("write", 0.75, 98))
        self.assertFalse(on_line("cdrskin: status 1 burn_disc_blank"))

    def test_most_useful_message(self):
        self.assertEqual(engine.problem(["uno", "cdrskin: FATAL : no media", "fin"]), "no media")
        self.assertEqual((engine.problem(["a", "b"]), engine.problem([])), ("b", ""))

    def test_disc_name_is_cut_without_breaking_letters(self):
        self.assertEqual(engine.volume_name("ñ" * 40), "ñ" * 16)
        self.assertEqual(engine.volume_name(" \n "), "DISCO")

    def test_cue_sheets_need_their_bytes_swapped(self):
        for name, text, swap in (("a.cue", 'FILE "a b.bin" BINARY\n', True), ("b.cue", "file a.bin binary\r\n", True),
                                 ("c.cue", 'FILE "a.wav" WAVE\n', False), ("d.toc", 'FILE "a.bin" BINARY\n', False),
                                 ("e.cue", 'FILE "a.bin" MOTOROLA\n', False)):
            (self.dir / name).write_text(text)
            self.assertEqual(engine.needs_swap(self.dir / name), swap, name)

    def test_cd_titles(self):
        songs = [engine.Song("/a", "Canción\nmala = x", "Ñu", 1), engine.Song("/b", "日本", "Ñu", 1)]
        text = engine.cd_text(songs, "")
        text.encode("latin-1")
        self.assertIn("Track 01 Title = Canción mala = x\n", text)
        self.assertIn("Artist Name = Ñu\n", text)
        self.assertEqual(engine.audio_blocks(1), 300)

    def test_scsi_errors(self):
        self.assertTrue(sectors.ReadError(1, (5, 0x6F, 3)).protected)
        self.assertFalse(sectors.ReadError(1, (3, 0x11, 0)).protected)


class Settings(Case):
    def test_damaged_settings_do_not_stop_the_program(self):
        config.CONFIG.parent.mkdir(parents=True, exist_ok=True)
        for text in ("", "[]", "{", '{"language": 3, "verify": "x"}', "\0"):
            config.CONFIG.write_text(text)
            self.assertEqual(config.load(), {"language": "auto", "verify": True, "eject": True, "cdtext": True})
        config.save({**config.load(), "language": "en", "eject": False})
        self.assertEqual((config.load()["language"], config.load()["eject"]), ("en", False))
        config.CONFIG.unlink()

    def test_only_the_latest_reports_are_kept(self):
        config.REPORTS.mkdir(parents=True, exist_ok=True)
        for n in range(40):
            (config.REPORTS / f"2000-01-01_00-00-{n:02d}.txt").touch()
        path = config.save_report("hola")
        self.assertEqual(len(list(config.REPORTS.glob("*.txt"))), config.KEEP_REPORTS)
        self.assertEqual(path.read_text(), "hola")

    def test_translation_is_complete_and_keeps_the_gaps(self):
        self.assertEqual((textos.used() - textos.catalog(), textos.catalog() - textos.used()), (set(), set()))
        gaps = lambda text: sorted(p.split("}")[0] for p in text.split("{")[1:])  # noqa: E731
        for spanish, english in json.loads((textos.ROOT / "i18n" / "en.json").read_text()).items():
            self.assertEqual(gaps(spanish), gaps(english), spanish)

    def test_numbers_follow_the_language(self):
        i18n.setup("en")
        self.assertEqual((i18n.size(4.7e9), i18n.duration(10_000)), ("4.7 GB", "2 h 47 min"))
        i18n.setup("es")
        self.assertEqual((i18n.size(4.7e9), i18n.clock(252)), ("4,7 GB", "4:12"))


class Needs(Case):
    def test_all_present(self):
        needs = requirements.check_all([self.disc()], "", self.dir)
        self.assertEqual([n.title for n in needs if not n.ok and "Permiso" not in n.title], [])
        self.assertIn("Prueba de grabación simulada", [n.title for n in needs])

    def test_missing_programs_name_their_package(self):
        with mock.patch("shutil.which", return_value=None):
            needs = requirements.check_all([], "sin servicio", self.dir)
        self.assertEqual(requirements.packages(needs), ["cdrdao", "cdrtools", "ffmpeg", "libburn", "udisks2"])

    def test_a_tool_broken_by_an_update_is_noticed(self):
        fake = self.dir / "bin"
        fake.mkdir()
        (fake / "cdrskin").write_text("#!/bin/sh\ncat >/dev/null\necho 'cdrskin: FATAL : unknown option'\nexit 2\n")
        (fake / "cdrskin").chmod(0o755)
        path = f"{fake}:{os.environ['PATH']}"
        with mock.patch.dict(engine.ENVIRONMENT, PATH=path), mock.patch.dict(os.environ, PATH=path):
            need = requirements.self_test(self.dir)
        self.assertFalse(need.ok)
        self.assertIn("unknown option", need.detail)

    def test_install_reports_what_happened(self):
        def answer(code):
            return lambda args, **_: subprocess.CompletedProcess(args, code, "", "")
        requirements.install(["ffmpeg"], answer(0))
        for code in (1, 126, 127):
            with self.assertRaises(engine.BurnError):
                requirements.install(["ffmpeg"], answer(code))


if __name__ == "__main__":
    unittest.main()
