"""Driver de OpenStack con una nube de mentira: nada sale de este equipo."""
import base64
from types import SimpleNamespace as NS

import pytest

from hangar import db, main
from hangar.drivers import DRIVERS, openstack_driver
from hangar.drivers.base import DriverError, Machine
from hangar.drivers.openstack_driver import OpenStackDriver

UUID = "4e55cc1b-e6fc-4cc4-bbfc-4394cd3c344e"


def server(**over):
    data = dict(
        id=UUID, name="web", status="ACTIVE", task_state=None, availability_zone="nova",
        created_at="2026-11-25T10:00:00Z", key_name="gabriel", fault=None,
        flavor={"original_name": "m1.normal", "vcpus": 1, "ram": 1024, "disk": 10},
        image={"id": "img-1"}, security_groups=[{"name": "default"}], attached_volumes=[],
        addresses={"Red de prueba": [
            {"addr": "10.0.0.5", "OS-EXT-IPS:type": "fixed", "OS-EXT-IPS-MAC:mac_addr": "fa:16:3e:00:00:01"},
            {"addr": "172.22.200.9", "OS-EXT-IPS:type": "floating"}]},
    )
    data.update(over)
    return NS(**data, to_dict=lambda computed=False: {"id": data["id"], "links": [], "name": data["name"]})


class FakeCloud:
    """Lo justo de openstacksdk para el driver."""

    def __init__(self, servers=()):
        self.servers = {s.id: s for s in servers}
        self.calls = []
        self.fips = [NS(floating_ip_address="172.22.200.9", port_id="port-1", id="fip-1")]
        self.volumes = {}
        nets = [NS(name="Red de prueba", id="net-1", is_router_external=False),
                NS(name="ext-net", id="net-ext", is_router_external=True)]
        flavors = [NS(name="m1.normal", id="f1", vcpus=1, ram=1024, disk=10),
                   NS(name="vol.mini", id="f2", vcpus=1, ram=512, disk=0)]
        images = [NS(id="img-1", name="Debian 13 Trixie")]
        self.limits = NS(instances=10, instances_used=3, total_cores=24, total_cores_used=3,
                         total_ram=24576, total_ram_used=3072)
        cloud = self

        class Compute:
            def servers(self, details=True):
                return list(cloud.servers.values())

            def get_server(self, sid):
                if sid not in cloud.servers:
                    raise type("NotFoundException", (Exception,), {})("no")
                return cloud.servers[sid]

            def find_server(self, sid, ignore_missing=True):
                return cloud.servers.get(sid) or next(
                    (s for s in cloud.servers.values() if s.name == sid), None)

            def flavors(self):
                return flavors

            def keypairs(self):
                return [NS(name="gabriel")]

            def create_keypair(self, name):
                cloud.calls.append(("keypair", name))
                return NS(name=name, private_key="PRIVADA")

            def get_limits(self):
                return NS(absolute=cloud.limits)

            def create_server(self, **kwargs):
                cloud.calls.append(("create", kwargs))
                new = server(id="11111111-2222-3333-4444-555555555555", name=kwargs["name"],
                             addresses={})
                cloud.servers[new.id] = new
                return new

            def delete_server(self, s):
                cloud.calls.append(("delete", s.id))
                cloud.servers.pop(s.id, None)

            def stop_server(self, s):
                cloud.calls.append(("stop", s.id))

            def start_server(self, s):
                cloud.calls.append(("start", s.id))

            def unpause_server(self, s):
                cloud.calls.append(("unpause", s.id))

            def update_server(self, s, name):
                cloud.calls.append(("rename", name))

            def create_console(self, s, console_type):
                return {"url": "https://nube.example/novnc/vnc_lite.html?path=x"}

        class Network:
            def networks(self):
                return nets

            def security_groups(self):
                return [NS(id="sg-default", name="default"), NS(id="sg-web", name="web")]

            def security_group_rules(self):
                return [NS(security_group_id="sg-default", direction="ingress", ether_type="IPv4",
                           protocol="tcp", port_range_min=22, port_range_max=22,
                           remote_ip_prefix="0.0.0.0/0", remote_group_id=None),
                        NS(security_group_id="sg-web", direction="ingress", ether_type="IPv4",
                           protocol="tcp", port_range_min=80, port_range_max=80,
                           remote_ip_prefix="0.0.0.0/0", remote_group_id=None)]

            def ips(self, port_id=None):
                return [f for f in cloud.fips if port_id is None or f.port_id == port_id]

            def ports(self, device_id):
                return [NS(id="port-1")]

            def create_ip(self, floating_network_id):
                ip = NS(floating_ip_address="172.22.201.1", port_id=None, id="fip-new")
                cloud.fips.append(ip)
                return ip

            def find_ip(self, address, ignore_missing=True):
                return next((f for f in cloud.fips if f.floating_ip_address == address), None)

            def update_ip(self, ip, port_id):
                cloud.calls.append(("fip", ip.floating_ip_address, port_id))
                ip.port_id = port_id

            def delete_ip(self, ip):
                cloud.calls.append(("release", ip.floating_ip_address))
                cloud.fips.remove(ip)

        class Image:
            def images(self, status=None):
                return images

            def find_image(self, name, ignore_missing=True):
                return next((i for i in images if name in (i.name, i.id)), None)

        class Storage:
            def find_volume(self, vid, ignore_missing=True):
                return cloud.volumes.get(vid)

            def delete_volume(self, vol):
                cloud.calls.append(("delete-volume", vol.id))
                cloud.volumes.pop(vol.id, None)

        self.compute, self.network, self.image, self.block_storage = (
            Compute(), Network(), Image(), Storage())


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    fake = FakeCloud([server()])
    driver = OpenStackDriver()
    driver._conn = fake
    monkeypatch.setattr(openstack_driver, "CLOUDINIT_DIR", tmp_path)
    monkeypatch.setattr(openstack_driver.time, "sleep", lambda s: None)
    return driver, fake


def test_disabled_when_asked_or_without_config(monkeypatch):
    monkeypatch.setenv("HANGAR_OPENSTACK", "0")
    assert openstack_driver.available() is False
    assert "openstack" not in DRIVERS          # conftest lo apaga: los tests no tocan la nube


def test_list_maps_state_resources_and_floating_ip_first(cloud):
    driver, fake = cloud
    fake.servers["x"] = server(id="x", name="parada", status="SHUTOFF")
    machines = {m.name: m for m in driver.list()}
    web = machines["web"]
    assert (web.state, web.vcpus, web.memory_mib) == ("running", 1, 1024)
    assert web.ips == ["172.22.200.9", "10.0.0.5"]
    assert dict(web.sections["General"])["Imagen"] == "Debian 13 Trixie"
    assert machines["parada"].state == "stopped"
    assert driver.ssh_hint(web) == "ssh debian@172.22.200.9"


def test_list_is_cached_and_actions_forget_it(cloud):
    driver, fake = cloud
    driver.list()
    fake.servers.clear()
    assert len(driver.list()) == 1             # de la caché
    driver._forget()
    assert driver.list() == []


def test_power_actions(cloud):
    driver, fake = cloud
    driver.stop(UUID)
    fake.servers[UUID].status = "PAUSED"
    driver._forget()
    driver.start(UUID)
    assert [c[0] for c in fake.calls] == ["stop", "unpause"]
    fake.servers[UUID].status = "ACTIVE"
    driver._forget()
    with pytest.raises(DriverError, match="Ya está encendida"):
        driver.start(UUID)


def test_prepare_create_validates(cloud):
    driver, fake = cloud
    base = {"name": "nueva", "image": "Debian 13 Trixie", "flavor": "m1.normal",
            "network": "Red de prueba", "security_groups": "default"}
    spec = driver.prepare_create(base)
    assert (spec["image_id"], spec["flavor_id"], spec["volume_size"]) == ("img-1", "f1", 0)
    for bad, message in [({"name": "web"}, "Ya existe"), ({"name": "con espacio"}, "no válido"),
                         ({"flavor": "vol.mini", "volume_size": "0"}, "volumen"),
                         ({"security_groups": "default,nope"}, "nope"),
                         ({"network": "otra"}, "red")]:
        with pytest.raises(DriverError, match=message):
            driver.prepare_create(base | bad)
    fake.limits.instances_used = 10
    with pytest.raises(DriverError, match="máximo de instancias"):
        driver.prepare_create(base)


def test_cloud_init_template_gets_the_instance_hostname(cloud):
    driver, _ = cloud
    (openstack_driver.CLOUDINIT_DIR / "web.yaml").write_text(
        "#cloud-config\nhostname: maquina1\nfqdn: maquina1.gabriel.org\npackages: [apache2]\n")
    text, source = driver._user_data({"cloud_init_template": "web.yaml", "fix_hostname": "1"}, "srv")
    assert source == "web.yaml"
    assert "hostname: srv\n" in text and "fqdn: srv.gabriel.org" in text
    # Sin marcar, se envía tal cual; y un texto propio sin cabecera la recibe
    text, _ = driver._user_data({"cloud_init_template": "web.yaml"}, "srv")
    assert "hostname: maquina1" in text
    text, _ = driver._user_data({"cloud_init": "packages: [nginx]"}, "srv")
    assert text.startswith("#cloud-config\n")
    with pytest.raises(DriverError, match="No existe la plantilla"):
        driver._user_data({"cloud_init_template": "../../etc/passwd"}, "srv")


def test_create_boots_from_volume_and_attaches_a_new_floating_ip(cloud):
    driver, fake = cloud
    spec = driver.prepare_create({"name": "nueva", "image": "Debian 13 Trixie", "flavor": "vol.mini",
                                  "volume_size": "5", "network": "Red de prueba",
                                  "security_groups": "default", "keypair": "gabriel",
                                  "floating_ip": "new", "cloud_init": "packages: [nginx]"})
    lines = []
    new_id = driver.create(spec, lines.append)
    kwargs = fake.calls[0][1]
    assert kwargs["block_device_mapping"][0]["volume_size"] == 5
    assert "image_id" not in kwargs
    assert base64.b64decode(kwargs["user_data"]).decode().startswith("#cloud-config")
    assert ("fip", "172.22.201.1", "port-1") in fake.calls
    assert new_id == "11111111-2222-3333-4444-555555555555"
    assert any("ssh debian@172.22.201.1" in line for line in lines)


def test_create_can_make_a_new_keypair_and_warns_when_ssh_is_closed(cloud, tmp_path, monkeypatch):
    driver, fake = cloud
    monkeypatch.setattr(openstack_driver.Path, "home", lambda: tmp_path)
    spec = driver.prepare_create({"name": "nueva", "image": "Debian 13 Trixie", "flavor": "m1.normal",
                                  "network": "Red de prueba", "security_groups": "web",
                                  "keypair": "new", "floating_ip": "new"})
    assert spec["keypair"] == "nueva-key" and spec["ssh_open"] is False
    lines = []
    driver.create(spec, lines.append)
    pem = tmp_path / ".ssh" / "nueva-key.pem"
    assert ("keypair", "nueva-key") in fake.calls and pem.read_text() == "PRIVADA"
    assert oct(pem.stat().st_mode & 0o777) == "0o600"
    assert fake.calls[1][1]["key_name"] == "nueva-key"
    assert any("puerto 22" in line for line in lines)
    assert any(f"ssh -i {pem} debian@172.22.201.1" in line for line in lines)
    # Con un grupo que abre el 22 no hay aviso; y el par no se pisa si ya existe el fichero
    spec = driver.prepare_create({"name": "otra", "image": "Debian 13 Trixie", "flavor": "m1.normal",
                                  "network": "Red de prueba", "security_groups": "web,default",
                                  "floating_ip": "new"})
    assert spec["ssh_open"] is True
    (tmp_path / ".ssh" / "otra-key.pem").write_text("x")
    with pytest.raises(DriverError, match="otra-key.pem"):
        driver.prepare_create({"name": "otra", "image": "Debian 13 Trixie", "flavor": "m1.normal",
                               "network": "Red de prueba", "keypair": "new"})


def test_create_fields_show_what_each_group_opens(cloud):
    driver, _ = cloud
    fields = {f.key: f for f in driver._create_fields()}
    assert fields["security_groups"].type == "checkboxes"
    assert ("default", "default — SSH (22)") in fields["security_groups"].options
    assert ("web", "web — 80") in fields["security_groups"].options
    assert ("new", "Crear una nueva (se guarda en ~/.ssh/<nombre>.pem)") in fields["keypair"].options


def test_recipes_become_cloud_init_without_javascript(cloud):
    driver, _ = cloud
    text, source = driver._user_data({"cloud_init_recipes": "apache,update", "image": "Rocky Linux 9"},
                                     "srv")
    assert source == "recetas de Hangar" and "  - httpd" in text and "package_upgrade: true" in text


def test_create_reports_an_error_build(cloud):
    driver, fake = cloud
    spec = driver.prepare_create({"name": "rota", "image": "Debian 13 Trixie", "flavor": "m1.normal",
                                  "network": "Red de prueba"})
    original = fake.compute.create_server

    def broken(**kwargs):
        s = original(**kwargs)
        s.status, s.fault = "ERROR", {"message": "Image has no associated data"}
        return s
    fake.compute.create_server = broken
    with pytest.raises(DriverError, match="Image has no associated data"):
        driver.create(spec, lambda text: None)


def test_delete_plan_and_delete_release_ips_and_volumes(cloud):
    driver, fake = cloud
    fake.servers[UUID].attached_volumes = [{"id": "vol-1"}]
    fake.volumes["vol-1"] = NS(id="vol-1", name="raiz", size=5, status="available")
    plan = driver.delete_plan(UUID)
    assert any("172.22.200.9" in item for item in plan.delete)
    assert any("raiz" in item for item in plan.keep)
    assert [f.key for f in plan.options] == ["release_ips", "delete_volumes"]

    notes = driver.delete(UUID, {"release_ips": "1", "delete_volumes": "1"})
    assert ("release", "172.22.200.9") in fake.calls
    assert ("delete-volume", "vol-1") in fake.calls
    assert UUID not in fake.servers
    assert any("borrada" in n for n in notes)


def test_delete_can_keep_the_floating_ip_and_volumes(cloud):
    driver, fake = cloud
    fake.servers[UUID].attached_volumes = [{"id": "vol-1"}]
    fake.volumes["vol-1"] = NS(id="vol-1", name="raiz", size=5, status="available")
    driver.delete(UUID, {})
    assert ("fip", "172.22.200.9", None) in fake.calls       # desasociada, no liberada
    assert "vol-1" in fake.volumes


def test_network_tab_has_no_ip_change_or_interface_forms(cloud):
    driver, _ = cloud
    [iface] = driver.interfaces(UUID)
    assert iface.ips == ["172.22.200.9", "10.0.0.5"] and not iface.can_set_ip
    assert driver.interface_fields(UUID) == []


# --- Rutas con el driver puesto ---------------------------------------------

@pytest.fixture
def with_cloud(cloud, monkeypatch):
    driver, fake = cloud
    monkeypatch.setitem(DRIVERS, "openstack", driver)
    monkeypatch.setattr(db, "get_meta", lambda kind, machine_id: db.Meta())
    return driver, fake


def test_machine_page_offers_web_console_and_hides_local_tabs(client, with_cloud):
    page = client.get(f"/m/openstack/{UUID}").text
    assert f"/m/openstack/{UUID}/webconsole" in page      # consola web…
    assert 'id="console-toggle"' in page                    # …y terminal SSH de Hangar
    assert "?tab=metrics" not in page and "?tab=users" not in page
    assert "ssh debian@172.22.200.9" in page


def test_web_console_redirects_to_novnc(client, with_cloud):
    response = client.get(f"/m/openstack/{UUID}/webconsole", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("https://nube.example/novnc/")


def test_delete_route_runs_in_background_even_if_running(client, with_cloud, monkeypatch):
    forgotten = []
    monkeypatch.setattr(main, "_forget_machine", lambda kind, mid: forgotten.append(mid))
    response = client.post(f"/m/openstack/{UUID}/delete", data={"confirm_name": "web"},
                           follow_redirects=False)
    assert response.headers["location"].startswith("/jobs/")
    job = main.jobs.JOBS[response.headers["location"].rsplit("/", 1)[1]]
    for _ in range(200):
        if job.status != "running":
            break
        import time
        time.sleep(0.01)
    assert job.status == "done" and forgotten == [UUID]


def test_index_does_not_count_cloud_ram_for_this_host(client, monkeypatch):
    machines = [Machine("kvm", "a", "local", "stopped", memory_mib=1024, vcpus=1),
                Machine("openstack", "b", "nube", "running", memory_mib=8192, vcpus=4)]
    monkeypatch.setattr(main, "list_all", lambda: (machines, {}))
    monkeypatch.setattr(db, "all_meta", lambda: {})
    driver = OpenStackDriver()
    monkeypatch.setattr(driver, "quota", lambda wait=False: {
        "instances": (7, 10), "cores": (7, 24), "ram": (7168, 24576)})
    monkeypatch.setitem(DRIVERS, "openstack", driver)
    page = client.get("/").text
    assert "RAM configurada <strong>1.0 GiB</strong>" in page
    assert "en la nube" in page
    assert "Usada 7 de 10" in page and "Usada 7 de 24" in page and "Usada 7GB de 24GB" in page
    assert "--pct: 70.0%" in page                       # el quesito de instancias, al 70 %


def test_unreachable_cloud_is_not_retried_on_every_refresh(cloud):
    driver, fake = cloud
    calls = []

    def down(details=True):
        calls.append(1)
        raise type("ConnectFailure", (Exception,), {})("sin red")
    fake.compute.servers = down
    for _ in range(3):
        with pytest.raises(DriverError, match="No se puede conectar"):
            driver.list()
    assert len(calls) == 1


# --- Cuota y terminal SSH -------------------------------------------------------

def test_quota_does_not_make_the_home_page_wait(cloud, monkeypatch):
    driver, fake = cloud
    calls = []
    original = fake.compute.get_limits

    def slow():
        calls.append(1)
        return original()
    fake.compute.get_limits = slow
    assert driver.quota(wait=True)["instances"] == (3, 10)
    assert driver.quota() == {"instances": (3, 10), "cores": (3, 24), "ram": (3072, 24576)}
    assert len(calls) == 1                     # la segunda sale de la caché


def test_ssh_console_uses_floating_ip_user_and_a_known_hosts_per_instance(cloud, monkeypatch):
    driver, fake = cloud
    monkeypatch.setattr(db, "get_setting", lambda kind, mid, key, default="": default)
    cmd = driver.console_command(UUID)
    assert cmd[0] == "ssh" and cmd[-1] == "debian@172.22.200.9"
    known = next(a for a in cmd if a.startswith("UserKnownHostsFile="))
    assert known.endswith(f"known_hosts-{UUID}")
    monkeypatch.setattr(db, "get_setting", lambda kind, mid, key, default="": "gabriel")
    assert driver.console_command(UUID)[-1] == "gabriel@172.22.200.9"


def test_ssh_console_needs_a_floating_ip_and_a_running_instance(cloud):
    driver, fake = cloud
    fake.servers[UUID].addresses = {"Red de prueba": [{"addr": "10.0.0.5", "OS-EXT-IPS:type": "fixed"}]}
    with pytest.raises(DriverError, match="IP flotante"):
        driver.console_command(UUID)
    fake.servers[UUID].status = "SHUTOFF"
    driver._forget()
    with pytest.raises(DriverError, match="apagada"):
        driver.console_command(UUID)


def test_ssh_user_route_validates_and_saves(client, with_cloud, monkeypatch):
    saved = []
    monkeypatch.setattr(db, "set_setting", lambda *a: saved.append(a))
    bad = client.post(f"/m/openstack/{UUID}/ssh-user", data={"user": "rm -rf /"}, follow_redirects=False)
    assert "error=" in bad.headers["location"] and not saved
    ok = client.post(f"/m/openstack/{UUID}/ssh-user", data={"user": "gabriel"}, follow_redirects=False)
    assert "msg=" in ok.headers["location"]
    assert saved == [("openstack", UUID, "ssh_user", "gabriel")]


# --- Topología de red ----------------------------------------------------------------

def topo_cloud(fake):
    net = lambda i, name, ext=False, subs=(): NS(id=i, name=name, is_router_external=ext, subnet_ids=list(subs))
    fake.network.networks = lambda: [net("lan", "Red de prueba", subs=["s1"]), net("ext", "ext-net", True, ["s0"]),
                                     net("dmz", "Red_DMZ", subs=["s2"]), net("otra-ext", "otra-ext", True)]
    fake.network.subnets = lambda: [NS(id="s0", cidr="172.22.0.0/16"), NS(id="s1", cidr="10.0.0.0/24"),
                                    NS(id="s2", cidr="192.168.0.0/24")]
    fake.network.routers = lambda: [NS(id="r1", name="Router", status="ACTIVE", external_gateway_info={
        "network_id": "ext", "external_fixed_ips": [{"ip_address": "172.22.201.26"}]})]
    port = lambda owner, dev, netw, ip: NS(device_owner=owner, device_id=dev, network_id=netw,
                                           fixed_ips=[{"ip_address": ip}])
    fake.network.ports = lambda: [port("network:router_interface", "r1", "lan", "10.0.0.1"),
                                  port("compute:nova", UUID, "lan", "10.0.0.5"),
                                  port("compute:nova", UUID, "dmz", "192.168.0.1"),
                                  port("network:distributed", "ovnmeta", "lan", "10.0.0.2")]


def test_topology_reads_networks_routers_and_instances(cloud):
    driver, fake = cloud
    topo_cloud(fake)
    t = driver.topology()
    assert [n["name"] for n in t["networks"]] == ["Red de prueba", "ext-net", "Red_DMZ"]   # sin la externa que nadie usa
    router, vm = t["devices"]
    assert router["links"] == [("ext", "172.22.201.26"), ("lan", "10.0.0.1")]
    assert vm["name"] == "web" and vm["links"] == [("lan", "10.0.0.5"), ("dmz", "192.168.0.1")]


def test_topology_layout_like_horizon(cloud):
    from hangar import topology
    driver, fake = cloud
    topo_cloud(fake)
    layout = topology.layout(driver.topology())
    assert [b["name"] for b in layout["bars"]] == ["ext-net", "Red de prueba", "Red_DMZ"]  # la externa primero
    router, vm = layout["boxes"]
    assert router["x"] < vm["x"]                     # cada caja junto a su primera red
    assert {line["ip"] for line in vm["lines"]} == {"10.0.0.5", "192.168.0.1"}
    assert layout["bars"][0]["color"] != layout["bars"][1]["color"]


def test_topology_page(client, with_cloud):
    driver, fake = with_cloud
    topo_cloud(fake)
    page = client.get("/openstack/topology").text
    assert "Topología de red" in page and "<svg" in page
    assert f'href="/m/openstack/{UUID}"' in page and "172.22.201.26" in page


def test_topology_without_openstack_goes_to_the_guide(client):
    response = client.get("/openstack/topology", follow_redirects=False)
    assert response.headers["location"] == "/status#openstack"
