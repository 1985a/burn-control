#!/usr/bin/env python3
"""Graba de verdad en una grabadora emulada con cdemu. Para una máquina virtual con `vhba-module` y `cdemu-client`.

Uso: python3 tools/prueba_emulada.py RANURA [prueba…]     (RANURA es el número que muestra `cdemu status`)
Se niega a usar una grabadora real.
"""
from __future__ import annotations

import filecmp
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from burncontrol import drives, engine, project, sectors
from burncontrol.discs import AUDIO_BLOCK, BLOCK

SLOT = sys.argv[1]
MAPPING = subprocess.run(["cdemu", "device-mapping"], check=True, capture_output=True, text=True).stdout
DEVICE = next(line.split()[1] for line in MAPPING.splitlines() if line.split()[:1] == [SLOT])
MEDIA = {"cdr74": "optical_cd_r", "cdr80": "optical_cd_r", "dvd+r": "optical_dvd_plus_r", "bdr": "optical_bd_r"}
WORK = Path(tempfile.mkdtemp(prefix="burn-control-", dir=Path.home()))
steps: list[str] = []


def seen(status):
    if not steps or steps[-1] != status.step:
        steps.append(status.step)


def drive():
    """La grabadora emulada; se niega a usar cualquier otra."""
    model = Path(f"/sys/block/{Path(DEVICE).name}/device/vendor").read_text()
    assert "CDEmu" in model, f"{DEVICE} no es una grabadora emulada: {model}"
    return drives.inspect(next(d for d in drives.list_drives() if d.device == DEVICE))


def blank(medium, name, writer="WRITER-ISO"):
    subprocess.run(["cdemu", "unload", SLOT], check=False, capture_output=True)
    time.sleep(1)
    subprocess.run(["cdemu", "create-blank", f"--writer-id={writer}", f"--medium-type={medium}", SLOT,
                    str(WORK / name)], check=True, capture_output=True)
    for _ in range(40):
        time.sleep(0.5)
        if any(d.device == DEVICE and d.blank and d.media == MEDIA[medium] for d in drives.list_drives()):
            return drive()
    raise AssertionError("no aparece el disco vacío")


def sample(megabytes=30):
    folder = WORK / "original" / "Fotos ñ"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "grande.bin").write_bytes(os.urandom(megabytes << 20))
    for n in range(300):
        (folder / f"foto {n:03d} = áé.txt").write_text(f"foto {n}\n" * n)
    return project.measure(str(WORK / "original"), "Mis cosas")


def data(medium):
    entry, d = sample(), blank(medium, f"{medium}.iso")
    print("  ", d.kind.name, d.blocks, "bloques", d.speeds[:3])
    job = engine.DataJob(d, WORK, project.pieces([entry]), "Año ñandú 2026", on_status=seen)
    job.run()
    disc, back = WORK / "leido.iso", WORK / "extraido"
    engine.ReadDiscJob(drive(), WORK, disc).run()
    back.mkdir()
    subprocess.run(["bsdtar", "-xf", disc, "-C", back], check=True, env=engine.ENVIRONMENT)
    diff = filecmp.dircmp(WORK / "original" / "Fotos ñ", back / "Mis cosas" / "Fotos ñ")
    assert not (diff.left_only or diff.right_only or diff.diff_files), (diff.left_only, diff.diff_files)
    subprocess.run(["chmod", "-R", "u+w", back], check=True)
    subprocess.run(["rm", "-rf", back, disc], check=True)
    print("  ", steps)


def too_big():
    d, entry = blank("cdr74", "lleno.iso"), sample(720)
    try:
        engine.DataJob(d, WORK, project.pieces([entry]), "X").run()
    except engine.BurnError as e:
        assert "No cabe" in str(e), e
        assert drive().blank, "se ensució el disco"
        print("  ", e)
    else:
        raise AssertionError("aceptó un proyecto que no cabe")


def cancelled():
    d, entry = blank("dvd+r", "cancelado.iso"), sample(1500)
    job = engine.DataJob(d, WORK, project.pieces([entry]), "X", on_status=seen)
    threading.Timer(2.5, job.cancel).start()
    start = time.monotonic()
    try:
        job.run()
    except project.CancelledError:
        print(f"   cancelado a los {time.monotonic() - start:.1f} s")
        assert not subprocess.run(["pgrep", "-P", str(os.getpid()), "cdrskin|mkisofs"], check=False, capture_output=True).stdout
    else:
        raise AssertionError("no se canceló")


def songs():
    out = []
    for n, (kind, tone, seconds) in enumerate((("flac", 440, 7.3), ("mp3", 660, 5.1), ("ogg", 880, 2.0)), 1):
        path = WORK / f"canción {n}.{kind}"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency={tone}:duration={seconds}:sample_rate=48000", str(path)], check=True)
        out.append(engine.Song(str(path), f"Título {n} ñ", "Artista", seconds))
    return out


def audio():
    d = blank("cdr80", "musica", "WRITER-TOC")
    job = engine.AudioJob(d, WORK, songs(), "Álbum", on_status=seen)
    keep = {}
    burn = job.burn_tracks
    job.burn_tracks = lambda tracks, sizes: (keep.update({t.name: t.read_bytes() for t in tracks}), burn(tracks, sizes))
    job.run()
    rip = WORK / "rip"
    rip.mkdir()
    subprocess.run(["cdrskin", f"dev={DEVICE}", f"extract_audio_to={rip}", "-v"], check=True, capture_output=True)
    for name, raw in sorted(keep.items()):
        wav = (rip / name.replace(".cdr", ".wav")).read_bytes()[44:]
        little = bytearray(raw)
        little[0::2], little[1::2] = raw[1::2], raw[0::2]
        assert bytes(little) == wav[:len(little)], f"pista {name} distinta ({len(raw) / AUDIO_BLOCK} y {len(wav) / AUDIO_BLOCK})"
    text = subprocess.run(["cdrskin", f"dev={DEVICE}", "cdtext_to_v07t=-"], check=False, capture_output=True).stdout
    print("  ", len(keep), "pistas idénticas;", [t for t in text.decode("latin-1").splitlines() if "Title" in t])


def copy_audio():
    audio()
    target = WORK / "copia" / "disco.toc"
    engine.ReadDiscJob(drive(), WORK, target, audio=True, on_status=seen).run()
    d = blank("cdr80", "copia2", "WRITER-TOC")
    engine.CueJob(d, WORK, str(target), on_status=seen).run()
    rip = WORK / "rip2"
    rip.mkdir()
    subprocess.run(["cdrskin", f"dev={DEVICE}", f"extract_audio_to={rip}"], check=True, capture_output=True)
    for wav in sorted(rip.iterdir()):
        assert wav.read_bytes() == (WORK / "rip" / wav.name).read_bytes(), wav.name
    print("   copia idéntica:", len(list(rip.iterdir())), "pistas")


def cue():
    raw = os.urandom(AUDIO_BLOCK * 900)
    (WORK / "juego.bin").write_bytes(raw)
    (WORK / "juego.cue").write_text('FILE "juego.bin" BINARY\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n'
                                    '  TRACK 02 AUDIO\n    INDEX 01 00:06:00\n')
    d = blank("cdr80", "cue", "WRITER-TOC")
    engine.CueJob(d, WORK, str(WORK / "juego.cue"), on_status=seen).run()
    rip = WORK / "rip3"
    rip.mkdir()
    subprocess.run(["cdrskin", f"dev={DEVICE}", f"extract_audio_to={rip}"], check=True, capture_output=True)
    back = b"".join(w.read_bytes()[44:] for w in sorted(rip.iterdir()))
    assert back == raw
    print("   pistas idénticas a la imagen")


def mixed():
    """Un juego antiguo: la pista 1 son datos y la 2 es música."""
    subprocess.run(["mkisofs", "-quiet", "-r", "-o", WORK / "datos.iso", Path(__file__).parent], check=True)
    iso = (WORK / "datos.iso").read_bytes().ljust(400 * BLOCK, b"\0")
    music = os.urandom(AUDIO_BLOCK * 600)
    (WORK / "datos.bin").write_bytes(iso)
    (WORK / "musica.bin").write_bytes(music)
    (WORK / "mixto.cue").write_text('FILE "datos.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
                                    'FILE "musica.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n')
    d = blank("cdr80", "mixto", "WRITER-TOC")
    engine.CueJob(d, WORK, str(WORK / "mixto.cue"), on_status=seen).run()
    with sectors.Reader(DEVICE) as disc:
        disc.wait_ready()
        assert b"".join(disc.read(n, 1) for n in range(len(iso) // BLOCK)) == iso, "datos distintos"
    rip = WORK / "rip4"
    rip.mkdir()
    subprocess.run(["cdrskin", f"dev={DEVICE}", f"extract_audio_to={rip}"], check=True, capture_output=True)
    back = b"".join(w.read_bytes()[44:] for w in sorted(rip.iterdir()))
    assert music in back or back in music, (len(back) / AUDIO_BLOCK, back[:16], music[:16])
    print("   datos y música idénticos")


def image():
    path = WORK / "suelta.iso"
    path.write_bytes(os.urandom(5 * BLOCK * 1000 + 700))   # no acaba en un bloque justo
    engine.ImageJob(blank("dvd+r", "imagen.iso"), WORK, str(path), on_status=seen).run()
    print("  ", steps)


TESTS = {"cd": lambda: data("cdr80"), "dvd": lambda: data("dvd+r"), "bd": lambda: data("bdr"), "imagen": image,
         "no-cabe": too_big, "cancelar": cancelled, "musica": audio, "cue": cue, "mixto": mixed, "copiar-musica": copy_audio}
failed = 0
for test in sys.argv[2:] or TESTS:
    steps.clear()
    start = time.monotonic()
    print(f"== {test}", flush=True)
    subprocess.run(["rm", "-rf", *map(str, WORK.iterdir())], check=False)
    try:
        TESTS[test]()
        print(f"   BIEN ({time.monotonic() - start:.0f} s)", flush=True)
    except BaseException as e:
        failed += 1
        traceback.print_exc()
        print("   MAL", getattr(e, "detail", ""), flush=True)
subprocess.run(["cdemu", "unload", SLOT], check=False, capture_output=True)
subprocess.run(["rm", "-rf", str(WORK)], check=False)
sys.exit(failed)
