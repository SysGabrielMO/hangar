"""Metadatos propios de Hangar (módulo, descripción, notas, etiquetas) en SQLite.

libvirt, LXC y Docker no guardan esta información, así que la enlazamos
con cada máquina por (tipo, id).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

def _data_dir() -> Path:
    """Fuera del repositorio, para que borrar y volver a clonar Hangar no se
    lleve las notas: ~/.local/share/hangar (o HANGAR_DATA_DIR)."""
    if os.environ.get("HANGAR_DATA_DIR"):
        return Path(os.environ["HANGAR_DATA_DIR"]).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "hangar"


DB_PATH = _data_dir() / "hangar.db"
# Donde estaba antes (dentro del repositorio): se mueve sola la primera vez
LEGACY_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "hangar.db"


def migrate_legacy(path: Path | None = None, legacy: Path | None = None) -> str:
    """Si la base de datos sigue en data/ del repositorio y en su sitio nuevo no hay
    ninguna, la copia allí y deja la vieja renombrada. Devuelve qué ha hecho."""
    path, legacy = path or DB_PATH, legacy or LEGACY_DB_PATH
    if path.exists() or not legacy.exists() or path.resolve() == legacy.resolve():
        return ""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Copia consistente aunque alguien la tenga abierta
    src = sqlite3.connect(legacy)
    try:
        dst = sqlite3.connect(path)
        with dst:
            src.backup(dst)
        dst.close()
    finally:
        src.close()
    moved = legacy.with_name(legacy.name + ".movida")
    shutil.move(legacy, moved)
    return f"Datos movidos de {legacy} a {path} (la copia vieja queda en {moved})."

# Módulos del grado; el orden es el de la portada
MODULES = {
    "ASO": "Administración de Sistemas Operativos",
    "BBDD": "Bases de Datos",
    "IMPWEB": "Implantación de Aplicaciones Web",
    "SERVICIOS": "Servicios de Red e Internet",
    "INFRAESTRUCTURA": "Infraestructura y redes",
    "PROYECTO INTEGRADO": "Proyecto Integrado",
    "SEGURIDAD": "Seguridad y Alta Disponibilidad",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    kind        TEXT NOT NULL,
    id          TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    notes       TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);

CREATE TABLE IF NOT EXISTS iface_ip (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    iface      TEXT NOT NULL,
    ip         TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, id, iface)
);

CREATE TABLE IF NOT EXISTS machine_setting (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    key        TEXT NOT NULL,
    value      TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, id, key)
);

CREATE TABLE IF NOT EXISTS last_ip (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    ips        TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
"""
# Columnas añadidas después; se crean solas en bases de datos antiguas
MIGRATIONS = {"module": "ALTER TABLE meta ADD COLUMN module TEXT NOT NULL DEFAULT ''"}


@dataclass
class Meta:
    description: str = ""
    notes: str = ""          # Markdown: cómo está montada, credenciales de lab, etc.
    tags: str = ""           # separadas por comas
    updated_at: str = ""
    module: str = ""         # clave de MODULES o vacío

    @property
    def tag_list(self) -> list[str]:
        return [t.strip() for t in self.tags.split(",") if t.strip()]


_ready: set[Path] = set()         # bases de datos con el esquema ya comprobado
_ready_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    path = DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()           # si alguien borró el fichero, hay que recrear las tablas
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if path not in _ready or not existed:
        # Crear tablas y migrar una vez por base de datos, no en cada consulta
        with _ready_lock:
            conn.executescript(SCHEMA)
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(meta)")}
            for column, sql in MIGRATIONS.items():
                if column not in columns:
                    conn.execute(sql)
            conn.commit()
            _ready.add(path)
    return conn


@contextmanager
def _db():
    """Conexión que confirma al salir bien, deshace si hay error y se cierra siempre."""
    conn = _connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _meta(r: sqlite3.Row) -> Meta:
    return Meta(r["description"], r["notes"], r["tags"], r["updated_at"], r["module"])


def all_meta() -> dict[tuple[str, str], Meta]:
    with _db() as conn:
        rows = conn.execute("SELECT * FROM meta").fetchall()
    return {(r["kind"], r["id"]): _meta(r) for r in rows}


def get_meta(kind: str, machine_id: str) -> Meta:
    with _db() as conn:
        r = conn.execute("SELECT * FROM meta WHERE kind = ? AND id = ?",
                         (kind, machine_id)).fetchone()
    return _meta(r) if r else Meta()


def delete_meta(kind: str, machine_id: str) -> None:
    with _db() as conn:
        conn.execute("DELETE FROM meta WHERE kind = ? AND id = ?", (kind, machine_id))
        conn.execute("DELETE FROM machine_setting WHERE kind = ? AND id = ?", (kind, machine_id))


def get_setting(kind: str, machine_id: str, key: str, default: str = "") -> str:
    """Un ajuste suelto de una máquina (p. ej. el usuario SSH de una instancia)."""
    with _db() as conn:
        r = conn.execute("SELECT value FROM machine_setting WHERE kind = ? AND id = ? AND key = ?",
                         (kind, machine_id, key)).fetchone()
    return r["value"] if r and r["value"] else default


def set_setting(kind: str, machine_id: str, key: str, value: str) -> None:
    value = value.strip()
    with _db() as conn:
        if not value:
            conn.execute("DELETE FROM machine_setting WHERE kind = ? AND id = ? AND key = ?",
                         (kind, machine_id, key))
            return
        conn.execute(
            """INSERT INTO machine_setting (kind, id, key, value, updated_at) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (kind, id, key) DO UPDATE SET
                 value = excluded.value, updated_at = excluded.updated_at""",
            (kind, machine_id, key, value, datetime.now().isoformat(timespec="seconds")))


def get_iface_ips(kind: str, machine_id: str) -> dict[str, str]:
    """IPs configuradas a mano o por Hangar, indexadas por MAC/índice."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT iface, ip FROM iface_ip WHERE kind = ? AND id = ?",
            (kind, machine_id)).fetchall()
    return {r["iface"]: r["ip"] for r in rows if r["ip"]}


def save_iface_ip(kind: str, machine_id: str, iface: str, ip: str) -> None:
    ip = ip.strip()
    with _db() as conn:
        if ip:
            conn.execute(
                """INSERT INTO iface_ip (kind, id, iface, ip, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (kind, id, iface) DO UPDATE SET
                     ip = excluded.ip, updated_at = excluded.updated_at""",
                (kind, machine_id, iface, ip,
                 datetime.now().isoformat(timespec="seconds")),
            )
        else:
            conn.execute("DELETE FROM iface_ip WHERE kind = ? AND id = ? AND iface = ?",
                         (kind, machine_id, iface))


def all_iface_ips_by_key() -> dict[tuple[str, str], dict[str, str]]:
    """Como get_iface_ips, pero de todas las máquinas en una sola consulta."""
    with _db() as conn:
        rows = conn.execute("SELECT kind, id, iface, ip FROM iface_ip WHERE ip != ''").fetchall()
    result: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        result.setdefault((row["kind"], row["id"]), {})[row["iface"]] = row["ip"]
    return result


def all_iface_ips() -> dict[tuple[str, str], list[str]]:
    """IPs anotadas o configuradas por máquina (para la portada y la API)."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT kind, id, ip FROM iface_ip WHERE ip != '' ORDER BY updated_at DESC"
        ).fetchall()
    result: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        result.setdefault((row["kind"], row["id"]), []).append(row["ip"])
    return result


def all_last_ips() -> dict[tuple[str, str], list[str]]:
    """Última IP vista por Hangar para cada máquina."""
    with _db() as conn:
        rows = conn.execute("SELECT kind, id, ips FROM last_ip").fetchall()
    result = {}
    for row in rows:
        try:
            ips = json.loads(row["ips"])
        except ValueError:
            continue
        if isinstance(ips, list) and ips:
            result[(row["kind"], row["id"])] = [str(ip) for ip in ips]
    return result


def save_last_ips(kind: str, machine_id: str, ips: list[str]) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with _db() as conn:
        if not ips:
            conn.execute("DELETE FROM last_ip WHERE kind = ? AND id = ?", (kind, machine_id))
            return
        conn.execute(
            """INSERT INTO last_ip (kind, id, ips, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT (kind, id) DO UPDATE SET
                 ips = excluded.ips, updated_at = excluded.updated_at""",
            (kind, machine_id, json.dumps(list(ips)), now),
        )


def delete_iface_ips(kind: str, machine_id: str) -> None:
    with _db() as conn:
        conn.execute("DELETE FROM iface_ip WHERE kind = ? AND id = ?", (kind, machine_id))
        conn.execute("DELETE FROM last_ip WHERE kind = ? AND id = ?", (kind, machine_id))


def save_meta(kind: str, machine_id: str, description: str, notes: str, tags: str,
              module: str = "") -> None:
    now = datetime.now().isoformat(timespec="seconds")
    module = module if module in MODULES else ""
    with _db() as conn:
        conn.execute(
            """INSERT INTO meta (kind, id, description, notes, tags, module, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (kind, id) DO UPDATE SET
                 description = excluded.description, notes = excluded.notes,
                 tags = excluded.tags, module = excluded.module,
                 updated_at = excluded.updated_at""",
            (kind, machine_id, description.strip(), notes.strip(), tags.strip(), module, now),
        )


def set_module(kind: str, machine_id: str, module: str) -> None:
    """Cambia solo el módulo (desde la portada), sin tocar el resto."""
    module = module if module in MODULES else ""
    now = datetime.now().isoformat(timespec="seconds")
    with _db() as conn:
        conn.execute(
            """INSERT INTO meta (kind, id, module, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT (kind, id) DO UPDATE SET module = excluded.module""",
            (kind, machine_id, module, now),
        )


# --- Copia de seguridad ------------------------------------------------------

def backup_bytes() -> bytes:
    """Copia completa y consistente de la base de datos, para descargarla."""
    import tempfile
    with _db() as conn, tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "copia.db"
        dst = sqlite3.connect(target)
        conn.backup(dst)
        dst.close()
        return target.read_bytes()


def stats() -> dict[str, int]:
    """Cuánto hay guardado (para la página de estado)."""
    with _db() as conn:
        one = lambda sql: conn.execute(sql).fetchone()[0]
        return {
            "machines": one("SELECT COUNT(*) FROM meta"),
            "notes": one("SELECT COUNT(*) FROM meta WHERE notes != ''"),
            "modules": one("SELECT COUNT(*) FROM meta WHERE module != ''"),
            "ips": one("SELECT COUNT(*) FROM iface_ip"),
        }


def restore(data: bytes) -> dict[str, int]:
    """Sustituye la base de datos por una copia descargada antes. Comprueba que
    sea de Hangar; la actual se guarda al lado por si acaso."""
    import tempfile
    if not data.startswith(b"SQLite format 3\x00"):
        raise ValueError("Ese fichero no es una copia de Hangar (no es una base de datos SQLite).")
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp) / "nueva.db"
        candidate.write_bytes(data)
        try:
            conn = sqlite3.connect(candidate)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            conn.execute("PRAGMA integrity_check").fetchone()
            conn.close()
        except sqlite3.DatabaseError as e:
            raise ValueError(f"El fichero está dañado: {e}") from e
        if "meta" not in tables:
            raise ValueError("Ese fichero no es una copia de Hangar (no tiene sus tablas).")
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        if DB_PATH.exists():
            shutil.copy2(DB_PATH, DB_PATH.with_name("hangar.antes-de-restaurar.db"))
        src = sqlite3.connect(candidate)
        dst = sqlite3.connect(DB_PATH)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
    with _ready_lock:
        _ready.discard(DB_PATH)          # que se apliquen las migraciones a la restaurada
    return stats()
