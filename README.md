# Burn Control

[English](README.en.md)

Graba CD, DVD y Blu-ray en Linux desde una ventana sencilla, al estilo de Nero. GTK4 + libadwaita, sin root.

![Datos](docs/capturas/es/datos.png)
![Grabando](docs/capturas/es/grabando.png)
![Música](docs/capturas/es/musica.png)

Las capturas usan una grabadora simulada (`tools/captura.py`).

- **Datos**: archivos y carpetas. Avisa **antes** de empezar si no caben y los reparte en varios discos.
- **Música**: CD que suena en cualquier reproductor, desde FLAC, MP3, OGG, WAV, M4A y más, con títulos (CD-TEXT).
- **Imagen de disco**: graba `.iso`, `.img`, `.cue` y `.toc`. También guarda tus archivos como `.iso`.
  [Mount Control](https://github.com/1985a/mount-control) monta imágenes y las envía aquí para grabarlas.
- **Copiar disco**: de disco a disco con una sola grabadora, o de disco a archivo.
- **Borrar disco**: rápido o completo.
- **Requisitos**: al abrirse comprueba lo que necesita, dice qué falta, para qué sirve y ofrece instalarlo.

Al terminar vuelve a leer el disco de datos entero y lo compara con los originales. No comprueba los CD de música.

**Estado:** probado con grabadoras emuladas (CD-R, DVD+R y BD-R); todavía no con discos reales. Haz la primera prueba
con un disco barato.

## Discos y formatos

| | Una sola vez | Regrabables |
|---|---|---|
| CD | CD-R | CD-RW |
| DVD | DVD-R, DVD+R y sus versiones de doble capa | DVD-RW, DVD+RW, DVD-RAM |
| Blu-ray | BD-R de 25, 50, 100 y 128 GB | BD-RE |

Formatos: universal (ISO 9660 + Joliet + Rock Ridge + UDF), ISO 9660 para equipos antiguos, DVD de vídeo a partir de
una carpeta `VIDEO_TS` y CD de música. La grabadora también tiene que admitir el tipo de disco.

No hace: añadir archivos a un disco ya grabado, convertir vídeos a DVD ni copiar discos con protección anticopia.

## Requisitos

Para Arch Linux y derivadas como CachyOS, donde se desarrolla. Todos los paquetes están en los repositorios oficiales
y `makepkg -si` los instala solo. Al abrirse, el programa comprueba que estén y funcionen.

| Paquete | Para qué |
|---|---|
| `python` 3.12 o posterior, `python-gobject`, `python-cairo` | El programa |
| `gtk4`, `libadwaita` 1.6 o posterior, `librsvg`, `hicolor-icon-theme` | La ventana y los iconos |
| `udisks2` | Detectar la grabadora y los discos |
| `libburn` | Grabar CD, DVD y Blu-ray (`cdrskin`) |
| `cdrtools` | Preparar los archivos y crear imágenes (`mkisofs`) |
| `cdrdao` | Copiar CD de música y grabar imágenes CUE |
| `ffmpeg` | Convertir música |
| `polkit`, `polkit-gnome` (opcionales) | Instalar desde la ventana algo que falte |
| `ttf-jetbrains-mono` (opcional) | Tipografía de los números |

También una grabadora de CD, DVD o Blu-ray. Sin ella se pueden crear imágenes `.iso`.

## Instalar (Arch, CachyOS)

1. Actualiza el sistema e instala lo necesario para compilar:

       sudo pacman -Syu --needed base-devel git

2. Descarga, compila e instala, con todos los requisitos:

       git clone https://github.com/1985a/burn-control.git
       cd burn-control
       makepkg -si

Si prefieres instalar antes los requisitos a mano:

    sudo pacman -S --needed python python-gobject python-cairo gtk4 libadwaita librsvg hicolor-icon-theme \
        udisks2 libburn cdrtools cdrdao ffmpeg

Opcionales:

    sudo pacman -S --needed --asdeps polkit polkit-gnome ttf-jetbrains-mono

Para quitarlo: `sudo pacman -Rs burn-control`.

## Actualizaciones del sistema

- No depende de una versión concreta de Python y `pacman` no deja quitar lo que necesita.
- Los ajustes, la lista sin grabar y los informes están en tu carpeta personal: `~/.config/burn-control`,
  `~/.local/share/burn-control` y `~/.local/state/burn-control`.
- En cada arranque hace una grabación simulada de una décima de segundo con las mismas herramientas que una real. Si
  una actualización las cambia y dejan de funcionar, lo dice antes de que gastes un disco.

## Sway

    for_window [app_id="org.burncontrol.BurnControl"] floating enable, resize set 1280 860, move position center

## Desarrollo

`make run`, `make test`, `make lint`, `make types`. Las decisiones están en [docs/diseño.md](docs/diseño.md).
**¿No sabes programar?** [Cómo funciona por dentro](docs/cómo-funciona.md) lo explica con palabras sencillas.

Licencia GPL-3.0-or-later.
