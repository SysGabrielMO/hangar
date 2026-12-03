"""¿El código en disco es más nuevo que el que está corriendo? y reinicio.

Las plantillas y el JavaScript se leen del disco en cada página, pero el código
Python se carga al arrancar. Tras un git pull (o el botón Actualizar) con Hangar
abierto, las páginas nuevas llaman a rutas que el servidor viejo aún no tiene
(«Not Found»). Aquí se detecta y se reinicia el servidor sin cerrar la ventana.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK_TTL = 3            # segundos entre comprobaciones (son unos pocos stat)

# Lo que basta con recargar reiniciando el servidor
CODE = [ROOT / "hangar"]
# Lo que necesita cerrar y abrir la app: librerías nuevas o el propio lanzador
LAUNCHER = [ROOT / "requirements.txt", ROOT / "requirements-desktop.txt", ROOT / "hangar-app",
            ROOT / "run.sh", ROOT / "scripts" / "env.sh", ROOT / "hangar" / "desktop.py"]


def _fingerprint(paths: list[Path], skip: tuple[Path, ...] = ()) -> str:
    digest = hashlib.sha1()
    files = []
    for path in paths:
        if path.is_dir():
            files += [p for p in path.rglob("*.py") if p not in skip and "__pycache__" not in p.parts]
        elif path.exists():
            files.append(path)
    for p in sorted(files):
        try:
            st = p.stat()
        except OSError:
            continue
        digest.update(f"{p}:{st.st_mtime_ns}:{st.st_size}".encode())
    return digest.hexdigest()


def _code() -> str:
    return _fingerprint(CODE, skip=(ROOT / "hangar" / "desktop.py",))


def _launcher() -> str:
    return _fingerprint(LAUNCHER)


STARTED_CODE = _code()
STARTED_LAUNCHER = _launcher()
_cache: tuple[float, dict] = (0.0, {})
_lock = threading.Lock()


def state() -> dict:
    """{"stale": hay código nuevo sin cargar, "full": además hay que cerrar la app}."""
    global _cache
    with _lock:
        at, value = _cache
        if value and time.monotonic() - at < CHECK_TTL:
            return value
        launcher = _launcher() != STARTED_LAUNCHER
        value = {"stale": launcher or _code() != STARTED_CODE, "full": launcher,
                 "can_restart": can_restart()}
        _cache = (time.monotonic(), value)
        return value


def can_restart() -> bool:
    """Con «uvicorn --reload» (desarrollo) ya se recarga solo; reiniciar el hijo lo
    rompería."""
    return "--reload" not in sys.orig_argv


def restart_soon(delay: float = 0.6) -> None:
    """Reinicia este proceso con los mismos argumentos y el mismo entorno, después
    de contestar a la petición. Mismo PID: la ventana de la aplicación no se entera
    (y su clave sigue valiendo) y el puerto se vuelve a abrir al momento."""
    def go():
        time.sleep(delay)
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])

    threading.Thread(target=go, daemon=True).start()
