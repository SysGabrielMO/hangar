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
