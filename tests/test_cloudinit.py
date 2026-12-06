"""Recetas de cloud-init: lo que se marca en el formulario se convierte en YAML."""
import pytest
yaml = pytest.importorskip("yaml")

from hangar import cloudinit


def test_recipes_combine_into_valid_yaml(tmp_path, monkeypatch):
    monkeypatch.setattr(cloudinit.Path, "home", lambda: tmp_path)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAA yo@portatil\n")
    text = cloudinit.build(["user", "apache", "php", "update", "madrid", "docker"],
                           image="Debian 13 Trixie", user="gabriel", hostname="web1")
    assert text.startswith("#cloud-config\n")
    data = yaml.safe_load(text)
    assert data["hostname"] == "web1" and data["timezone"] == "Europe/Madrid"
    user = data["users"][1]
    assert user["name"] == "gabriel" and user["ssh_authorized_keys"] == ["ssh-ed25519 AAAA yo@portatil"]
    assert user["groups"] == "sudo"
    assert {"apache2", "libapache2-mod-php", "docker.io"} <= set(data["packages"])
    assert "usermod -aG docker gabriel" in data["runcmd"]
    assert data["package_upgrade"] is True


def test_rocky_gets_its_own_package_names():
    data = yaml.safe_load(cloudinit.build(["apache", "tools"], image="Rocky Linux 9"))
    assert "httpd" in data["packages"] and "bind-utils" in data["packages"]
    assert "systemctl enable --now httpd" in data["runcmd"]
    assert data["package_update"] is True


def test_nothing_marked_is_no_cloud_init_and_bad_users_are_refused():
    assert cloudinit.build([]) == "" and cloudinit.build(["nada"]) == ""
    with pytest.raises(ValueError, match="no válido"):
        cloudinit.build(["user"], user="Root; rm -rf")


def test_preview_api(client):
    r = client.get("/api/cloud-init", params=[("recipe", "nginx"), ("image", "Ubuntu 24.04"),
                                               ("name", "srv")])
    assert r.status_code == 200 and "  - nginx" in r.json()["text"] and "hostname: srv" in r.json()["text"]
    assert client.get("/api/cloud-init", params=[("recipe", "user"), ("user", "MAL MAL")]).status_code == 400
