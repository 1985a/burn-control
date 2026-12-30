# Burn Control

[Español](README.md)

Burns CD, DVD and Blu-ray on Linux from a simple window, in the spirit of Nero. GTK4 + libadwaita, no root.

![Data](docs/capturas/en/datos.png)
![Burning](docs/capturas/en/grabando.png)
![Music](docs/capturas/en/musica.png)

The screenshots use a simulated burner (`tools/captura.py`).

- **Data**: files and folders. Warns **before** starting if they do not fit, and splits them across several discs.
- **Music**: CDs that play anywhere, from FLAC, MP3, OGG, WAV, M4A and more, with titles (CD-TEXT).
- **Disc image**: burns `.iso`, `.img`, `.cue` and `.toc`. Also saves your files as an `.iso`.
  [Mount Control](https://github.com/1985a/mount-control) mounts images and sends them here to be burned.
- **Copy disc**: disc to disc with a single burner, or disc to file.
- **Erase disc**: quick or full.
- **Requirements**: checks what it needs at startup, says what is missing and what for, and offers to install it.

Data discs are read back in full and compared with the originals. Music CDs are not verified.

**Status:** tested with emulated burners (CD-R, DVD+R and BD-R), not yet with real discs. Use a cheap disc for your
first try.

## Discs and formats

CD-R, CD-RW, DVD-R, DVD+R, dual-layer DVD, DVD-RW, DVD+RW, DVD-RAM, BD-R (25 to 128 GB) and BD-RE, as long as the burner
supports them. Formats: universal (ISO 9660 + Joliet + Rock Ridge + UDF), plain ISO 9660, video DVD from a `VIDEO_TS`
folder, and music CD.

It does not add files to an already burned disc, convert videos to DVD, or copy protected discs.

## Requirements

For Arch Linux and derivatives such as CachyOS, where it is developed. Every package is in the official repositories
and `makepkg -si` installs them for you. At startup the program checks that they are present and working.

| Package | Used for |
|---|---|
| `python` 3.12 or later, `python-gobject`, `python-cairo` | The program |
| `gtk4`, `libadwaita` 1.6 or later, `librsvg`, `hicolor-icon-theme` | The window and icons |
| `udisks2` | Detecting the burner and the discs |
| `libburn` | Burning CD, DVD and Blu-ray (`cdrskin`) |
| `cdrtools` | Preparing files and creating images (`mkisofs`) |
| `cdrdao` | Copying music CDs and burning CUE images |
| `ffmpeg` | Converting music |
| `polkit`, `polkit-gnome` (optional) | Installing missing software from the window |
| `ttf-jetbrains-mono` (optional) | Font for the numbers |

A CD, DVD or Blu-ray burner is needed too. Without one you can still create `.iso` images.

## Install (Arch, CachyOS)

1. Update the system and install what is needed to build:

       sudo pacman -Syu --needed base-devel git

2. Download, build and install, with every requirement:

       git clone https://github.com/1985a/burn-control.git
       cd burn-control
       makepkg -si

To install the requirements by hand first:

    sudo pacman -S --needed python python-gobject python-cairo gtk4 libadwaita librsvg hicolor-icon-theme \
        udisks2 libburn cdrtools cdrdao ffmpeg

Optional:

    sudo pacman -S --needed --asdeps polkit polkit-gnome ttf-jetbrains-mono

To remove it: `sudo pacman -Rs burn-control`.

Language: Spanish and English, from the button in the title bar.

Licensed under GPL-3.0-or-later.
