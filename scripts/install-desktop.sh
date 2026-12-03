#!/bin/bash
# Añade Hangar al menú de aplicaciones de tu usuario (sin root).
#
#   ./scripts/install-desktop.sh            instala (prepara el entorno y crea el acceso)
#   ./scripts/install-desktop.sh --remove   quita el acceso del menú
#   ./scripts/install-desktop.sh --icon     solo pone al día el icono (lo hace hangar-app solo)
set -euo pipefail
root=$(dirname "$(dirname "$(realpath "$0")")")
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
entry="$apps/hangar.desktop"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/hangar/icons"

# GNOME y KDE guardan el icono por su ruta: si se cambia el fichero sin cambiar
# la ruta, no lo notan hasta cerrar sesión. Por eso se copia con un nombre que
# depende de su contenido: icono nuevo = ruta nueva = se ve al momento.
install_icon() {
    local sum target
    sum=$(sha256sum "$root/hangar/static/icon.svg" | cut -c1-10)
    target="$icons/hangar-$sum.svg"
    mkdir -p "$icons"
    if [[ ! -f "$target" ]]; then
        find "$icons" -name 'hangar-*.svg' -delete
        cp "$root/hangar/static/icon.svg" "$target"
    fi
    echo "$target"
}

if [[ "${1:-}" == "--icon" ]]; then
    [[ -f "$entry" ]] || exit 0                 # no está en el menú: nada que hacer
    icon=$(install_icon)
    if ! grep -qxF "Icon=$icon" "$entry"; then
        sed -i "s|^Icon=.*|Icon=$icon|" "$entry"
        update-desktop-database "$apps" 2>/dev/null || true
        echo "Icono de Hangar actualizado en el menú."
    fi
    exit 0
fi

if [[ "${1:-}" == "--remove" ]]; then
    rm -f "$entry"
    rm -rf "$icons"
    update-desktop-database "$apps" 2>/dev/null || true
    echo "Hangar quitado del menú de aplicaciones."
    exit 0
fi
[[ $EUID -ne 0 ]] || { echo "Ejecútalo con tu usuario, sin sudo."; exit 1; }

cd "$root"
source scripts/env.sh
echo "Preparando el entorno (la primera vez descarga unos 700 MB de Qt)…"
prepare_env requirements.txt requirements-desktop.txt

mkdir -p "$apps"
icon=$(install_icon)
cat > "$entry" <<EOF
[Desktop Entry]
Type=Application
Name=Hangar
GenericName=Gestor de máquinas virtuales
Comment=Gestiona máquinas KVM, contenedores LXC y Docker
Exec="$root/hangar-app"
Icon=$icon
Terminal=false
Categories=System;Emulator;
Keywords=kvm;libvirt;lxc;docker;vm;contenedores;máquinas;
StartupWMClass=hangar
StartupNotify=true
EOF
update-desktop-database "$apps" 2>/dev/null || true

echo "Listo: busca «Hangar» en el menú de aplicaciones."
echo "Si mueves la carpeta del proyecto, vuelve a ejecutar este script."
