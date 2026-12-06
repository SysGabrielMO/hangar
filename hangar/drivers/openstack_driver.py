"""Instancias de OpenStack (la nube del instituto u otra cualquiera).

Hace lo mismo que los scripts crear-vm-op.sh y borrar-vm-op.sh, pero desde la
web: listar, arrancar/apagar, crear (imagen, flavor, volumen, red, grupos de
seguridad, clave SSH, cloud-init e IP flotante) y borrar liberando las IPs
flotantes y, si se quiere, los volúmenes.

Credenciales: las de siempre, ~/.config/openstack/clouds.yaml. La nube que se
usa es la de OS_CLOUD (o HANGAR_OS_CLOUD), y si no hay ninguna, «openstack».
A diferencia de KVM, LXC y Docker, estas máquinas no corren en este equipo:
no cuentan para la RAM del host y no hay terminal local, solo la consola web
(noVNC) de OpenStack.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from .. import cloudinit
from .base import (DeletePlan, Driver, DriverError, Field, Interface, Machine, Snapshot, Usage,
                   User, human_bytes)

CLOUD = os.environ.get("HANGAR_OS_CLOUD") or os.environ.get("OS_CLOUD") or "openstack"
CLOUDINIT_DIR = Path(os.environ.get("HANGAR_CLOUDINIT_DIR")
                     or os.environ.get("CLOUDINIT_DIR") or Path.home() / "cloudinit")
API_TIMEOUT = 8             # segundos por petición: una nube caída no cuelga la portada
RETRY_AFTER = 30            # tras un fallo de conexión, la lista no se reintenta hasta pasado este rato
LIST_TTL = 8                # la lista se pide a la nube como mucho cada 8 s
CATALOG_TTL = 300           # imágenes, flavors, redes… cambian poco
BUILD_TIMEOUT = 15 * 60
DELETE_TIMEOUT = 5 * 60
TOPOLOGY_TTL = 15           # la topología se vuelve a pedir como mucho cada 15 s
PAGE_WAIT = 10              # una página de OpenStack espera a la nube como mucho esto
QUOTA_TTL = 60              # la cuota del proyecto se vuelve a pedir como mucho cada minuto
SERVER_TTL = 3              # una instancia leída se reutiliza 3 s (la ficha la pide varias veces)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")

STATES = {
    "ACTIVE": "running", "REBOOT": "running", "HARD_REBOOT": "running",
    "SHUTOFF": "stopped", "SHELVED": "stopped", "SHELVED_OFFLOADED": "stopped",
    "PAUSED": "paused", "SUSPENDED": "paused",
}
STATUS_ES = {
    "ACTIVE": "activa", "SHUTOFF": "apagada", "BUILD": "creándose", "REBOOT": "reiniciando",
    "HARD_REBOOT": "reiniciando (forzado)", "PAUSED": "pausada", "SUSPENDED": "suspendida",
    "SHELVED": "archivada", "SHELVED_OFFLOADED": "archivada", "ERROR": "en error",
    "RESIZE": "cambiando de tamaño", "VERIFY_RESIZE": "esperando confirmar el tamaño",
    "MIGRATING": "migrando", "DELETED": "borrada", "RESCUE": "en modo rescate",
}
USUARIOS_IMAGEN = {"debian": "debian", "ubuntu": "ubuntu", "rocky": "rocky",
                   "fedora": "fedora", "cirros": "cirros", "alma": "almalinux"}


_page_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="hangar-openstack")


def image_source(image) -> str | None:
    """Instancia de la que se hizo una imagen (snapshot). Según la nube viene como
    campo propio de la imagen o entre sus propiedades."""
    return getattr(image, "instance_uuid", None) or (image.properties or {}).get("instance_uuid")


def _opens(group_id: str, rules) -> str:
    """Lo que deja entrar un grupo de seguridad, en corto: «SSH (22), 80, ping»."""
    out = []
    for r in rules:
        if r.security_group_id != group_id or r.direction != "ingress" or r.ether_type != "IPv4":
            continue
        if r.remote_group_id and not r.remote_ip_prefix:
            out.append("todo desde su grupo")
        elif r.protocol in (None, "", "any"):
            out.append("todo")
        elif r.protocol == "icmp":
            out.append("ping")
        elif r.port_range_min is None:
            out.append(f"todo el {r.protocol.upper()}")
        elif r.port_range_min == r.port_range_max:
            out.append("SSH (22)" if r.port_range_min == 22 and r.protocol == "tcp"
                       else str(r.port_range_min))
        else:
            out.append(f"{r.port_range_min}-{r.port_range_max}")
    return ", ".join(dict.fromkeys(out)) or "no deja entrar nada"


def _lets_ssh_in(group_ids: list[str], rules) -> bool:
    for r in rules:
        if r.security_group_id not in group_ids or r.direction != "ingress":
            continue
        if r.remote_group_id and not r.remote_ip_prefix:
            continue
        if r.protocol in (None, "", "any"):
            return True
        if r.protocol == "tcp" and (r.port_range_min is None
                                    or r.port_range_min <= 22 <= (r.port_range_max or 65535)):
            return True
    return False


def key_file(key_name: str | None) -> Path | None:
    """La privada que Hangar guardó al crear ese par (~/.ssh/<par>.pem), si está."""
    if not key_name:
        return None
    path = Path.home() / ".ssh" / f"{key_name}.pem"
    return path if path.is_file() else None


def save_new_keypair(c, call, name: str) -> Path:
    """Crea el par en OpenStack y guarda la privada en ~/.ssh/<nombre>.pem (0600):
    OpenStack solo la da una vez."""
    target = Path.home() / ".ssh" / f"{name}.pem"
    if target.exists():
        raise DriverError(f"Ya tienes un fichero {target}: elige otro nombre.")
    key = call(c.compute.create_keypair, name=name)
    target.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.private_key)
    return target


def available() -> bool:
    """¿Hay openstacksdk y una nube configurada? Si no, Hangar no enseña OpenStack."""
    if os.environ.get("HANGAR_OPENSTACK", "1") == "0":
        return False
    try:
        import openstack.config
        return CLOUD in openstack.config.OpenStackConfig().get_cloud_names()
    except Exception:           # noqa: BLE001 - sin SDK o con un clouds.yaml roto
        return False


def _err(e: Exception) -> str:
    """Mensaje legible de una excepción del SDK (sin la traza HTTP entera)."""
    text = getattr(e, "details", None) or str(e)
    text = str(text).strip().splitlines()[0] if str(text).strip() else repr(e)
    return text[:400]


class OpenStackDriver(Driver):
    kind = "openstack"
    label = "OpenStack"
    remote = True                    # no corre en este equipo
    has_terminal = True              # por SSH a la IP flotante (y además la consola web)
    console_hint = ("SSH a la IP flotante con tu clave. El usuario se cambia en el Resumen "
                    "de la instancia si no es el de la imagen.")
    live_usage = False               # la API no da el consumo a usuarios normales
    hidden_tabs = ("metrics", "disks", "users")
    delete_needs_stop = False        # se puede borrar encendida, como en el script
    slow_delete = True               # borrar espera a OpenStack: va en segundo plano
    # Un snapshot de OpenStack es una imagen de la instancia (también sale en Imágenes)

    def __init__(self):
        self._conn = None
        self._conn_lock = threading.Lock()
        self._list_lock = threading.Lock()
        self._list_cache: tuple[float, list] = (0.0, [])
        self._server_cache: dict[str, tuple[float, object]] = {}
        self._list_error: tuple[float, str] = (0.0, "")
        self._quota: tuple[float, dict | None] = (0.0, None)
        self._quota_lock = threading.Lock()
        self._catalog: dict[str, tuple[float, object]] = {}

    # --- Conexión y cachés -------------------------------------------------

    def _c(self):
        with self._conn_lock:
            if self._conn is None:
                try:
                    import openstack
                    self._conn = openstack.connect(cloud=CLOUD, api_timeout=API_TIMEOUT)
                except Exception as e:      # noqa: BLE001
                    raise DriverError(f"No se pudo configurar OpenStack ({CLOUD}): {_err(e)}") from e
            return self._conn

    def _call(self, fn, *args, **kwargs):
        """Llama al SDK y convierte cualquier fallo en DriverError legible."""
        try:
            return fn(*args, **kwargs)
        except DriverError:
            raise
        except Exception as e:              # noqa: BLE001
            name = type(e).__name__
            if name in ("ConnectFailure", "ConnectTimeout", "SSLError", "ConnectionError",
                        "DiscoveryFailure") or "identity endpoints" in str(e):
                self._list_error = (time.monotonic(), "No se puede conectar con OpenStack: ¿hay "
                                    "conexión con la nube (o la VPN del instituto)?")
                raise DriverError("No se puede conectar con OpenStack: ¿hay conexión con la "
                                  "nube (o la VPN del instituto)?") from e
            if name in ("Unauthorized", "HttpException") and "401" in str(e):
                raise DriverError("OpenStack rechaza las credenciales: revisa "
                                  "~/.config/openstack/clouds.yaml.") from e
            if name in ("NotFoundException", "ResourceNotFound"):
                raise DriverError("No existe en OpenStack (¿la han borrado?).") from e
            raise DriverError(f"OpenStack: {_err(e)}") from e

    def offline_error(self) -> str:
        """Si hace poco que la nube no respondía, el error (para no volver a esperar
        ~40 s en cada página); vacío si no se sabe de ningún fallo reciente."""
        failed_at, error = self._list_error
        return error if error and time.monotonic() - failed_at < RETRY_AFTER else ""

    def bounded(self, fn, timeout: float = PAGE_WAIT):
        """Ejecuta fn() sin esperar más de `timeout`: si la nube no contesta, la
        página avisa en vez de quedarse cargando (la llamada sigue por detrás y,
        si falla, deja apuntado el error para las siguientes)."""
        future = _page_pool.submit(fn)
        try:
            return future.result(timeout=timeout)
        except FutureTimeout:
            raise DriverError("OpenStack está tardando mucho en responder (¿hay conexión con "
                              "la nube o la VPN del instituto?). Prueba otra vez en un momento.") from None

    def check_online(self) -> None:
        if error := self.offline_error():
            raise DriverError(error)

    def invalidate(self) -> None:
        """Tras crear o borrar algo desde Hangar: todo se vuelve a pedir a la nube."""
        self._catalog.clear()
        self._forget()

    def _forget(self) -> None:
        self._quota = (0.0, self._quota[1])        # se vuelve a pedir, pero se sigue enseñando
        self._catalog.pop("topology", None)
        with self._list_lock:
            self._list_cache = (0.0, [])
            self._list_error = (0.0, "")
            self._server_cache.clear()

    def _cached(self, key: str, loader):
        hit = self._catalog.get(key)
        if hit and time.monotonic() - hit[0] < CATALOG_TTL:
            return hit[1]
        value = self._call(loader)
        self._catalog[key] = (time.monotonic(), value)
        return value

    def _images(self) -> dict[str, str]:
        """id → nombre de las imágenes (también las que ya no están activas)."""
        return self._cached("images", lambda: {i.id: i.name for i in self._c().image.images()})

    def _flavors(self):
        return self._cached("flavors", lambda: sorted(
            self._c().compute.flavors(), key=lambda f: (f.ram, f.disk, f.name)))

    def _networks(self):
        return self._cached("networks", lambda: list(self._c().network.networks()))

    # --- Cuota del proyecto ----------------------------------------------------

    def quota(self, wait: bool = False) -> dict | None:
        """{"instances": (usadas, máximo), "cores": …, "ram": (MiB, MiB)} o None.

        La portada no espera a la nube: devuelve lo que haya guardado (hasta un
        minuto) y, si está viejo, lo pide por detrás. Con wait=True sí espera."""
        at, value = self._quota
        fresh = value is not None and time.monotonic() - at < QUOTA_TTL
        if fresh:
            return value
        if wait:
            return None if self.offline_error() else self._load_quota()
        if self._quota_lock.acquire(blocking=False):
            def work():
                try:
                    self._load_quota()
                finally:
                    self._quota_lock.release()
            threading.Thread(target=work, daemon=True).start()
        return value

    def _load_quota(self) -> dict | None:
        try:
            a = self._call(lambda: self._c().compute.get_limits().absolute)
            value = {"instances": (a.instances_used, a.instances),
                     "cores": (a.total_cores_used, a.total_cores),
                     "ram": (a.total_ram_used, a.total_ram)}
        except DriverError:
            value = None
        self._quota = (time.monotonic(), value)
        return value

    # --- Snapshots: imágenes de la instancia ----------------------------------------

    SNAPSHOT_TIMEOUT = 30 * 60

    def _snapshot_images(self, machine_id: str) -> list:
        c = self._c()
        return [i for i in self._call(lambda: list(c.image.images()))
                if image_source(i) == machine_id]

    def snapshots(self, machine_id: str) -> list[Snapshot]:
        images = sorted(self._snapshot_images(machine_id), key=lambda i: i.created_at or "")
        state_es = {"active": "lista", "queued": "en cola", "saving": "guardándose"}
        return [Snapshot(name=i.name, created=(i.created_at or "").replace("T", " ")[:16],
                         description=(i.properties or {}).get("description", ""),
                         state=state_es.get(i.status, i.status)) for i in images]

    def _snapshot(self, machine_id: str, name: str):
        found = [i for i in self._snapshot_images(machine_id) if i.name == name]
        if not found:
            raise DriverError(f"No existe el snapshot «{name}» de esta instancia.")
        return found[-1]

    def create_snapshot(self, machine_id: str, name: str, description: str, log) -> str:
        c = self._c()
        server = self._server(machine_id)
        if any(i.name == name for i in self._snapshot_images(machine_id)):
            raise DriverError(f"Ya hay un snapshot «{name}» de esta instancia.")
        log(f"Pidiendo a OpenStack una imagen de {server.name}"
            + (" (está encendida: mejor apagada para que el disco quede consistente)."
               if server.status == "ACTIVE" else "."))
        metadata = {"description": description} if description else None
        image = self._call(c.compute.create_server_image, server, name, metadata=metadata)
        image_id = getattr(image, "id", image)
        deadline = time.monotonic() + self.SNAPSHOT_TIMEOUT
        last = ""
        while True:
            img = self._call(c.image.get_image, image_id)
            if img.status != last:
                log(f"  estado: {img.status}")
                last = img.status
            if img.status == "active":
                break
            if img.status in ("killed", "deleted"):
                raise DriverError("OpenStack no pudo terminar la imagen.")
            if time.monotonic() > deadline:
                raise DriverError("La imagen tarda demasiado; mira su estado en Imágenes.")
            time.sleep(4)
        self.invalidate()
        log(f"Snapshot «{name}» listo ({(img.size or 0) / 2**30:.1f} GiB). También sale en Imágenes.")
        return name

    def revert_snapshot(self, machine_id: str, name: str, log) -> None:
        """Reconstruye la instancia desde la imagen: el disco vuelve a como estaba,
        y conserva nombre, IPs, IP flotante y volúmenes conectados."""
        c = self._c()
        server = self._server(machine_id)
        image = self._snapshot(machine_id, name)
        log(f"Reconstruyendo {server.name} desde «{name}»…")
        self._call(c.compute.rebuild_server, server, image.id)
        self._forget()
        deadline = time.monotonic() + BUILD_TIMEOUT
        time.sleep(3)
        while True:
            s = self._call(c.compute.get_server, server.id)
            if s.status == "ACTIVE" and not s.task_state:
                break
            if s.status == "ERROR":
                fault = (getattr(s, "fault", None) or {}).get("message", "sin detalle")
                raise DriverError(f"La reconstrucción falló: {fault}")
            if time.monotonic() > deadline:
                raise DriverError("La reconstrucción tarda demasiado; mira el estado en la ficha.")
            time.sleep(3)
        self.invalidate()
        log("Listo: la instancia ha vuelto al snapshot.")

    def delete_snapshot(self, machine_id: str, name: str, log) -> None:
        image = self._snapshot(machine_id, name)
        self._call(self._c().image.delete_image, image)
        self.invalidate()
        log(f"Snapshot «{name}» borrado.")

    # --- Topología de red (como «Red → Topología de red» de Horizon) ------------

    def topology(self) -> dict:
        """Redes del proyecto (y la externa), routers e instancias, con qué IP
        cuelga cada uno de cada red. Guardada unos segundos."""
        hit = self._catalog.get("topology")
        if hit and time.monotonic() - hit[0] < TOPOLOGY_TTL:
            return hit[1]
        self.check_online()
        c = self._c()
        nets = self._call(lambda: list(c.network.networks()))
        subnets = {s.id: s for s in self._call(lambda: list(c.network.subnets()))}
        routers = self._call(lambda: list(c.network.routers()))
        ports = self._call(lambda: list(c.network.ports()))
        servers = {s.id: s for s in self._servers()}

        def cidrs(net):
            return [subnets[i].cidr for i in net.subnet_ids or [] if i in subnets]

        devices = []
        for r in sorted(routers, key=lambda r: r.name or r.id):
            links = []
            gw = r.external_gateway_info or {}
            if gw.get("network_id"):
                ips = [f["ip_address"] for f in gw.get("external_fixed_ips") or []]
                links.append((gw["network_id"], ips[0] if ips else ""))
            links += [(p.network_id, (p.fixed_ips or [{}])[0].get("ip_address", ""))
                      for p in ports if p.device_id == r.id
                      and (p.device_owner or "").startswith("network:router_interface")]
            devices.append({"kind": "router", "id": r.id, "name": r.name or r.id[:8],
                            "state": "running" if r.status == "ACTIVE" else "stopped",
                            "links": links})
        for sid, s in sorted(servers.items(), key=lambda item: item[1].name):
            links = [(p.network_id, (p.fixed_ips or [{}])[0].get("ip_address", ""))
                     for p in ports if p.device_id == sid
                     and (p.device_owner or "").startswith("compute:")]
            devices.append({"kind": "instance", "id": sid, "name": s.name,
                            "state": STATES.get(s.status, "unknown"), "links": links})

        used = {net_id for d in devices for net_id, _ in d["links"]}
        mine = [n for n in nets if not n.is_router_external or n.id in used]
        value = {
            "networks": [{"id": n.id, "name": n.name, "cidrs": cidrs(n),
                          "external": bool(n.is_router_external)} for n in mine],
            "devices": devices,
        }
        self._catalog["topology"] = (time.monotonic(), value)
        return value

    # --- Lista y ficha -------------------------------------------------------

    def _servers(self) -> list:
        with self._list_lock:
            at, servers = self._list_cache
            if servers and time.monotonic() - at < LIST_TTL:
                return servers
            failed_at, error = self._list_error
            if error and time.monotonic() - failed_at < RETRY_AFTER:
                raise DriverError(error)           # sin red con la nube: no esperar otra vez
            try:
                servers = self._call(lambda: list(self._c().compute.servers(details=True)))
            except DriverError as e:
                self._list_error = (time.monotonic(), str(e))
                raise
            self._list_error = (0.0, "")
            self._list_cache = (time.monotonic(), servers)
            return servers

    def _server(self, machine_id: str):
        """La instancia completa. Una ficha pide varias cosas de la misma instancia
        a la vez (red, plan de borrado…): se guarda un par de segundos."""
        with self._list_lock:
            hit = self._server_cache.get(machine_id)
            if hit and time.monotonic() - hit[0] < SERVER_TTL:
                return hit[1]
        compute = self._c().compute
        if UUID_RE.match(machine_id):
            server = self._call(compute.get_server, machine_id)
        else:                                    # por nombre (enlaces escritos a mano)
            found = self._call(compute.find_server, machine_id, ignore_missing=True)
            if found is None:
                raise DriverError(f"No existe la instancia «{machine_id}» en OpenStack.")
            server = self._call(compute.get_server, found.id)
        with self._list_lock:
            self._server_cache[machine_id] = (time.monotonic(), server)
        return server

    @staticmethod
    def _ips(server) -> tuple[list[str], list[str]]:
        """(flotantes, fijas) de todas sus redes."""
        floating, fixed = [], []
        for addresses in (server.addresses or {}).values():
            for a in addresses:
                (floating if a.get("OS-EXT-IPS:type") == "floating" else fixed).append(a["addr"])
        return floating, fixed

    def _machine(self, server, images: dict[str, str]) -> Machine:
        flavor = server.flavor or {}
        ram = int(flavor.get("ram") or 0)
        floating, fixed = self._ips(server)
        status = server.status or "?"
        image_id = (server.image or {}).get("id") if server.image else None
        image = images.get(image_id, "") if image_id else "arranca desde volumen"
        m = Machine(
            kind=self.kind, id=server.id, name=server.name,
            state=STATES.get(status, "unknown"),
            cpus=str(flavor.get("vcpus") or "?"), vcpus=float(flavor.get("vcpus") or 0),
            memory=human_bytes(ram * 2**20) if ram else "?", memory_mib=ram,
            ips=floating + fixed, raw_label="Datos de OpenStack (JSON)",
        )
        disk = int(flavor.get("disk") or 0)
        m.sections["General"] = [
            ("ID", server.id),
            ("Estado en OpenStack", f"{status} ({STATUS_ES.get(status, '—')})"
                                    + (f" · {server.task_state}" if server.task_state else "")),
            ("Imagen", image or image_id or "—"),
            ("Flavor", flavor.get("original_name") or flavor.get("name") or "?"),
            ("Zona", server.availability_zone or "—"),
            ("Creada", (server.created_at or "").replace("T", " ").replace("Z", "")),
            ("Par de claves", server.key_name or "ninguno"),
            ("Grupos de seguridad", ", ".join(sorted({g["name"] for g in
                                                      server.security_groups or []})) or "—"),
        ]
        m.sections["Recursos"] = [
            ("vCPU", m.cpus), ("RAM", m.memory),
            ("Disco", f"{disk} GB" if disk else "en volumen"),
        ]
        m.sections["Red"] = [(f"{net} ({a.get('OS-EXT-IPS:type', '?')})", a["addr"])
                             for net, addrs in (server.addresses or {}).items() for a in addrs]
        volumes = [v["id"] for v in (server.attached_volumes or [])]
        if volumes:
            m.sections["Volúmenes"] = [("volumen", v) for v in volumes]
        fault = getattr(server, "fault", None)
        if fault:
            m.sections["General"].append(("Último error", str(fault.get("message", fault))))
        data = server.to_dict(computed=False)
        for noisy in ("links", "location", "admin_password", "user_data"):
            data.pop(noisy, None)
        m.raw_config = json.dumps(data, indent=2, ensure_ascii=False, default=str)
        return m

    def list(self) -> list[Machine]:
        servers = self._servers()
        images = self._images() if servers else {}
        return [self._machine(s, images) for s in servers]

    def get(self, machine_id: str) -> Machine:
        return self._machine(self._server(machine_id), self._images())

    # --- Encender, apagar… --------------------------------------------------

    def _power(self, machine_id: str, action) -> None:
        server = self._server(machine_id)
        self._call(action, server)
        self._forget()

    def start(self, machine_id: str) -> None:
        compute = self._c().compute

        def go(server):
            if server.status == "PAUSED":
                compute.unpause_server(server)
            elif server.status == "SUSPENDED":
                compute.resume_server(server)
            elif server.status in ("SHELVED", "SHELVED_OFFLOADED"):
                compute.unshelve_server(server)
            elif server.status == "ACTIVE":
                raise DriverError("Ya está encendida.")
            else:
                compute.start_server(server)
        self._power(machine_id, go)

    def stop(self, machine_id: str) -> None:
        self._power(machine_id, self._c().compute.stop_server)

    def kill(self, machine_id: str) -> None:
        # Nova ya apaga en seco si el sistema no responde: es la misma acción
        self.stop(machine_id)

    def restart(self, machine_id: str) -> None:
        self._power(machine_id, lambda s: self._c().compute.reboot_server(s, "SOFT"))

    def console_url(self, machine_id: str) -> str:
        """Enlace de un solo uso a la consola web (noVNC) de la instancia."""
        server = self._server(machine_id)
        if server.status != "ACTIVE":
            raise DriverError("La consola web solo está disponible con la instancia encendida.")
        console = self._call(self._c().compute.create_console, server, console_type="novnc")
        url = console.get("url") if isinstance(console, dict) else getattr(console, "url", "")
        if not url:
            raise DriverError("OpenStack no ha devuelto la dirección de la consola.")
        return url

    def boot_log(self, machine_id: str, lines: int = 60) -> str:
        """Últimas líneas de la consola de arranque (útil para ver cloud-init)."""
        server = self._server(machine_id)
        out = self._call(self._c().compute.get_server_console_output, server, length=lines)
        return (out or {}).get("output", "") if isinstance(out, dict) else str(out)

    @staticmethod
    def _floating(m: Machine) -> str:
        return next((ip for label, ip in m.sections.get("Red", [])
                     if label.endswith("(floating)")), "")

    def ssh_user(self, m: Machine) -> str:
        """El usuario guardado para esta instancia o, si no hay, el de su imagen."""
        from .. import db
        image = dict(m.sections.get("General", [])).get("Imagen", "").lower()
        default = next((u for key, u in USUARIOS_IMAGEN.items() if key in image), "debian")
        return db.get_setting(self.kind, m.id, "ssh_user", default)

    def ssh_hint(self, m: Machine) -> str:
        """Comando SSH para copiar: usuario e IP flotante."""
        ip = self._floating(m)
        if not ip:
            return ""
        key = self._key_file_of(m.id)
        return f"ssh {'-i ' + str(key) + ' ' if key else ''}{self.ssh_user(m)}@{ip}"

    def _key_file_of(self, machine_id: str) -> Path | None:
        try:
            return key_file(getattr(self._server(machine_id), "key_name", None))
        except DriverError:
            return None

    def console_command(self, machine_id: str) -> list[str]:
        """Terminal de Hangar = SSH a la IP flotante. Cada instancia tiene su propio
        known_hosts: OpenStack reutiliza las IPs flotantes y, con uno común, la
        siguiente instancia con la misma IP daría «REMOTE HOST IDENTIFICATION HAS CHANGED»."""
        m = self.get(machine_id)
        if m.state != "running":
            raise DriverError("La instancia está apagada.")
        ip = self._floating(m)
        if not ip:
            raise DriverError("Esta instancia no tiene IP flotante: Hangar no puede llegar a ella "
                              "por SSH. Usa la consola web o asígnale una IP flotante en Horizon.")
        from .. import db
        known = db.DB_PATH.parent / "ssh" / f"known_hosts-{m.id}"
        known.parent.mkdir(parents=True, exist_ok=True)
        return ["ssh", "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"UserKnownHostsFile={known}", "-o", "ConnectTimeout=10",
                "-o", "ServerAliveInterval=30",
                *(["-i", str(key)] if (key := self._key_file_of(m.id)) else []),
                f"{self.ssh_user(m)}@{ip}"]

    # --- Lo que OpenStack no da ----------------------------------------------

    def usage(self, machine_id: str) -> Usage:
        raise DriverError("OpenStack no da el consumo de las instancias a usuarios normales.")

    def usage_all(self) -> dict[str, Usage]:
        return {}

    def users(self, machine_id: str) -> list[User]:
        raise DriverError("Los usuarios de una instancia de OpenStack no se pueden leer desde fuera.")

    # --- Red ----------------------------------------------------------------

    def interfaces(self, machine_id: str) -> list[Interface]:
        return self._interfaces_of(self._server(machine_id))

    def interfaces_all(self) -> dict[str, list[Interface]]:
        # La lista ya trae las direcciones: sin una petición por instancia
        return {s.id: self._interfaces_of(s) for s in self._servers()}

    @staticmethod
    def _interfaces_of(server) -> list[Interface]:
        result = []
        for net, addrs in (server.addresses or {}).items():
            fixed = [a["addr"] for a in addrs if a.get("OS-EXT-IPS:type") != "floating"]
            floating = [a["addr"] for a in addrs if a.get("OS-EXT-IPS:type") == "floating"]
            mac = next((a.get("OS-EXT-IPS-MAC:mac_addr", "") for a in addrs), "")
            result.append(Interface(
                key=net, network=net, mac=mac, model="Neutron",
                ips=floating + fixed, dhcp=True, can_set_ip=False,
                ip_config="IP fija de Neutron" + (f" · flotante {', '.join(floating)}"
                                                  if floating else " · sin IP flotante"),
                set_ip_hint="En OpenStack la IP fija la reparte Neutron. La IP flotante se "
                            "asigna al crear la instancia y se libera al borrarla.",
            ))
        return result

    def interface_fields(self, machine_id: str) -> list[Field]:
        return []           # sin formulario de «Añadir interfaz»

    def add_interface(self, machine_id: str, values: dict[str, str]) -> list[str]:
        raise DriverError("Añadir interfaces a una instancia de OpenStack hay que hacerlo desde Horizon.")

    def remove_interface(self, machine_id: str, key: str) -> list[str]:
        raise DriverError("Quitar interfaces a una instancia de OpenStack hay que hacerlo desde Horizon.")

    # --- Ajustes: renombrar ------------------------------------------------------

    def editable(self, machine_id: str) -> list[Field]:
        server = self._server(machine_id)
        return [Field("name", "Nombre", server.name, required=True,
                      help="El flavor (CPU, RAM, disco) no se cambia desde aquí: se hace con "
                           "«resize» en Horizon y obliga a reiniciar.")]

    def update(self, machine_id: str, values: dict[str, str]) -> list[str]:
        name = values.get("name", "").strip()
        if not NAME_RE.match(name):
            raise DriverError("Nombre no válido: letras, números, '.', '_' o '-'.")
        server = self._server(machine_id)
        if name == server.name:
            return ["No había cambios."]
        if any(s.name == name and s.id != server.id for s in self._servers()):
            raise DriverError(f"Ya hay una instancia llamada «{name}».")
        self._call(self._c().compute.update_server, server, name=name)
        self._forget()
        return [f"Renombrada a «{name}» (el hostname de dentro no cambia)."]

    # --- Crear (lo que hace crear-vm-op.sh) ------------------------------------

    def _cloudinit_templates(self) -> list[str]:
        if not CLOUDINIT_DIR.is_dir():
            return []
        return sorted(p.name for p in CLOUDINIT_DIR.iterdir()
                      if p.is_file() and p.suffix in (".yaml", ".yml"))

    def _external(self, nets):
        return [n for n in nets if n.is_router_external]

    def create_fields(self) -> list[Field]:
        self.check_online()
        return self.bounded(self._create_fields)

    def _create_fields(self) -> list[Field]:
        c = self._c()
        images = sorted((i for i in self._call(lambda: list(c.image.images(status="active")))),
                        key=lambda i: i.name.lower())
        flavors = self._flavors()
        nets = self._networks()
        internal = [n for n in nets if not n.is_router_external]
        sg_list = self._call(lambda: list(c.network.security_groups()))
        rules = self._call(lambda: list(c.network.security_group_rules()))
        groups = sorted({g.name for g in sg_list})
        opens = {g.name: _opens(g.id, rules) for g in sg_list}
        keys = [k.name for k in self._call(lambda: list(c.compute.keypairs()))]
        free = [ip.floating_ip_address for ip in self._call(lambda: list(c.network.ips()))
                if not ip.port_id]
        ext = self._external(nets)

        image_default = next((i.name for i in images if i.name.lower().startswith("debian")),
                             images[0].name if images else "")

        def flavor_label(f):
            disk = f"{f.disk} GB de disco" if f.disk else "disco en volumen"
            return f"{f.name} · {f.vcpus} vCPU · {human_bytes(f.ram * 2**20)} RAM · {disk}"

        flavor_default = next((f.name for f in flavors if f.name == "m1.normal"),
                              flavors[0].name if flavors else "")
        fip_options = [("", "No")] + [(ip, f"Usar {ip} (libre en el proyecto)") for ip in free]
        if ext:
            fip_options.append(("new", f"Crear una nueva en {ext[0].name}"))
        fip_default = free[0] if free else ("new" if ext else "")
        templates = self._cloudinit_templates()
        return [
            Field("name", "Nombre", "", required=True, placeholder="srv-nuevo"),
            Field("image", "Sistema operativo (imagen)", image_default, "select",
                  options=[(i.name, i.name) for i in images]),
            Field("flavor", "Sabor (flavor)", flavor_default, "select",
                  options=[(f.name, flavor_label(f)) for f in flavors]),
            Field("volume_size", "Volumen de arranque (GB)", "10", "number", min=1, step=1,
                  help="Solo para los flavors sin disco (vol.*): la instancia arranca desde "
                       "un volumen de este tamaño."),
            Field("network", "Red", internal[0].name if internal else "", "select",
                  options=[(n.name, n.name) for n in internal]),
            Field("floating_ip", "IP flotante", fip_default, "select", options=fip_options,
                  help="Para entrar desde fuera (ssh). Al borrar la instancia se puede liberar."),
            Field("security_groups", "Grupos de seguridad",
                  "default" if "default" in groups else (groups[0] if groups else ""),
                  "checkboxes", options=[(g, f"{g} — {opens[g]}") for g in groups],
                  help="Lo que deja entrar cada uno. Para entrar por SSH, alguno tiene que "
                       "abrir el 22."),
            Field("keypair", "Par de claves SSH", keys[0] if keys else "new", "select",
                  options=[(k, k) for k in keys]
                  + [("new", "Crear una nueva (se guarda en ~/.ssh/<nombre>.pem)"), ("", "(ninguna)")]),
            Field("cloud_init_recipes", "Qué quieres que haga al arrancar", "", "checkboxes",
                  options=cloudinit.recipe_options(),
                  help="Hangar escribe el cloud-init de abajo con lo que marques; "
                       "puedes retocarlo antes de crear."),
            Field("cloud_init_user", "Tu usuario", cloudinit.default_user(),
                  help=cloudinit.user_help()),
            Field("cloud_init_template", "O una plantilla tuya", "", "select",
                  options=[("", "(ninguna)")] + [(t, t) for t in templates],
                  help=f"Ficheros .yaml de {CLOUDINIT_DIR}. Si escribes algo abajo, se usa "
                       "eso en lugar de la plantilla."),
            Field("cloud_init", "Cloud-init propio (YAML)", "", "textarea", rows=8,
                  placeholder="#cloud-config\npackages:\n  - apache2\n"),
            Field("fix_hostname", "Poner el nombre de la instancia como hostname del cloud-init",
                  "1", "checkbox"),
        ]

    def _user_data(self, values: dict[str, str], name: str) -> tuple[str, str]:
        """(texto cloud-init, de dónde sale) según el formulario."""
        text, source = values.get("cloud_init", "").strip(), "escrito en el formulario"
        template = values.get("cloud_init_template", "").strip()
        if not text and template:
            if template not in self._cloudinit_templates():
                raise DriverError(f"No existe la plantilla «{template}» en {CLOUDINIT_DIR}.")
            text, source = (CLOUDINIT_DIR / template).read_text(encoding="utf-8"), template
        recipes = [r for r in values.get("cloud_init_recipes", "").split(",") if r]
        if not text and recipes:          # sin JavaScript el YAML no se ha rellenado
            try:
                text = cloudinit.build(recipes, values.get("image", ""),
                                       values.get("cloud_init_user", ""), name)
            except ValueError as e:
                raise DriverError(str(e)) from e
            source = "recetas de Hangar"
        if not text:
            return "", ""
        if not text.lstrip().startswith(("#cloud-config", "#!")):
            text = "#cloud-config\n" + text
        if values.get("fix_hostname"):
            # Como el script: el yaml no se toca, se cambia la copia que se envía
            text = re.sub(r"(?m)^hostname:.*$", f"hostname: {name}", text)
            text = re.sub(r"(?m)^fqdn:\s*[^.\s]+(\.\S+)?\s*$",
                          lambda m: f"fqdn: {name}{m.group(1) or ''}", text)
        if len(text.encode()) > 65535:
            raise DriverError("El cloud-init pasa de 64 KiB, el máximo de OpenStack.")
        return text, source

    def prepare_create(self, values: dict[str, str]) -> dict:
        name = values.get("name", "").strip()
        if not NAME_RE.match(name):
            raise DriverError("Nombre no válido: usa letras, números, '.', '_' o '-'.")
        if any(s.name == name for s in self._servers()):
            raise DriverError(f"Ya existe una instancia llamada «{name}».")

        c = self._c()
        image = self._call(c.image.find_image, values.get("image", ""), ignore_missing=True)
        if image is None:
            raise DriverError("Elige una imagen.")
        flavor = next((f for f in self._flavors() if f.name == values.get("flavor")), None)
        if flavor is None:
            raise DriverError("Elige un flavor.")
        volume_size = 0
        if not flavor.disk:
            try:
                volume_size = int(values.get("volume_size") or 0)
            except ValueError:
                volume_size = 0
            if volume_size < 1:
                raise DriverError(f"El flavor {flavor.name} no tiene disco: indica el tamaño "
                                  "del volumen de arranque (GB).")
        network = next((n for n in self._networks() if n.name == values.get("network")), None)
        if network is None:
            raise DriverError("Elige una red.")
        groups = list(dict.fromkeys(g.strip() for g in values.get("security_groups", "").split(",")
                                    if g.strip()))
        known = {g.name: g.id for g in self._call(lambda: list(c.network.security_groups()))}
        if unknown := [g for g in groups if g not in known]:
            raise DriverError(f"No existe el grupo de seguridad «{unknown[0]}».")
        keypair = values.get("keypair", "").strip()
        new_key = ""
        if keypair == "new":
            new_key = f"{name}-key"
            if any(k.name == new_key for k in self._call(lambda: list(c.compute.keypairs()))):
                raise DriverError(f"Ya hay un par de claves «{new_key}»: elígelo en la lista.")
            if (Path.home() / ".ssh" / f"{new_key}.pem").exists():
                raise DriverError(f"Ya tienes ~/.ssh/{new_key}.pem: bórralo o elige otro par.")
            keypair = new_key
        fip = values.get("floating_ip", "").strip()
        ssh_open = True
        if fip:
            rules = self._call(lambda: list(c.network.security_group_rules()))
            ssh_open = _lets_ssh_in([known[g] for g in groups], rules)
        user_data, source = self._user_data(values, name)

        # Cuota: mejor avisar ahora que dejar la instancia en ERROR
        try:
            limits = c.compute.get_limits().absolute
            if limits.instances_used >= limits.instances > 0:
                raise DriverError(f"Has llegado al máximo de instancias ({limits.instances}). "
                                  "Borra alguna antes.")
            if limits.total_cores_used + flavor.vcpus > limits.total_cores > 0:
                raise DriverError(f"No quedan vCPU en la cuota ({limits.total_cores_used} de "
                                  f"{limits.total_cores} usadas).")
            if limits.total_ram_used + flavor.ram > limits.total_ram > 0:
                raise DriverError(f"No queda RAM en la cuota "
                                  f"({limits.total_ram_used} de {limits.total_ram} MiB usados).")
        except DriverError:
            raise
        except Exception:           # noqa: BLE001 - sin límites legibles, se intenta igual
            pass

        return {"name": name, "image_id": image.id, "image": image.name,
                "flavor_id": flavor.id, "flavor": flavor.name, "volume_size": volume_size,
                "network_id": network.id, "network": network.name, "groups": groups,
                "keypair": keypair, "new_key": new_key, "ssh_open": ssh_open,
                "floating_ip": fip, "user_data": user_data, "user_data_source": source}

    def create(self, spec: dict, log) -> str:
        c = self._c()
        log(f"Imagen {spec['image']} · flavor {spec['flavor']} · red {spec['network']}")
        if spec["volume_size"]:
            log(f"Arranca desde un volumen de {spec['volume_size']} GB.")
        if spec["user_data_source"]:
            log(f"Cloud-init: {spec['user_data_source']}.")
        if spec.get("new_key"):
            path = save_new_keypair(c, self._call, spec["new_key"])
            log(f"Par de claves «{spec['new_key']}» creado; la privada está en {path}.")
        if not spec.get("ssh_open", True):
            log("Ojo: ninguno de los grupos de seguridad abre el puerto 22, así que no "
                "podrás entrar por SSH hasta que añadas esa regla (Grupos de seguridad).")
        kwargs = {"name": spec["name"], "flavor_id": spec["flavor_id"],
                  "networks": [{"uuid": spec["network_id"]}]}
        if spec["volume_size"]:
            kwargs["block_device_mapping"] = [{
                "boot_index": 0, "uuid": spec["image_id"], "source_type": "image",
                "destination_type": "volume", "volume_size": spec["volume_size"],
                "delete_on_termination": False,
            }]
        else:
            kwargs["image_id"] = spec["image_id"]
        if spec["groups"]:
            kwargs["security_groups"] = [{"name": g} for g in spec["groups"]]
        if spec["keypair"]:
            kwargs["key_name"] = spec["keypair"]
        if spec["user_data"]:
            import base64
            kwargs["user_data"] = base64.b64encode(spec["user_data"].encode()).decode()

        server = self._call(c.compute.create_server, **kwargs)
        self._forget()
        log(f"Instancia pedida ({server.id}). Esperando a que esté ACTIVE…")

        deadline = time.monotonic() + BUILD_TIMEOUT
        last = ""
        while True:
            server = self._call(c.compute.get_server, server.id)
            status = server.status
            if status != last:
                log(f"  estado: {status} ({STATUS_ES.get(status, '—')})")
                last = status
            if status == "ACTIVE":
                break
            if status == "ERROR":
                fault = (getattr(server, "fault", None) or {}).get("message", "sin detalle")
                raise DriverError(f"OpenStack dejó la instancia en ERROR: {fault}. "
                                  "Bórrala desde su ficha.")
            if time.monotonic() > deadline:
                raise DriverError("La instancia tarda demasiado en arrancar; mira su estado "
                                  "en la ficha.")
            time.sleep(3)

        fip = spec["floating_ip"]
        if fip:
            try:
                ip = self._attach_floating(server, fip, log)
                log(f"IP flotante {ip} asociada.")
                image = spec["image"].lower()
                user = next((u for key, u in USUARIOS_IMAGEN.items() if key in image), "usuario")
                if "users:" in spec["user_data"]:
                    found = re.search(r"(?m)^users:\s*\n(?:.*\n)*?\s*-\s*name:\s*(\S+)",
                                      spec["user_data"])
                    user = found.group(1) if found else user
                key = key_file(spec["keypair"])
                from .. import db
                db.set_setting(self.kind, server.id, "ssh_user", user)
                log(f"Conéctate con: ssh {'-i ' + str(key) + ' ' if key else ''}{user}@{ip}  "
                    "(cloud-init puede tardar un poco)")
            except DriverError as e:
                log(f"La instancia está creada, pero no se pudo asociar la IP flotante: {e}")
        self._forget()
        log("Listo.")
        return server.id

    def _attach_floating(self, server, wanted: str, log) -> str:
        c = self._c()
        ports = self._call(lambda: list(c.network.ports(device_id=server.id)))
        if not ports:
            raise DriverError("la instancia no tiene puerto de red")
        if wanted == "new":
            ext = self._external(self._networks())
            if not ext:
                raise DriverError("no hay red externa para pedir una IP flotante")
            ip = self._call(c.network.create_ip, floating_network_id=ext[0].id)
            log(f"IP flotante nueva: {ip.floating_ip_address}")
        else:
            ip = self._call(c.network.find_ip, wanted, ignore_missing=True)
            if ip is None:
                raise DriverError(f"la IP {wanted} ya no está en el proyecto")
            if ip.port_id:
                raise DriverError(f"la IP {wanted} ya está asociada a otra instancia")
        self._call(c.network.update_ip, ip, port_id=ports[0].id)
        return ip.floating_ip_address

    # --- Borrar (lo que hace borrar-vm-op.sh) --------------------------------

    def _floating_of(self, server) -> list:
        c = self._c()
        ips = []
        for port in self._call(lambda: list(c.network.ports(device_id=server.id))):
            ips += self._call(lambda p=port: list(c.network.ips(port_id=p.id)))
        return ips

    def _volumes_of(self, server) -> list:
        c = self._c()
        vols = []
        for v in server.attached_volumes or []:
            vol = self._call(c.block_storage.find_volume, v["id"], ignore_missing=True)
            if vol is not None:
                vols.append(vol)
        return vols

    def delete_plan(self, machine_id: str) -> DeletePlan:
        server = self._server(machine_id)
        plan = DeletePlan(delete=[f"La instancia «{server.name}» de OpenStack"])
        fips = self._floating_of(server)
        vols = self._volumes_of(server)
        for ip in fips:
            plan.delete.append(f"IP flotante {ip.floating_ip_address} (si marcas «Liberar»; "
                               "si no, se queda reservada en el proyecto)")
        for vol in vols:
            plan.keep.append(f"Volumen {vol.name or vol.id} ({vol.size} GB), salvo que marques "
                             "«Borrar también los volúmenes»")
        if fips:
            plan.options.append(Field("release_ips", "Liberar las IPs flotantes (devolverlas al pool)",
                                      "1", "checkbox"))
        if vols:
            plan.options.append(Field("delete_volumes",
                                      "Borrar también los volúmenes (sus datos se pierden)",
                                      "", "checkbox"))
        return plan

    def delete(self, machine_id: str, values: dict[str, str], log=None) -> list[str]:
        log = log or (lambda text: None)
        c = self._c()
        server = self._server(machine_id)
        notes = []

        def note(text):
            notes.append(text)
            log(text)

        fips = self._floating_of(server)
        vols = self._volumes_of(server) if "delete_volumes" in values else []
        for ip in fips:
            if "release_ips" in values:
                self._call(c.network.delete_ip, ip)
                note(f"IP flotante {ip.floating_ip_address} liberada.")
            else:
                self._call(c.network.update_ip, ip, port_id=None)
                note(f"IP flotante {ip.floating_ip_address} desasociada (sigue en el proyecto).")

        log("Borrando la instancia…")
        self._call(c.compute.delete_server, server)
        self._forget()
        deadline = time.monotonic() + DELETE_TIMEOUT
        while self._call(c.compute.find_server, server.id, ignore_missing=True) is not None:
            self._forget()
            if time.monotonic() > deadline:
                raise DriverError("OpenStack tarda en borrar la instancia; mira la lista en un rato.")
            time.sleep(2)
        note(f"Instancia «{server.name}» borrada.")
        from .. import db
        (db.DB_PATH.parent / "ssh" / f"known_hosts-{server.id}").unlink(missing_ok=True)

        for vol in vols:
            # Tras borrar la instancia, el volumen tarda un poco en quedar libre
            for _ in range(60):
                current = self._call(c.block_storage.find_volume, vol.id, ignore_missing=True)
                if current is None or current.status in ("available", "error"):
                    break
                time.sleep(2)
            if current is None:
                note(f"Volumen {vol.name or vol.id} ya borrado con la instancia.")
                continue
            self._call(c.block_storage.delete_volume, vol)
            note(f"Volumen {vol.name or vol.id} borrado.")
        self._forget()
        return notes
