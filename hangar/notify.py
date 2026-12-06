"""Avisos del escritorio cuando acaba algo largo (crear una instancia, un
snapshot, un volumen…), para no tener que estar mirando la página.

Usa notify-send (libnotify), que sale igual con la app de escritorio que con
el navegador. HANGAR_NOTIFY=0 los apaga.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

ICON = Path(__file__).parent / "static" / "icon.svg"
WATCH_EVERY = 5             # cada cuánto se mira algo que está a medias
WATCH_FOR = 30 * 60         # y hasta cuándo


def enabled() -> bool:
    return os.environ.get("HANGAR_NOTIFY", "1") != "0" and shutil.which("notify-send") is not None


def send(title: str, body: str = "", error: bool = False) -> None:
    if not enabled():
        return
    cmd = ["notify-send", "--app-name=Hangar", f"--icon={ICON}",
           f"--urgency={'critical' if error else 'normal'}", title]
    if body:
        cmd.append(body)
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass


def watch(check: Callable[[], tuple[str, bool] | None]) -> None:
    """Mira en segundo plano algo que la nube está haciendo. check() devuelve
    None mientras siga a medias, o (texto del aviso, ¿es un error?) al acabar."""
    if not enabled():
        return

    def run():
        deadline = time.monotonic() + WATCH_FOR
        while time.monotonic() < deadline:
            time.sleep(WATCH_EVERY)
            try:
                result = check()
            except Exception:        # noqa: BLE001 — sin conexión un rato: se sigue mirando
                continue
            if result:
                text, error = result
                send(text, error=error)
                return

    threading.Thread(target=run, daemon=True, name="hangar-notify").start()
