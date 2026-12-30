# Burn Control: diseño

Grabar discos con una ventana GTK4/libadwaita de la misma familia que Disk Control.

## Decisiones

| Tema | Elegido | Descartado y por qué |
|---|---|---|
| Grabar | `cdrskin` (libburn): un solo motor para CD, DVD y Blu-ray, y puede grabar en un archivo, lo que permite probarlo entero | `growisofs`: solo DVD y BD. `cdrecord`: sin modo simulado en archivo. Motor propio: gastaría discos hasta madurar |
| Contenido | `mkisofs` de cdrtools: ISO + Joliet + UDF en una pasada | `xorriso`: no crea UDF |
| Música en CUE y copias | `cdrdao`: admite todos los tipos de pista | `cdrskin cuefile=`: ni discos mixtos ni varios archivos |
| Comprobar | Huella SHA-256 cada 64 MB de lo que se envía, comparada con lo que se lee | Volver a leer los originales: el doble de lectura, y pueden haber cambiado |
| Leer tras grabar | Órdenes SCSI directas (`sectors.py`) | Abrir `/dev/sr0`: Linux recuerda el disco vacío hasta sacarlo, y las grabadoras de portátil no lo vuelven a meter |
| Detectar discos | Avisos de UDisks2 | Preguntar cada pocos segundos: despierta la grabadora |
| Temporales | `~/.cache/burn-control` | `/tmp`: suele ser memoria RAM |

## Cosas que no son evidentes

- El tamaño que se enseña es una estimación que nunca queda por debajo del real; antes de grabar se pide el exacto.
- Las hojas `.cue` de tipo BINARY necesitan `--swap` en cdrdao. Sin él, la música suena a ruido.
- Joliet no admite dos nombres que coincidan en sus 103 primeras letras: en ese caso se crea sin él y UDF lo suple.
- A `cdrskin` se le pide parar con SIGTERM y se espera. Matarlo deja la grabadora bloqueada.
- Los CD suelen acabar en 2 bloques vacíos ilegibles; al copiarlos no se tratan como error.

## Pruebas

- `tests/`: reglas, motor sobre un archivo que hace de disco, y la ventana con una grabadora simulada.
- `tools/prueba_emulada.py`: graba CD-R, DVD+R y BD-R en una grabadora emulada con cdemu, en una máquina virtual.
- cdemu no emula discos regrabables, DVD-R ni doble capa: esos solo se pueden probar con discos reales.

## Fuera de alcance

Multisesión, crear DVD de vídeo a partir de vídeos sueltos y discos con protección anticopia.
