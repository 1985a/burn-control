# Maintainer: Wagner
# Compila esta misma carpeta: `makepkg -si`. Instala también todo lo que hace falta.
pkgname=burn-control
pkgver=0.1.1
pkgrel=1
pkgdesc="Graba datos, música e imágenes en CD, DVD y Blu-ray (GTK4)"
arch=('any')
url="https://github.com/1985a/burn-control"
license=('GPL-3.0-or-later')
depends=('python>=3.12' 'python-gobject' 'python-cairo' 'gtk4' 'libadwaita>=1:1.6' 'librsvg' 'hicolor-icon-theme'
         'udisks2' 'libburn' 'cdrtools' 'cdrdao' 'ffmpeg')
optdepends=(
  'polkit: instalar desde la ventana algo que falte'
  'polkit-gnome: agente que pide la contraseña en Sway'
  'ttf-jetbrains-mono: tipografía de los valores numéricos'
)

package() {
  cd "$startdir"
  make DESTDIR="$pkgdir" PREFIX=/usr install
}
