"""Páginas de OpenStack (lo de Horizon) con una nube simulada que apunta cada llamada."""
from types import SimpleNamespace as NS

import pytest

from hangar import openstack_ui
from hangar.drivers import DRIVERS
from hangar.drivers.base import DriverError
from hangar.drivers.openstack_driver import OpenStackDriver

SRV = "11111111-2222-3333-4444-555555555555"


class Service:
    """Un servicio del SDK (network, compute…): las listas salen de `data` y
    el resto de llamadas se apuntan en `calls` y devuelven lo que diga `returns`."""

    def __init__(self, calls, data, returns):
        self._calls, self._data, self._returns = calls, data, returns

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self._calls.append((name, args, kwargs))
            if name in self._data:
                value = self._data[name]
                return value(*args, **kwargs) if callable(value) else list(value)
            result = self._returns.get(name, NS(id="nuevo", name=kwargs.get("name", "x")))
            if isinstance(result, Exception):
                raise result
            return result
        return call


def make_cloud():
    calls = []
    sg = NS(id="sg1", name="web", description="")
    default = NS(id="sg0", name="default", description="")
    rule = NS(id="r1", security_group_id="sg1", direction="ingress", ether_type="IPv4", protocol="tcp",
              port_range_min=22, port_range_max=22, remote_ip_prefix="0.0.0.0/0", remote_group_id=None)
    ext = NS(id="ext", name="ext-net", is_router_external=True, is_shared=False, project_id="otro", subnet_ids=["s0"])
    lan = NS(id="lan", name="Red_Intra", is_router_external=False, is_shared=False, project_id="p1", subnet_ids=["s1"])
    s1 = NS(id="s1", name="intra", cidr="172.16.0.0/16", network_id="lan", gateway_ip=None,
            is_dhcp_enabled=True, dns_nameservers=[])
    port = NS(id="port1", device_id=SRV, device_owner="compute:nova", network_id="lan",
              fixed_ips=[{"subnet_id": "s1", "ip_address": "172.16.0.5"}])
    rport = NS(id="port2", device_id="rt", device_owner="network:router_interface", network_id="lan",
               fixed_ips=[{"subnet_id": "s1", "ip_address": "172.16.0.1"}])
    data = {
        "network": {
            "security_groups": [sg, default], "security_group_rules": [rule],
            "networks": [ext, lan], "subnets": [s1, NS(id="s0", name="ext", cidr="172.22.0.0/16", network_id="ext",
                                                       gateway_ip="172.22.0.1", is_dhcp_enabled=False, dns_nameservers=[])],
            "ports": lambda **q: [p for p in (port, rport) if not q or p.device_id == q.get("device_id")],
            "ips": [NS(id="f1", floating_ip_address="172.22.200.9", floating_network_id="ext",
                       port_id=None, fixed_ip_address=None)],
            "routers": [NS(id="rt", name="RouterProyecto", status="ACTIVE",
                           external_gateway_info={"network_id": "ext", "external_fixed_ips": [{"ip_address": "172.22.201.1"}]})],
        },
        "compute": {"keypairs": [NS(name="gabriel", type="ssh", fingerprint="aa:bb")]},
        "block_storage": {"volumes": [NS(id="v1", name="datos", size=1, status="available", attachments=[],
                                         is_bootable="false", description="")]},
        "image": {"images": [NS(id="img1", name="Debian 13", status="active", size=2**30, visibility="public",
                                min_disk=0, created_at="2026-11-01T10:00:00Z", owner="otro", properties={})]},
    }
    returns = {
        "network": {"get_security_group": sg, "get_router": NS(id="rt", name="RouterProyecto"),
                    "get_network": lan, "get_subnet": s1,
                    "get_ip": NS(id="f1", floating_ip_address="172.22.200.9"),
                    "update_ip": NS(floating_ip_address="172.22.200.9"),
                    "create_ip": NS(floating_ip_address="172.22.200.10"),
                    "create_network": NS(id="newnet", name="x")},
        "compute": {"get_server": NS(id=SRV, name="web"), "create_keypair": NS(name="k", private_key="PRIVADA")},
        "block_storage": {"get_volume": NS(id="v1", name="datos", size=1, attachments=[])},
        "image": {"get_image": NS(id="img1", name="mia", owner="p1")},
    }
    cloud = NS(calls=calls, current_project_id="p1")
    for svc in data:
        setattr(cloud, svc, Service(calls, data[svc], returns[svc]))
    return cloud


@pytest.fixture
def os_cloud(monkeypatch):
    driver = OpenStackDriver()
    cloud = make_cloud()
    driver._conn = cloud
    monkeypatch.setattr(driver, "_servers", lambda: [NS(id=SRV, name="web", status="ACTIVE",
                                                        security_groups=[{"name": "web"}])])
    monkeypatch.setitem(DRIVERS, "openstack", driver)
    monkeypatch.setattr(openstack_ui, "_prefetch", lambda d, c: None)   # sin hilos sueltos
    monkeypatch.setattr(openstack_ui, "_live", set())
    return cloud


def called(cloud, name):
    return [(a, k) for n, a, k in cloud.calls if n == name]


def post(client, path, **data):
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    return response.headers["location"]


@pytest.mark.parametrize("section, text", [
    ("security-groups", "0.0.0.0/0"), ("floating-ips", "172.22.200.9"), ("volumes", "datos"),
    ("networks", "172.16.0.0/16"), ("routers", "RouterProyecto"), ("keypairs", "aa:bb"),
    ("images", "Debian 13"),
])
def test_every_page_renders(client, os_cloud, section, text):
    page = client.get(f"/openstack/{section}")
    assert page.status_code == 200 and text in page.text


def test_lists_are_reused_between_sections_until_an_action(client, os_cloud):
    client.get("/openstack/routers")
    client.get("/openstack/networks")            # redes, subredes y puertos ya estaban
    assert len(called(os_cloud, "networks")) == 1 and len(called(os_cloud, "ports")) == 1
    post(client, "/openstack/routers/create", name="nuevo")
    client.get("/openstack/routers")             # tras una acción se vuelve a preguntar
    assert len(called(os_cloud, "routers")) == 2


def test_busy_volumes_are_always_read_fresh(client, os_cloud, monkeypatch):
    vol = NS(id="v2", name="nuevo", size=1, status="creating", attachments=[], is_bootable="false", description="")
    monkeypatch.setitem(os_cloud.block_storage._data, "volumes", [vol])
    client.get("/openstack/volumes")
    client.get("/openstack/volumes")
    assert len(called(os_cloud, "volumes")) == 2
    vol.status = "available"
    client.get("/openstack/volumes")
    client.get("/openstack/volumes")             # ya quieto: vuelve a guardarse
    assert len(called(os_cloud, "volumes")) == 3


def test_prefetch_warms_every_section(os_cloud):
    d = DRIVERS["openstack"]
    openstack_ui._lists(d, os_cloud, *openstack_ui.LISTERS)
    assert all("ui:" + n in d._catalog for n in openstack_ui.LISTERS)


def test_pages_without_openstack_go_to_the_guide(client, monkeypatch):
    monkeypatch.delitem(DRIVERS, "openstack", raising=False)
    assert client.get("/openstack/volumes", follow_redirects=False).headers["location"] == "/status#openstack"


def test_sidebar_lists_the_openstack_sections(client, os_cloud):
    page = client.get("/openstack/routers").text
    for href in ("/openstack/networks", "/openstack/security-groups", "/openstack/floating-ips",
                 "/openstack/volumes", "/openstack/keypairs", "/openstack/images"):
        assert f'href="{href}"' in page


# --- Grupos de seguridad ---

def test_security_group_rule_presets_and_custom(client, os_cloud):
    post(client, "/openstack/security-groups/sg1/rules", preset="http", remote="0.0.0.0/0", direction="ingress")
    post(client, "/openstack/security-groups/sg1/rules", preset="custom", protocol="udp",
         port_from="5000", port_to="5010", remote="10.0.0.0/24", direction="ingress")
    http, custom = [k for _, k in called(os_cloud, "create_security_group_rule")]
    assert (http["protocol"], http["port_range_min"], http["port_range_max"]) == ("tcp", 80, 80)
    assert (custom["protocol"], custom["port_range_min"], custom["port_range_max"],
            custom["remote_ip_prefix"]) == ("udp", 5000, 5010, "10.0.0.0/24")


@pytest.mark.parametrize("data, message", [
    ({"preset": "custom", "protocol": "tcp", "port_from": "70000"}, "65535"),
    ({"preset": "custom", "protocol": "tcp", "port_from": "90", "port_to": "80"}, "menor"),
    ({"preset": "ssh", "remote": "no-es-una-red"}, "Origen"),
    ({"preset": "nope"}, "tipo de regla"),
])
def test_security_group_rule_validation(client, os_cloud, data, message):
    location = post(client, "/openstack/security-groups/sg1/rules", **({"remote": "0.0.0.0/0"} | data))
    assert "error=" in location and message.lower() in client.get(location).text.lower()
    assert not called(os_cloud, "create_security_group_rule")


def test_default_group_cannot_be_deleted(client, os_cloud, monkeypatch):
    os_cloud.network._returns["get_security_group"] = NS(id="sg0", name="default")
    assert "error=" in post(client, "/openstack/security-groups/sg0/delete")
    assert not called(os_cloud, "delete_security_group")


def test_apply_and_remove_group_on_an_instance(client, os_cloud):
    post(client, "/openstack/security-groups/sg1/servers", server_id=SRV, action="add")
    post(client, "/openstack/security-groups/sg1/servers", server_id=SRV, action="remove")
    assert called(os_cloud, "add_security_group_to_server") and called(os_cloud, "remove_security_group_from_server")


# --- IPs flotantes, volúmenes ---

def test_floating_ip_lifecycle(client, os_cloud):
    assert "172.22.200.10" in post(client, "/openstack/floating-ips/allocate", network_id="ext")
    post(client, "/openstack/floating-ips/f1/associate", port_id="port1")
    post(client, "/openstack/floating-ips/f1/disassociate")
    post(client, "/openstack/floating-ips/f1/release")
    updates = [k["port_id"] for _, k in called(os_cloud, "update_ip")]
    assert updates == ["port1", None] and called(os_cloud, "delete_ip")


def test_volume_actions_and_checks(client, os_cloud):
    post(client, "/openstack/volumes/create", name="datos2", size="2", image_id="")
    assert called(os_cloud, "create_volume")[0][1] == {"name": "datos2", "size": 2, "description": ""}
    assert "error=" in post(client, "/openstack/volumes/create", name="x", size="0")
    post(client, "/openstack/volumes/v1/attach", server_id=SRV)
    assert called(os_cloud, "create_volume_attachment")[0][1] == {"volume_id": "v1"}
    assert "error=" in post(client, "/openstack/volumes/v1/extend", size="1")       # no es mayor
    post(client, "/openstack/volumes/v1/extend", size="5")
    assert called(os_cloud, "extend_volume")[0][0][1] == 5
    post(client, "/openstack/volumes/v1/delete")
    assert called(os_cloud, "delete_volume")


def test_attached_volume_is_not_deleted(client, os_cloud):
    os_cloud.block_storage._returns["get_volume"] = NS(id="v1", name="datos", size=1,
                                                       attachments=[{"server_id": SRV}])
    assert "error=" in post(client, "/openstack/volumes/v1/delete")
    assert not called(os_cloud, "delete_volume")


# --- Redes, subredes y routers ---

def test_network_is_created_with_its_subnet(client, os_cloud):
    post(client, "/openstack/networks/create", name="Red_DMZ", cidr="192.168.0.0/24", dhcp="1",
         dns="1.1.1.1 8.8.8.8", gateway="192.168.0.254")
    subnet = called(os_cloud, "create_subnet")[0][1]
    assert subnet == {"network_id": "newnet", "name": "Red_DMZ-subred", "cidr": "192.168.0.0/24",
                      "ip_version": 4, "enable_dhcp": True, "gateway_ip": "192.168.0.254",
                      "dns_nameservers": ["1.1.1.1", "8.8.8.8"]}


@pytest.mark.parametrize("data", [
    {"name": "x", "cidr": "10.0.0.0/40"},
    {"name": "x", "cidr": "10.0.0.0/24", "gateway": "10.9.9.9"},
    {"name": "x", "cidr": "10.0.0.0/24", "dns": "no-es-ip"},
])
def test_bad_networks_are_refused_before_touching_the_cloud(client, os_cloud, data):
    assert "error=" in post(client, "/openstack/networks/create", **data)
    assert not called(os_cloud, "create_network")


def test_failed_subnet_undoes_the_network(client, os_cloud):
    os_cloud.network._returns["create_subnet"] = RuntimeError("Overlapping CIDR")
    assert "error=" in post(client, "/openstack/networks/create", name="x", cidr="10.0.0.0/24")
    assert called(os_cloud, "delete_network")


def test_router_actions(client, os_cloud):
    post(client, "/openstack/routers/create", name="R1", external="ext")
    assert called(os_cloud, "create_router")[0][1] == {"name": "R1", "external_gateway_info": {"network_id": "ext"}}
    post(client, "/openstack/routers/rt/interfaces", subnet_id="s1")
    post(client, "/openstack/routers/rt/gateway", network_id="")
    assert called(os_cloud, "update_router")[0][1] == {"external_gateway_info": {}}
    post(client, "/openstack/routers/rt/delete")
    # antes de borrarlo le quita sus interfaces
    names = [n for n, _, _ in os_cloud.calls]
    assert names.index("remove_interface_from_router") < names.index("delete_router")


# --- Claves e imágenes ---

def test_keypair_import_and_create(client, os_cloud, monkeypatch, tmp_path):
    monkeypatch.setattr(openstack_ui.Path, "home", lambda: tmp_path)
    assert "error=" in post(client, "/openstack/keypairs/import", name="k", public_key="hola")
    post(client, "/openstack/keypairs/import", name="k", public_key="ssh-ed25519 AAAAC3Nza yo@pc")
    assert called(os_cloud, "create_keypair")[0][1] == {"name": "k", "public_key": "ssh-ed25519 AAAAC3Nza yo@pc"}

    post(client, "/openstack/keypairs/create", name="nueva")
    pem = tmp_path / ".ssh" / "nueva.pem"
    assert pem.read_text() == "PRIVADA" and oct(pem.stat().st_mode & 0o777) == "0o600"
    assert "error=" in post(client, "/openstack/keypairs/create", name="nueva")      # no pisa la que ya hay


def test_only_own_images_can_be_deleted(client, os_cloud):
    post(client, "/openstack/images/img1/delete")
    assert called(os_cloud, "delete_image")
    os_cloud.image._returns["get_image"] = NS(id="img2", name="Debian", owner="otro")
    os_cloud.calls.clear()
    assert "error=" in post(client, "/openstack/images/img2/delete")
    assert not called(os_cloud, "delete_image")


def test_snapshot_of_an_instance_from_the_images_page(client, os_cloud):
    post(client, "/openstack/images/snapshot", server_id=SRV, name="web-lista")
    assert called(os_cloud, "create_server_image")[0][0][1] == "web-lista"


def test_cross_site_posts_are_refused(client, os_cloud):
    response = client.post("/openstack/volumes/v1/delete", headers={"Origin": "https://evil.example"},
                           follow_redirects=False)
    assert response.status_code == 403 and not called(os_cloud, "delete_volume")


# --- Snapshots de una instancia (pestaña Snapshots) ---

@pytest.fixture
def snap_driver(monkeypatch):
    from hangar.drivers import openstack_driver
    monkeypatch.setattr(openstack_driver.time, "sleep", lambda s: None)
    driver = OpenStackDriver()
    cloud = make_cloud()
    snap = NS(id="i9", name="antes", status="active", size=2**30, created_at="2026-12-01T10:00:00Z",
              instance_uuid=SRV, properties={"description": "limpia"}, owner="p1")   # como en esta nube
    other = NS(id="i8", name="de-otra", status="active", size=1, created_at="2026-12-01T09:00:00Z",
               properties={"instance_uuid": "otra"}, owner="p1")
    cloud.image._data["images"] = [snap, other]
    cloud.image._returns["get_image"] = snap
    cloud.compute._returns["get_server"] = NS(id=SRV, name="web", status="ACTIVE", task_state=None)
    cloud.compute._returns["create_server_image"] = NS(id="i10")
    driver._conn = cloud
    monkeypatch.setattr(driver, "_server", lambda mid: NS(id=SRV, name="web", status="SHUTOFF"))
    return driver, cloud


def test_snapshots_are_this_instances_images(snap_driver):
    driver, _ = snap_driver
    [snap] = driver.snapshots(SRV)
    assert (snap.name, snap.description, snap.created) == ("antes", "limpia", "2026-12-01 10:00")


def test_create_restore_and_delete_snapshot(snap_driver):
    driver, cloud = snap_driver
    lines = []
    driver.create_snapshot(SRV, "nuevo", "", lines.append)
    assert called(cloud, "create_server_image")[0][0][1] == "nuevo" and any("listo" in l for l in lines)
    with pytest.raises(DriverError, match="Ya hay"):
        driver.create_snapshot(SRV, "antes", "", lines.append)

    driver.revert_snapshot(SRV, "antes", lines.append)
    assert called(cloud, "rebuild_server")[0][0][1] == "i9"          # se reconstruye desde esa imagen
    with pytest.raises(DriverError, match="No existe"):
        driver.revert_snapshot(SRV, "de-otra", lines.append)        # no se cuela la de otra instancia

    driver.delete_snapshot(SRV, "antes", lines.append)
    assert called(cloud, "delete_image")


def test_pages_answer_at_once_when_the_cloud_is_known_to_be_down(client, os_cloud):
    import time
    driver = DRIVERS["openstack"]
    driver._list_error = (time.monotonic(), "No se puede conectar con OpenStack: ¿hay conexión?")
    os_cloud.calls.clear()
    page = client.get("/openstack/volumes").text
    assert "No se puede conectar con OpenStack" in page
    assert not os_cloud.calls                                # ni lo intenta
    assert driver.quota(wait=True) is None
