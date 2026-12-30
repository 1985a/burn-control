"""Lee un disco bloque a bloque, preguntando directamente a la grabadora.

Se hace así, y no abriendo el archivo del dispositivo, porque tras grabar Linux sigue creyendo que el disco está vacío
hasta que se saca y se vuelve a meter; muchas grabadoras de portátil no pueden volver a meterlo solas.
"""
from __future__ import annotations

import ctypes
import fcntl
import os
import time

from .discs import BLOCK

SG_IO = 0x2285
FROM_DEVICE, NOTHING = -3, -1                 # sentido en el que viajan los datos
BLOCKS_AT_ONCE = 32                           # 64 KiB: lo admite cualquier grabadora
PROTECTED = (0x05, 0x6F)                      # respuesta de una película con protección anticopia
RETRIES = 3


class ReadError(OSError):
    """La grabadora no pudo leer. `sense` es el motivo en su propio código."""

    def __init__(self, lba: int, sense: tuple[int, int, int]):
        super().__init__(f"bloque {lba}: respuesta {sense[0]:x}/{sense[1]:02x}/{sense[2]:02x}")
        self.lba, self.sense = lba, sense

    @property
    def protected(self) -> bool:
        """¿Es por la protección anticopia?"""
        return self.sense[:2] == PROTECTED


class _Request(ctypes.Structure):
    """Formulario `sg_io_hdr` con el que Linux envía una orden a la grabadora."""

    _fields_ = (("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int), ("cmd_len", ctypes.c_ubyte),
                ("mx_sb_len", ctypes.c_ubyte), ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p), ("sbp", ctypes.c_void_p),
                ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
                ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte), ("masked_status", ctypes.c_ubyte),
                ("msg_status", ctypes.c_ubyte), ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
                ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int), ("duration", ctypes.c_uint),
                ("info", ctypes.c_uint))


class Reader:
    """Lector de un disco. Admite también `stdio:/ruta`, un archivo que hace de disco en las pruebas."""

    def __init__(self, device: str):
        self.simulated = device.startswith("stdio:")
        self.fd = os.open(device.removeprefix("stdio:"), os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)

    def __enter__(self) -> Reader:
        """Permite usarlo con `with`."""
        return self

    def __exit__(self, *_) -> None:
        """Suelta la grabadora."""
        os.close(self.fd)

    def _command(self, command: bytes, length: int, lba=0) -> bytes:
        """Envía una orden y devuelve la respuesta."""
        order, sense = ctypes.create_string_buffer(command, len(command)), ctypes.create_string_buffer(32)
        data = ctypes.create_string_buffer(max(1, length))
        request = _Request(interface_id=ord("S"), dxfer_direction=FROM_DEVICE if length else NOTHING,
                           cmd_len=len(command), mx_sb_len=len(sense), dxfer_len=length,
                           dxferp=ctypes.addressof(data), cmdp=ctypes.addressof(order), sbp=ctypes.addressof(sense),
                           timeout=60_000)
        fcntl.ioctl(self.fd, SG_IO, request)
        if request.status or request.host_status or request.sb_len_wr:
            raw = sense.raw                   # hay dos formatos de respuesta: el corto (72h) y el clásico (70h)
            short = raw[0] & 0x7F in (0x72, 0x73)
            raise ReadError(lba, (raw[1] & 15, raw[2], raw[3]) if short else (raw[2] & 15, raw[12], raw[13]))
        if request.resid > 0:
            raise ReadError(lba, (0, 0, 0))   # llegaron menos datos de los pedidos
        return data.raw[:length]

    def wait_ready(self, seconds=90.0) -> None:
        """Espera a que la grabadora termine de reconocer el disco."""
        limit = time.monotonic() + seconds
        while not self.simulated:
            try:
                self._command(bytes(6), 0)
                return
            except ReadError:
                if time.monotonic() > limit:
                    raise
                time.sleep(1)

    def blocks(self) -> int:
        """Cuántos bloques tiene el disco."""
        if self.simulated:
            return os.fstat(self.fd).st_size // BLOCK
        answer = self._command(bytes([0x25, *bytes(9)]), 8)
        return int.from_bytes(answer[:4], "big") + 1

    def read(self, lba: int, count: int) -> bytes:
        """Lee `count` bloques desde el número `lba`; ante un fallo lo intenta varias veces."""
        if self.simulated:
            data = os.pread(self.fd, count * BLOCK, lba * BLOCK)
            if len(data) != count * BLOCK:
                raise ReadError(lba, (0, 0, 0))
            return data
        command = bytes([0x28, 0, *lba.to_bytes(4, "big"), 0, *count.to_bytes(2, "big"), 0])
        for attempt in range(RETRIES):
            try:
                return self._command(command, count * BLOCK, lba)
            except ReadError as e:
                if e.protected or attempt == RETRIES - 1:
                    raise
        raise AssertionError                  # inalcanzable: el último intento siempre termina
