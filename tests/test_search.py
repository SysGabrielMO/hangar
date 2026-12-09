"""Buscador global (Ctrl+K)."""
from types import SimpleNamespace as NS

from hangar import search
from hangar.drivers import DRIVERS
from hangar.drivers.base import Machine


def test_index_has_sections_modules_machines_and_networks(client, monkeypatch):
    monkeypatch.setattr(search, "list_all", lambda: ([Machine("kvm", "uuid-1", "srv-web", "running",
                                                              ips=["192.168.122.5"])], {}))
    monkeypatch.setattr(search, "_local_networks",
                        lambda: [search._item("default", "/networks#net-libvirt-default", "Red", "libvirt")])
    items = client.get("/api/search-index").json()["items"]
    by_title = {i["t"]: i for i in items}
    assert by_title["Estado"]["u"] == "/status"
    assert by_title["Bases de Datos"]["u"] == "/?module=BBDD"
    machine = by_title["srv-web"]
    assert machine["u"] == "/m/kvm/uuid-1" and "192.168.122.5" in machine["s"] and "encendida" in machine["s"]
    assert by_title["default"]["g"] == "Red"


def test_slow_networks_do_not_block_the_index(client, monkeypatch):
    import time
    # Solo se mide la espera por las redes: lo demás, al instante (en CI no hay libvirt ni Docker)
    monkeypatch.setattr(search, "list_all", lambda: ([], {}))
    monkeypatch.setattr(search, "LOCAL_WAIT", 0.05)
    monkeypatch.setattr(search, "_local_networks", lambda: time.sleep(3) or [])
    started = time.monotonic()
    assert client.get("/api/search-index").status_code == 200
    assert time.monotonic() - started < 2


def test_openstack_part(client, monkeypatch):
    assert client.get("/api/search-index?part=openstack").json() == {"items": []}   # sin nube
    lists = {
        "networks": [NS(id="n1", name="Red_Intra", is_router_external=False)],
        "routers": [NS(id="r1", name="RouterProyecto")],
        "security_groups": [NS(id="g1", name="web", description="")],
        "volumes": [NS(id="v1", name="datos", size=2, status="available")],
        "images": [NS(id="i1", name="Debian 13", owner="p1")],
        "keypairs": [NS(name="gabriel")],
        "floating_ips": [NS(id="f1", floating_ip_address="172.22.200.9", port_id=None)],
    }
    driver = NS(offline_error=lambda: "", _c=lambda: NS(current_project_id="p1"))
    monkeypatch.setitem(DRIVERS, "openstack", driver)
    monkeypatch.setattr("hangar.openstack_ui._lists", lambda d, c, *names: lists)
    urls = {i["t"]: i["u"] for i in client.get("/api/search-index?part=openstack").json()["items"]}
    assert urls["RouterProyecto"] == "/openstack/routers#r-r1"
    assert urls["datos"] == "/openstack/volumes#v-v1"
    assert urls["172.22.200.9"] == "/openstack/floating-ips#f-f1"
    assert urls["Debian 13"] == "/openstack/images#i-i1"


def test_every_page_has_the_search_box(client):
    page = client.get("/status").text
    assert 'id="search-dialog"' in page and "js-open-search" in page
