"""Datos fuera del repositorio, copia de seguridad y página de estado."""
import sqlite3

import pytest

from hangar import db, health


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "datos" / "hangar.db")
    return tmp_path


def test_data_dir_is_outside_the_repository(monkeypatch, tmp_path):
    monkeypatch.delenv("HANGAR_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert db._data_dir() == tmp_path / "hangar"
    monkeypatch.setenv("HANGAR_DATA_DIR", "~/otra")
    assert str(db._data_dir()).endswith("/otra")


def test_legacy_database_is_moved_once(tmp_path):
    legacy = tmp_path / "repo" / "data" / "hangar.db"
    legacy.parent.mkdir(parents=True)
    conn = sqlite3.connect(legacy)
    conn.execute("CREATE TABLE meta (kind, id, notes)")
    conn.execute("INSERT INTO meta VALUES ('kvm', 'a', 'mis notas')")
    conn.commit()
    conn.close()
    new = tmp_path / "share" / "hangar.db"

    assert "movidos" in db.migrate_legacy(new, legacy)
    assert sqlite3.connect(new).execute("SELECT notes FROM meta").fetchone() == ("mis notas",)
    assert not legacy.exists() and legacy.with_name("hangar.db.movida").exists()
    assert db.migrate_legacy(new, legacy) == ""          # ya hecho: no toca nada


def test_legacy_database_never_overwrites_the_new_one(tmp_path):
    legacy, new = tmp_path / "old.db", tmp_path / "new.db"
    legacy.write_bytes(b"vieja")
    new.write_bytes(b"nueva")
    assert db.migrate_legacy(new, legacy) == ""
    assert new.read_bytes() == b"nueva" and legacy.exists()


def test_backup_and_restore_round_trip(tmp_db):
    db.save_meta("kvm", "a", "web", "notas importantes", "", "ASO")
    copy = db.backup_bytes()
    db.save_meta("kvm", "a", "otra", "", "", "")
    stats = db.restore(copy)
    assert stats["notes"] == 1
    assert db.get_meta("kvm", "a").notes == "notas importantes"
    assert (db.DB_PATH.parent / "hangar.antes-de-restaurar.db").exists()


@pytest.mark.parametrize("data, message", [
    (b"hola", "no es una base de datos"),
    (b"SQLite format 3\x00" + b"\x00" * 100, "dañado|no tiene sus tablas"),
])
def test_restore_rejects_files_that_are_not_hangar_backups(tmp_db, data, message):
    db.save_meta("kvm", "a", "", "sigue aquí", "", "")
    with pytest.raises(ValueError, match=message):
        db.restore(data)
    assert db.get_meta("kvm", "a").notes == "sigue aquí"


def test_settings_are_saved_and_deleted_with_the_machine(tmp_db):
    db.set_setting("openstack", "x", "ssh_user", "gabriel")
    assert db.get_setting("openstack", "x", "ssh_user", "debian") == "gabriel"
    db.delete_meta("openstack", "x")
    assert db.get_setting("openstack", "x", "ssh_user", "debian") == "debian"


def test_status_page_lists_every_area(client, tmp_db, monkeypatch):
    monkeypatch.setattr(health, "list_all", lambda: ([], {"docker": "Docker no responde"}))
    page = client.get("/status").text
    for title in ("Versión de Hangar", "Tus datos", "KVM", "LXC", "Docker", "OpenStack"):
        assert title in page
    assert "Docker no responde" in page
    assert "/status/backup.db" in page


def test_backup_download_and_restore_routes(client, tmp_db):
    db.save_meta("kvm", "a", "", "copia", "", "")
    response = client.get("/status/backup.db")
    assert response.headers["content-disposition"].startswith('attachment; filename="hangar-')
    db.save_meta("kvm", "a", "", "", "", "")
    back = client.post("/status/restore", files={"file": ("h.db", response.content)},
                       follow_redirects=False)
    assert "msg=" in back.headers["location"]
    assert db.get_meta("kvm", "a").notes == "copia"
    bad = client.post("/status/restore", files={"file": ("h.db", b"nada")}, follow_redirects=False)
    assert "error=" in bad.headers["location"]


def test_restore_is_protected_against_other_websites(client, tmp_db):
    response = client.post("/status/restore", files={"file": ("h.db", b"x")},
                           headers={"Origin": "https://evil.example"}, follow_redirects=False)
    assert response.status_code == 403


@pytest.mark.parametrize("remote, ancestor, state", [
    ("aaa", True, "current"), ("bbb", False, "behind"), ("bbb", True, "ahead"), ("", True, "unknown"),
])
def test_remote_version_states(monkeypatch, remote, ancestor, state):
    monkeypatch.setattr(health, "local_version", lambda: {"repo": True, "head": "aaa"})
    monkeypatch.setattr(health, "_run", lambda cmd, timeout=5: (0, f"{remote}\trefs/heads/main") if remote else (1, "sin red"))
    monkeypatch.setattr(health, "_git", lambda *a, **k: (0 if ancestor else 1, ""))
    assert health.remote_version(force=True)["state"] == state


def test_wrong_origin_is_reported_with_the_fix(monkeypatch):
    monkeypatch.setattr(health, "local_version", lambda: {
        "repo": True, "short": "abc1234", "subject": "x", "date": "hoy", "dirty": False,
        "origin": "https://github.com/otro/hangar.git", "branch": "main", "head": "abc"})
    origin = next(c for c in health._version_checks() if c.title == "Repositorio de origen")
    assert origin.status == "warn"
    assert any("set-url origin https://github.com/SysGabrielMO/hangar.git" in f for f in origin.fix)


@pytest.mark.parametrize("url, official", [
    ("https://github.com/SysGabrielMO/hangar.git", True),
    ("git@github.com:SysGabrielMO/hangar.git", True),
    ("https://github.com/sysgabrielmo/hangar", True),
    ("https://github.com/ismael/hangar.git", False),
    ("https://github.com/SysGabrielMO/hangar-fork.git", False),
])
def test_official_repo_in_any_url_form(url, official):
    assert health._is_official(url) is official


# --- Guía para activar OpenStack -------------------------------------------------

def test_openstack_guide_marks_what_is_already_done(monkeypatch, tmp_path):
    monkeypatch.setattr(health.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("HANGAR_OPENSTACK", raising=False)
    monkeypatch.delitem(health.DRIVERS, "openstack", raising=False)
    monkeypatch.setattr(health.importlib.util, "find_spec", lambda name: None)  # sin openstacksdk
    steps = health.openstack_guide()
    assert [s.done for s in steps] == [False] * 6
    assert any("python3-openstackclient" in c for c in steps[0].commands)
    assert steps[1].link.endswith("/project/api_access/")

    cfg = tmp_path / ".config" / "openstack" / "clouds.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("clouds:\n  openstack:\n    auth:\n      username: x\n")
    steps = health.openstack_guide()
    assert [s.done for s in steps[:4]] == [False, True, False, True]   # falta la contraseña


def test_openstack_guide_disappears_when_it_works_or_is_switched_off(monkeypatch):
    monkeypatch.setitem(health.DRIVERS, "openstack", object())
    assert health.openstack_guide() is None
    monkeypatch.delitem(health.DRIVERS, "openstack")
    monkeypatch.setenv("HANGAR_OPENSTACK", "0")
    assert health.openstack_guide() is None


def test_new_machine_page_points_to_the_guide_without_openstack(client, monkeypatch):
    monkeypatch.delitem(health.DRIVERS, "openstack", raising=False)
    page = client.get("/new/docker").text
    assert 'href="/status#openstack" class="kind-tab setup"' in page


# --- Botón «Actualizar» ------------------------------------------------------------

def _fake_repo(monkeypatch, heads, pull):
    """heads: commits que va devolviendo rev-parse; pull: (código, salida) de git pull."""
    calls, seen = [], list(heads)

    def git(*args, timeout=5):
        calls.append(args)
        if args[0] == "pull":
            return pull
        if args[:2] == ("rev-parse", "HEAD"):
            return 0, seen.pop(0) if len(seen) > 1 else seen[0]
        if args[:2] == ("rev-parse", "--abbrev-ref"):
            return 0, "main"
        return 0, ""
    monkeypatch.setattr(health, "_git", git)
    return calls


def test_update_pulls_fast_forward_from_the_official_repo(monkeypatch):
    calls = _fake_repo(monkeypatch, ["a" * 40, "b" * 40], (0, "Fast-forward"))
    lines = []
    health.update(lines.append)
    pull = next(c for c in calls if c[0] == "pull")
    assert pull == ("pull", "--ff-only", "https://github.com/SysGabrielMO/hangar.git", "main")
    assert any("Reiniciando Hangar" in line or "vuelve a abrirlo" in line for line in lines)


@pytest.mark.parametrize("output, message", [
    ("error: Your local changes to the following files would be overwritten by merge", "git stash"),
    ("fatal: Not possible to fast-forward, aborting.", "commits propios"),
    ("fatal: unable to access 'https://github.com/': Could not resolve host", "sin conexión"),
])
def test_update_explains_why_it_could_not(monkeypatch, output, message):
    _fake_repo(monkeypatch, ["a" * 40], (1, output))
    with pytest.raises(health.DriverError, match=message):
        health.update(lambda line: None)


def test_update_route_runs_as_a_task(client, monkeypatch):
    monkeypatch.setattr(health, "update", lambda log: log("hecho") or "")
    response = client.post("/status/update", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/jobs/")


def test_update_button_is_on_the_status_page(client, tmp_db, monkeypatch):
    monkeypatch.setattr(health, "list_all", lambda: ([], {}))
    page = client.get("/status").text
    assert 'action="/status/update"' in page



# --- Código nuevo sin cargar y reinicio ----------------------------------------------

def test_version_state_notices_new_code_and_launcher_changes(monkeypatch, tmp_path):
    from hangar import version
    code, launcher = tmp_path / "hangar", tmp_path / "requirements.txt"
    code.mkdir()
    (code / "main.py").write_text("v1")
    launcher.write_text("fastapi")
    monkeypatch.setattr(version, "CODE", [code])
    monkeypatch.setattr(version, "LAUNCHER", [launcher])
    monkeypatch.setattr(version, "STARTED_CODE", version._code())
    monkeypatch.setattr(version, "STARTED_LAUNCHER", version._launcher())
    monkeypatch.setattr(version, "_cache", (0.0, {}))
    assert version.state()["stale"] is False

    (code / "main.py").write_text("v2 más larga")
    monkeypatch.setattr(version, "_cache", (0.0, {}))
    assert version.state() | {"can_restart": True} == {"stale": True, "full": False, "can_restart": True}

    launcher.write_text("fastapi\nnueva-libreria")
    monkeypatch.setattr(version, "_cache", (0.0, {}))
    assert version.state()["full"] is True


def test_restart_route(client, monkeypatch):
    from hangar import main, version
    calls = []
    monkeypatch.setattr(version, "restart_soon", lambda delay=0.6: calls.append(delay))
    monkeypatch.setattr(version, "state", lambda: {"stale": True, "full": False, "can_restart": True})
    assert client.post("/restart").json() == {"restarting": True} and calls
    monkeypatch.setattr(version, "state", lambda: {"stale": True, "full": True, "can_restart": True})
    response = client.post("/restart")
    assert response.status_code == 409 and "cierra Hangar" in response.json()["detail"]


def test_update_banner_only_when_there_is_new_code(client, monkeypatch, tmp_db):
    from hangar import version
    monkeypatch.setattr(health, "list_all", lambda: ([], {}))
    monkeypatch.setattr(version, "state", lambda: {"stale": False, "full": False, "can_restart": True})
    assert 'id="update-banner" hidden' in client.get("/status").text
    monkeypatch.setattr(version, "state", lambda: {"stale": True, "full": False, "can_restart": True})
    page = client.get("/status").text
    assert 'id="update-banner" hidden' not in page
    assert "Reiniciar Hangar" in page


def test_version_news_lists_what_is_coming(client, monkeypatch):
    calls = []

    def git(*args, **kwargs):
        calls.append(args[0])
        return (0, "OpenStack: más rápido\nRecetas de cloud-init\n") if args[0] == "log" else (0, "")
    monkeypatch.setattr(health, "remote_version", lambda force=False: {"state": "behind", "remote": "bbb1234"})
    monkeypatch.setattr(health, "local_version", lambda: {"repo": True, "branch": "main"})
    monkeypatch.setattr(health, "_git", git)
    monkeypatch.setattr(health, "_news_cache", ("", []))
    data = client.get("/api/version/news").json()
    assert data["changes"] == ["OpenStack: más rápido", "Recetas de cloud-init"] and data["can_update"]
    client.get("/api/version/news")
    assert calls.count("fetch") == 1                 # lo de esa versión ya se bajó


def test_version_news_when_up_to_date_or_on_another_branch(client, monkeypatch):
    monkeypatch.setattr(health, "remote_version", lambda force=False: {"state": "current"})
    assert "changes" not in client.get("/api/version/news").json()
    monkeypatch.setattr(health, "remote_version", lambda force=False: {"state": "behind", "remote": "ccc"})
    monkeypatch.setattr(health, "local_version", lambda: {"repo": True, "branch": "pruebas"})
    monkeypatch.setattr(health, "incoming_changes", lambda remote: [])
    assert client.get("/api/version/news").json()["can_update"] is False


def test_every_page_has_the_update_dialog(client):
    page = client.get("/status").text
    assert 'id="update-dialog"' in page and 'action="/status/update"' in page
