"""Página «Estado de Hangar»: qué funciona, qué no y cómo arreglarlo.

Cada comprobación es barata y local salvo la de versiones nuevas, que pregunta
a GitHub y por eso se pide aparte desde la página (y se guarda un rato).
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from . import db, jobs
from .common import BASE, list_all, templates
from .drivers import DRIVERS, DriverError

router = APIRouter()

ROOT = BASE.parent                                   # carpeta del repositorio
OFFICIAL_REPO = "github.com/SysGabrielMO/hangar"
OFFICIAL_URL = f"https://{OFFICIAL_REPO}.git"
VERSION_TTL = 600                                    # se pregunta a GitHub como mucho cada 10 min
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "hangar"
MAX_RESTORE = 50 * 2**20
# Página de Horizon donde se descarga el clouds.yaml (la nube del instituto)
HORIZON_API_ACCESS = os.environ.get(
    "HANGAR_HORIZON_URL", "https://openstack.gonzalonazareno.org/dashboard/project/api_access/")


@dataclass
class Check:
    title: str
    status: str                  # "ok" | "warn" | "error" | "off"
    detail: str = ""
    fix: list[str] = field(default_factory=list)      # órdenes para copiar
    note: str = ""               # explicación del arreglo


@dataclass
class Area:
    key: str
    title: str
    icon: str
    checks: list[Check]

    @property
    def status(self) -> str:
        order = ["error", "warn", "ok", "off"]
        states = [c.status for c in self.checks] or ["off"]
        return min(states, key=order.index)


def _run(cmd: list[str], timeout: float = 5) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        return p.returncode, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _groups() -> set[str]:
    import grp
    names = set()
    for gid in os.getgroups():
        try:
            names.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            continue
    return names


def _has_lib(name: str) -> bool:
    ldconfig = shutil.which("ldconfig") or "/sbin/ldconfig"
    code, out = _run([ldconfig, "-p"])
    return code == 0 and name in out


# --- Versión --------------------------------------------------------------------

def _git(*args: str, timeout: float = 5) -> tuple[int, str]:
    return _run(["git", "-C", str(ROOT), *args], timeout=timeout)


def local_version() -> dict:
    code, head = _git("rev-parse", "HEAD")
    if code != 0:
        return {"repo": False}
    _, subject = _git("log", "-1", "--format=%s")
    _, date = _git("log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M")
    _, origin = _git("remote", "get-url", "origin")
    _, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    _, dirty = _git("status", "--porcelain", "--untracked-files=no")
    return {"repo": True, "head": head, "short": head[:7], "subject": subject, "date": date,
            "origin": origin if not origin.startswith("error") else "", "branch": branch,
            "dirty": bool(dirty)}


def _https(url: str) -> str:
    """git@github.com:a/b.git → https://github.com/a/b.git (el puerto 22 suele estar cerrado)."""
    if url.startswith("git@github.com:"):
        return "https://github.com/" + url.split(":", 1)[1]
    return url


_version_cache: tuple[float, dict] = (0.0, {})
_version_lock = threading.Lock()


def remote_version(force: bool = False) -> dict:
    """¿Hay algo nuevo en el repositorio oficial? Pregunta a GitHub sin descargar nada."""
    global _version_cache
    with _version_lock:
        at, data = _version_cache
        if data and not force and time.monotonic() - at < VERSION_TTL:
            return data
        local = local_version()
        if not local["repo"]:
            data = {"state": "norepo"}
        else:
            code, out = _run(["git", "ls-remote", OFFICIAL_URL, "refs/heads/main"], timeout=8)
            remote = out.split()[0] if code == 0 and out else ""
            if not remote:
                data = {"state": "unknown", "error": out[-200:] if out else "sin respuesta"}
            elif remote == local["head"]:
                data = {"state": "current"}
            elif _git("merge-base", "--is-ancestor", remote, "HEAD")[0] == 0:
                data = {"state": "ahead"}         # tiene commits suyos encima de la versión oficial
            else:
                data = {"state": "behind", "remote": remote[:7]}
        data["checked"] = datetime.now().strftime("%H:%M")
        _version_cache = (time.monotonic(), data)
        return data


def _is_official(url: str) -> bool:
    """El repositorio oficial, se haya clonado por HTTPS o por SSH (git@github.com:…)."""
    normal = url.lower().replace("git@github.com:", "github.com/").removesuffix(".git").rstrip("/")
    return normal.endswith(OFFICIAL_REPO.lower())


def _version_checks() -> list[Check]:
    v = local_version()
    if not v["repo"]:
        return [Check("Versión", "warn", "Esta copia de Hangar no es un repositorio git: no se puede "
                      "saber si está al día.", [f"git clone {OFFICIAL_URL}"],
                      "Lo cómodo es tenerla clonada de GitHub y actualizar con git pull.")]
    checks = [Check("Versión instalada", "ok",
                    f"{v['short']} · {v['subject']} ({v['date']})"
                    + (" · con cambios locales sin guardar" if v["dirty"] else ""))]
    origin = v["origin"]
    if not origin:
        checks.append(Check("Repositorio de origen", "warn", "No tiene remoto «origin»: git pull no "
                            "sabe de dónde bajar.", [f"git remote add origin {OFFICIAL_URL}",
                                                     "git fetch origin && git branch --set-upstream-to=origin/main main"]))
    elif not _is_official(origin):
        checks.append(Check("Repositorio de origen", "warn",
                            f"«origin» apunta a {origin}, no al repositorio oficial: git pull "
                            "no traerá las versiones nuevas.",
                            [f"git remote set-url origin {OFFICIAL_URL}",
                             "git fetch origin && git branch --set-upstream-to=origin/main main"]))
    else:
        checks.append(Check("Repositorio de origen", "ok", origin))
    if v["branch"] not in ("main", "HEAD"):
        checks.append(Check("Rama", "warn", f"Estás en la rama «{v['branch']}», no en main.",
                            ["git switch main"]))
    return checks


# --- Cada parte ---------------------------------------------------------------------

def _data_checks() -> list[Check]:
    checks = []
    path = db.DB_PATH
    try:
        s = db.stats()
        size = path.stat().st_size if path.exists() else 0
        checks.append(Check("Notas, módulos e IPs", "ok",
                            f"{s['machines']} máquinas con datos · {s['notes']} con notas · "
                            f"{s['modules']} en un módulo · {s['ips']} IPs anotadas · "
                            f"{size / 1024:.0f} KiB en {path}"))
    except Exception as e:     # noqa: BLE001
        checks.append(Check("Notas, módulos e IPs", "error", f"No se puede abrir {path}: {e}"))
    if db.LEGACY_DB_PATH.exists() and not path.exists():
        checks.append(Check("Datos antiguos", "warn",
                            f"Hay datos en {db.LEGACY_DB_PATH} que aún no se han movido.",
                            note="Se mueven solos al volver a abrir Hangar."))
    return checks


def _desktop_checks() -> list[Check]:
    checks = []
    in_app = bool(os.environ.get("HANGAR_TOKEN"))
    display = os.environ.get("WAYLAND_DISPLAY") and "Wayland" or os.environ.get("DISPLAY") and "X11"
    checks.append(Check("Cómo se está usando", "ok",
                        "Como aplicación de escritorio." if in_app else
                        "En el navegador (./run.sh)."))
    if importlib.util.find_spec("PySide6") is None:
        checks.append(Check("Aplicación de escritorio", "off",
                            "No está instalada (falta PySide6). El navegador funciona igual.",
                            ["./hangar-app"], "La primera vez que se abre descarga lo que necesita."))
    if display:
        checks.append(Check("Escritorio gráfico", "ok", f"Sesión {display}."))
    elif not in_app:
        checks.append(Check("Escritorio gráfico", "off",
                            "Hangar se arrancó sin escritorio (SSH o consola de texto): la "
                            "ventana de la aplicación y «Pantalla» de KVM no pueden abrirse."))
    if display == "X11" and not _has_lib("libxcb-cursor.so.0"):
        checks.append(Check("Librería libxcb-cursor0", "error",
                            "Falta: sin ella la aplicación de escritorio no abre en X11.",
                            ["sudo apt install libxcb-cursor0"]))
    marker = CACHE_DIR / "no-gpu"
    if marker.exists():
        checks.append(Check("Aceleración gráfica", "warn",
                            "Desactivada: la aplicación se cerró una vez usando la GPU.",
                            [f"rm {marker}"], "Bórralo para volver a probarla."))
    return checks


def _kvm_checks(errors: dict) -> list[Check]:
    if importlib.util.find_spec("libvirt") is None:
        return [Check("libvirt", "error", "Falta la librería de Python de libvirt.",
                      ["sudo apt install python3-libvirt"],
                      "Si ya está instalada, rehaz el entorno: rm -rf .venv y vuelve a abrir Hangar.")]
    checks = []
    if "kvm" in errors:
        fix = [] if "libvirt" in _groups() else ["sudo usermod -aG libvirt $USER"]
        checks.append(Check("Conexión con libvirt", "error", errors["kvm"], fix,
                            "Tras añadirte al grupo, cierra sesión y vuelve a entrar." if fix else ""))
    else:
        checks.append(Check("Conexión con libvirt", "ok", "qemu:///system responde."))
    return checks


def _lxc_checks(errors: dict) -> list[Check]:
    from .drivers.lxc import HELPER
    if not shutil.which("lxc-start") and not Path("/usr/bin/lxc-start").exists():
        return [Check("LXC", "off", "LXC no está instalado en este equipo.")]
    checks = []
    installed = Path(HELPER)
    source = ROOT / "scripts" / "hangar-lxc-helper"
    if not installed.exists():
        checks.append(Check("Ayudante de LXC", "error", f"No está instalado {HELPER}: sin él "
                            "Hangar no puede ver ni tocar los contenedores.",
                            ["sudo ./scripts/install-lxc-helper.sh"]))
    elif source.exists() and installed.read_bytes() != source.read_bytes():
        checks.append(Check("Ayudante de LXC", "warn", "El ayudante instalado es de una versión "
                            "anterior de Hangar.", ["sudo ./scripts/install-lxc-helper.sh"]))
    else:
        checks.append(Check("Ayudante de LXC", "ok", f"{HELPER}, al día."))
    if "lxc" in errors:
        checks.append(Check("Contenedores LXC", "error", errors["lxc"]))
    return checks


def _docker_checks(errors: dict) -> list[Check]:
    if not shutil.which("docker"):
        return [Check("Docker", "off", "Docker no está instalado en este equipo.")]
    if "docker" in errors:
        fix = [] if "docker" in _groups() else ["sudo usermod -aG docker $USER"]
        return [Check("Conexión con Docker", "error", errors["docker"], fix,
                      "Tras añadirte al grupo, cierra sesión y vuelve a entrar." if fix else
                      "Comprueba que el servicio está en marcha: sudo systemctl start docker")]
    return [Check("Conexión con Docker", "ok", "El demonio de Docker responde.")]


def _openstack_checks(errors: dict) -> list[Check]:
    from .drivers import openstack_driver as osd
    checks = []
    if importlib.util.find_spec("openstack") is None:
        return [Check("Librería openstacksdk", "off", "No está instalada: OpenStack no aparece.",
                      ["sudo apt install python3-openstackclient"],
                      "Si ya la tienes y sigue sin verse, rehaz el entorno: rm -rf .venv y vuelve a abrir Hangar.")]
    import openstack
    checks.append(Check("Librería openstacksdk", "ok", f"Versión {openstack.version.__version__}."))
    if os.environ.get("HANGAR_OPENSTACK") == "0":
        return checks + [Check("OpenStack", "off", "Desactivado con HANGAR_OPENSTACK=0.")]

    try:
        import openstack.config
        config = openstack.config.OpenStackConfig()
        names = config.get_cloud_names()
        loaded = getattr(config, "config_filename", None)
        files = [loaded] if loaded and Path(loaded).exists() else []
    except Exception as e:     # noqa: BLE001
        return checks + [Check("clouds.yaml", "error", f"No se puede leer: {e}",
                               note="Revisa la sangría del fichero (espacios, nunca tabuladores).")]
    standard = Path.home() / ".config" / "openstack" / "clouds.yaml"
    if not files:
        checks.append(Check("clouds.yaml", "off", f"No hay ninguno en {standard}.",
                            ["mkdir -p ~/.config/openstack",
                             "mv ~/Descargas/clouds.yaml ~/.config/openstack/clouds.yaml",
                             "chmod 600 ~/.config/openstack/clouds.yaml"],
                            "Descárgalo de Horizon (Proyecto → Acceso a la API) y añádele la contraseña."))
        return checks
    checks.append(Check("clouds.yaml", "ok", f"Se usa {files[0]}"))
    loose = [f for f in files if Path(f).resolve().parent == Path.cwd().resolve()
             and Path(f).resolve() != standard.resolve()]
    if loose:
        checks.append(Check("clouds.yaml en la carpeta de Hangar", "warn",
                            "Solo se ve porque está en la carpeta desde la que arrancó Hangar.",
                            [f"mkdir -p ~/.config/openstack && cp {loose[0]} {standard}"]))
    if osd.CLOUD not in names:
        checks.append(Check(f"Nube «{osd.CLOUD}»", "error",
                            f"El clouds.yaml no tiene esa nube; tiene: {', '.join(names) or 'ninguna'}.",
                            note="Cambia el nombre debajo de «clouds:» a «openstack:» o arranca "
                                 "Hangar con OS_CLOUD=el-nombre."))
        return checks
    if "openstack" not in DRIVERS:
        checks.append(Check("OpenStack en Hangar", "warn", "Está bien configurado, pero este "
                            "Hangar arrancó antes: ciérralo y vuelve a abrirlo."))
    elif "openstack" in errors:
        checks.append(Check("Conexión con la nube", "error", errors["openstack"]))
    else:
        quota = DRIVERS["openstack"].quota(wait=True)
        detail = "Responde."
        if quota:
            detail = (f"Cuota: {quota['instances'][0]} de {quota['instances'][1]} instancias, "
                      f"{quota['cores'][0]} de {quota['cores'][1]} vCPU, "
                      f"{quota['ram'][0] // 1024} de {quota['ram'][1] // 1024} GiB de RAM.")
        checks.append(Check("Conexión con la nube", "ok", detail))
    return checks


@dataclass
class Step:
    title: str
    done: bool
    text: str = ""
    commands: list[str] = field(default_factory=list)
    link: str = ""


def openstack_guide() -> list[Step] | None:
    """Pasos para activar OpenStack en Hangar, marcando los que ya están hechos.
    None si ya funciona (o si se ha apagado a propósito con HANGAR_OPENSTACK=0)."""
    if "openstack" in DRIVERS or os.environ.get("HANGAR_OPENSTACK") == "0":
        return None
    from .drivers import openstack_driver as osd
    has_sdk = importlib.util.find_spec("openstack") is not None
    standard = Path.home() / ".config" / "openstack" / "clouds.yaml"
    has_file = standard.exists()
    has_cloud = has_password = False
    if has_file:
        text = standard.read_text(errors="replace")
        has_password = "password:" in text
        if has_sdk:
            try:
                import openstack.config
                has_cloud = osd.CLOUD in openstack.config.OpenStackConfig().get_cloud_names()
            except Exception:       # noqa: BLE001 - un clouds.yaml mal sangrado
                has_cloud = False
        else:
            has_cloud = f"\n  {osd.CLOUD}:" in "\n" + text
    ready = has_sdk and has_file and has_cloud and has_password
    return [
        Step("Instala el cliente de OpenStack", has_sdk,
             "Trae la librería que usa Hangar para hablar con la nube.",
             ["sudo apt install python3-openstackclient"]),
        Step("Descarga tu clouds.yaml de Horizon", has_file,
             "Entra con tu usuario y pulsa «Descargar fichero clouds.yaml» "
             "(menú Proyecto → Acceso a la API).", link=HORIZON_API_ACCESS),
        Step("Añádele tu contraseña", has_password,
             "Ábrelo con un editor y, dentro de «auth:», debajo de «username:», añade una "
             "línea con la misma sangría (espacios, nunca tabuladores): "
             'password: "tu-contraseña"'),
        Step("Guárdalo en su sitio", has_file and has_cloud,
             f"Hangar lo busca en {standard}, con la nube llamada «{osd.CLOUD}» "
             "(el fichero de Horizon ya la llama así). Solo tú debes poder leerlo.",
             ["mkdir -p ~/.config/openstack",
              "mv ~/Descargas/clouds.yaml ~/.config/openstack/clouds.yaml",
              "chmod 600 ~/.config/openstack/clouds.yaml"]),
        Step("Comprueba que funciona", ready,
             "Tiene que enseñar tus instancias (o una lista vacía), no un error.",
             [f"openstack --os-cloud {osd.CLOUD} server list"]),
        Step("Cierra Hangar y vuelve a abrirlo", False,
             "OpenStack aparece en la portada y en «Nueva máquina»."),
    ]


def gather() -> list[Area]:
    _, errors = list_all()
    return [
        Area("version", "Versión de Hangar", "download", _version_checks()),
        Area("data", "Tus datos", "note", _data_checks()),
        Area("desktop", "Aplicación de escritorio", "monitor", _desktop_checks()),
        Area("kvm", "KVM", "server", _kvm_checks(errors)),
        Area("lxc", "LXC", "layers", _lxc_checks(errors)),
        Area("docker", "Docker", "layers", _docker_checks(errors)),
        Area("openstack", "OpenStack", "network", _openstack_checks(errors)),
    ]


# --- Rutas -----------------------------------------------------------------------

@router.get("/status")
def status_page(request: Request, msg: str = "", error: str = ""):
    areas = gather()
    problems = sum(1 for a in areas for c in a.checks if c.status in ("error", "warn"))
    return templates.TemplateResponse(request, "status.html", {
        "areas": areas, "problems": problems, "db_path": db.DB_PATH, "root": ROOT,
        "os_guide": openstack_guide(),
        "msg": msg, "error": error,
    })


@router.get("/api/version")
def api_version(refresh: bool = False):
    return remote_version(force=refresh)


_news_cache: tuple[str, list[str]] = ("", [])


def incoming_changes(remote: str) -> list[str]:
    """Qué trae la versión nueva: los títulos de los commits que te faltan. Baja
    los commits (git fetch) pero no toca tus ficheros; eso lo hace Actualizar."""
    global _news_cache
    if _news_cache[0] == remote:
        return _news_cache[1]
    code, _ = _git("fetch", "--quiet", OFFICIAL_URL, "main", timeout=30)
    if code != 0:
        return []
    code, out = _git("log", "--no-merges", "--format=%s", "-n", "12", "HEAD..FETCH_HEAD")
    changes = [line for line in out.splitlines() if line.strip()] if code == 0 else []
    _news_cache = (remote, changes)
    return changes


@router.get("/api/version/news")
def api_version_news():
    """Para la ventana que sale al abrir Hangar si hay versión nueva."""
    data = dict(remote_version())
    if data.get("state") == "behind":
        data["changes"] = incoming_changes(data.get("remote", ""))
        data["can_update"] = local_version().get("branch") == "main"
    return data


@router.get("/status/backup.db")
def backup():
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    return Response(db.backup_bytes(), media_type="application/vnd.sqlite3", headers={
        "Content-Disposition": f'attachment; filename="hangar-{stamp}.db"',
        "Cache-Control": "no-store",
    })


@router.post("/status/restore")
async def restore(file: UploadFile = File(...)):
    from urllib.parse import quote
    data = await file.read(MAX_RESTORE + 1)
    if len(data) > MAX_RESTORE:
        return RedirectResponse(f"/status?error={quote('El fichero es demasiado grande para ser una copia de Hangar.')}#data", 303)
    try:
        s = db.restore(data)
    except ValueError as e:
        return RedirectResponse(f"/status?error={quote(str(e))}#data", 303)
    text = f"Copia restaurada: {s['machines']} máquinas con datos, {s['notes']} con notas."
    return RedirectResponse(f"/status?msg={quote(text)}#data", 303)


def update(log) -> str:
    """git pull del repositorio oficial, solo si es un avance limpio (fast-forward):
    nunca mezcla ni pisa cambios locales. Se baja por HTTPS, que no depende del
    puerto 22 ni de a dónde apunte «origin»."""
    global _version_cache
    before = local_version()
    if not before["repo"]:
        raise DriverError("Esta copia de Hangar no es un repositorio git: no se puede actualizar sola.")
    if before["branch"] != "main":
        raise DriverError(f"Estás en la rama «{before['branch']}»: cámbiate a main (git switch main) y vuelve a intentarlo.")
    log(f"Versión actual: {before['short']} · {before['subject']}")
    log(f"$ git pull --ff-only {OFFICIAL_URL} main")
    code, out = _git("pull", "--ff-only", OFFICIAL_URL, "main", timeout=180)
    for line in out.splitlines()[-25:]:
        log(line)
    if code != 0:
        low = out.lower()
        if "local changes" in low or "would be overwritten" in low or "cambios locales" in low:
            raise DriverError("Tienes cambios en ficheros de Hangar que la actualización pisaría. "
                              "Apártalos con «git stash» (o descártalos) y vuelve a intentarlo.")
        if "not possible to fast-forward" in low or "diverg" in low:
            raise DriverError("Tu copia tiene commits propios que no están en GitHub, así que no se "
                              "puede actualizar sola sin mezclar. Hazlo a mano con git pull.")
        raise DriverError("No se pudo actualizar (¿sin conexión con GitHub?). Mira el detalle de arriba.")
    after = local_version()
    with _version_lock:
        _version_cache = (0.0, {})
    if after["head"] == before["head"]:
        log("Ya estaba en la última versión.")
    else:
        log(f"Actualizado a {after['short']} · {after['subject']}")
        from . import version
        version._cache = (0.0, {})                      # mirarlo ahora, sin caché
        state = version.state()
        if state["full"]:
            log("Esta versión trae librerías nuevas o cambia el lanzador: cierra Hangar y "
                "vuelve a abrirlo para terminar.")
        elif state["can_restart"]:
            log("Reiniciando Hangar para cargar la versión nueva…")
            if job := _current_job():
                job.after = "restart"
        else:
            log("Modo desarrollo: Hangar se recarga solo.")
    return ""


def _current_job():
    """La tarea de actualizar que está en marcha (para marcarle el reinicio)."""
    return next((j for j in reversed(list(jobs.JOBS.values()))
                 if j.title == "Actualizar Hangar" and j.status == "running"), None)


@router.post("/status/update")
def update_route():
    job = jobs.submit("", "Actualizar Hangar", update, link="/status#version")
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)
