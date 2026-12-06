"""Recetas de cloud-init: se marcan las que quieras y Hangar escribe el YAML.

Cada receta añade paquetes, órdenes o usuarios; se pueden combinar (Apache +
tu usuario + zona horaria…). Los nombres de paquete cambian entre Debian/Ubuntu
y Rocky/Fedora, así que se elige según la imagen.
"""
from __future__ import annotations

import getpass
import re
from dataclasses import dataclass, field
from pathlib import Path

RPM_FAMILY = ("rocky", "fedora", "centos", "alma", "rhel", "redhat")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


@dataclass
class Recipe:
    key: str
    label: str
    deb: list[str] = field(default_factory=list)     # paquetes en Debian/Ubuntu
    rpm: list[str] = field(default_factory=list)     # paquetes en Rocky/Fedora
    run_deb: list[str] = field(default_factory=list)
    run_rpm: list[str] = field(default_factory=list)


RECIPES = [
    Recipe("update", "Actualizar el sistema al arrancar"),
    Recipe("user", "Crear tu usuario con tu clave SSH (y sudo)"),
    Recipe("tools", "Herramientas de red (curl, vim, ping, dig, traceroute…)",
           deb=["curl", "vim", "net-tools", "dnsutils", "traceroute", "iputils-ping", "tcpdump"],
           rpm=["curl", "vim", "net-tools", "bind-utils", "traceroute", "iputils", "tcpdump"]),
    Recipe("apache", "Servidor web Apache", deb=["apache2"], rpm=["httpd"],
           run_deb=["systemctl enable --now apache2"],
           run_rpm=["systemctl enable --now httpd"]),
    Recipe("nginx", "Servidor web Nginx", deb=["nginx"], rpm=["nginx"],
           run_deb=["systemctl enable --now nginx"], run_rpm=["systemctl enable --now nginx"]),
    Recipe("php", "PHP para el servidor web", deb=["php", "libapache2-mod-php", "php-mysql"],
           rpm=["php", "php-mysqlnd"]),
    Recipe("mariadb", "Base de datos MariaDB", deb=["mariadb-server"], rpm=["mariadb-server"],
           run_deb=["systemctl enable --now mariadb"], run_rpm=["systemctl enable --now mariadb"]),
    Recipe("docker", "Docker", deb=["docker.io"], rpm=["podman-docker"],
           run_deb=["systemctl enable --now docker"]),
    Recipe("madrid", "Hora de Madrid y teclado en español"),
]
BY_KEY = {r.key: r for r in RECIPES}


def local_public_key() -> str:
    """Tu clave pública (la de siempre: id_ed25519, si no id_rsa…)."""
    ssh = Path.home() / ".ssh"
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        path = ssh / name
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    return ""


def default_user() -> str:
    try:
        user = getpass.getuser()
    except Exception:            # noqa: BLE001
        return "usuario"
    return user if USER_RE.match(user) else "usuario"


def is_rpm(image: str) -> bool:
    return any(word in (image or "").lower() for word in RPM_FAMILY)


def build(keys: list[str], image: str = "", user: str = "", hostname: str = "") -> str:
    """El #cloud-config de las recetas marcadas ("" si no hay ninguna)."""
    chosen = [BY_KEY[k] for k in keys if k in BY_KEY]
    if not chosen:
        return ""
    rpm = is_rpm(image)
    lines = ["#cloud-config"]
    if hostname:
        lines.append(f"hostname: {hostname}")
    if any(r.key == "user" for r in chosen):
        user = user.strip() or default_user()
        if not USER_RE.match(user):
            raise ValueError(f"Usuario no válido para cloud-init: «{user}».")
        key = local_public_key()
        lines += ["users:", "  - default", f"  - name: {user}", "    shell: /bin/bash",
                  "    groups: " + ("wheel" if rpm else "sudo"),
                  "    sudo: ALL=(ALL) NOPASSWD:ALL"]
        if key:
            lines += ["    ssh_authorized_keys:", f"      - {key}"]
    if any(r.key == "madrid" for r in chosen):
        lines += ["timezone: Europe/Madrid", "keyboard:", "  layout: es"]
    if any(r.key == "update" for r in chosen):
        lines += ["package_update: true", "package_upgrade: true"]
    packages = [p for r in chosen for p in (r.rpm if rpm else r.deb)]
    if packages:
        if not any(r.key == "update" for r in chosen):
            lines.append("package_update: true")
        lines.append("packages:")
        lines += [f"  - {p}" for p in dict.fromkeys(packages)]
    run = [c for r in chosen for c in (r.run_rpm if rpm else r.run_deb)]
    if any(r.key == "user" for r in chosen) and any(r.key == "docker" for r in chosen) and not rpm:
        run.append(f"usermod -aG docker {user}")
    if run:
        lines.append("runcmd:")
        lines += [f"  - {c}" for c in run]
    return "\n".join(lines) + "\n"


def recipe_options() -> list[tuple[str, str]]:
    return [(r.key, r.label) for r in RECIPES]


def user_help() -> str:
    key = local_public_key()
    return ("Para la receta «Crear tu usuario»: " + ("se le pone tu clave " + key.split()[0]
            + (" (" + key.split()[2] + ")" if len(key.split()) > 2 else "")
            if key else "no hay clave en ~/.ssh (crea una con ssh-keygen)") + ".")
