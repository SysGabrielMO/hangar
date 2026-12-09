"""Buscador global (Ctrl+K): todo lo que se puede abrir en Hangar, en una lista.

El navegador pide el índice al abrir el buscador y filtra él mismo mientras
escribes. OpenStack va aparte (?part=openstack) para que lo local salga al
momento aunque la nube tarde.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.parse import quote

from fastapi import APIRouter

from . import db
from .common import list_all
from .drivers import DRIVERS, DriverError

router = APIRouter()
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hangar-search")
LOCAL_WAIT = 3              # las redes de libvirt/Docker, como mucho esto
CLOUD_WAIT = 4              # y la nube, esto (casi siempre está ya precargada)

STATE_ES = {"running": "encendida", "stopped": "apagada", "paused": "en pausa"}


def _item(title: str, url: str, group: str, sub: str = "", icon: str = "") -> dict:
    return {"t": title, "u": url, "g": group, "s": sub, "i": icon}


def _sections() -> list[dict]:
    items = [
        _item("Máquinas", "/", "Sección", "La portada", "server"),
        _item("Consolas", "/consoles", "Sección", "Terminales en pestañas", "terminal"),
        _item("Redes", "/networks", "Sección", "Redes de libvirt, bridges y Docker", "network"),
        _item("Estado", "/status", "Sección", "Comprobaciones, copia de seguridad y actualizar", "activity"),
    ]
    for kind, driver in DRIVERS.items():
        items.append(_item(f"Nueva máquina {driver.label}", f"/new/{kind}", "Crear",
                           "", "plus"))
    if "openstack" in DRIVERS:
        from .openstack_ui import SECTIONS
        items.append(_item("Instancias de OpenStack", "/?kind=openstack", "OpenStack", "", "layers"))
        items.append(_item("Topología de red", "/openstack/topology", "OpenStack",
                           "El dibujo de Horizon", "network"))
        items += [_item(title, f"/openstack/{key}", "OpenStack", "", "layers")
                  for key, title in SECTIONS.items()]
    items += [_item(name, f"/?module={quote(key)}", "Módulo", key, "list")
              for key, name in db.MODULES.items()]
    return items


def _machines() -> list[dict]:
    machines, _ = list_all()
    meta = db.all_meta()
    items = []
    for m in sorted(machines, key=lambda m: m.name.lower()):
        info = meta.get((m.kind, m.id))
        sub = " · ".join(x for x in [DRIVERS[m.kind].label if m.kind in DRIVERS else m.kind,
                                     STATE_ES.get(m.state, m.state), ", ".join(m.ips[:2]),
                                     info.description if info else ""] if x)
        items.append(_item(m.name, f"/m/{m.kind}/{quote(m.id, safe='')}", "Máquina", sub, "server"))
    return items


def _local_networks() -> list[dict]:
    from .networks import _networks
    libvirt_nets, docker_nets, _ = _networks()
    return ([_item(n.name, f"/networks#net-libvirt-{quote(n.name)}", "Red", "libvirt", "network")
             for n in libvirt_nets]
            + [_item(n.name, f"/networks#net-docker-{quote(n.name)}", "Red", "Docker", "network")
               for n in docker_nets])


def _openstack() -> list[dict]:
    d = DRIVERS.get("openstack")
    if d is None or d.offline_error():
        return []
    from .openstack_ui import _lists
    lists = _lists(d, d._c(), "networks", "routers", "security_groups", "volumes", "images",
                   "keypairs", "floating_ips")
    project = d._c().current_project_id
    os = "OpenStack · "
    items = [_item(n.name, f"/openstack/networks#n-{n.id}", "Red", os + "red"
                   + (" externa" if n.is_router_external else ""), "network")
             for n in lists["networks"]]
    items += [_item(r.name, f"/openstack/routers#r-{r.id}", "Router", os + "router", "router")
              for r in lists["routers"]]
    items += [_item(g.name, f"/openstack/security-groups#g-{g.id}", "Grupo de seguridad",
                    os + (g.description or "grupo de seguridad"), "shield")
              for g in lists["security_groups"]]
    items += [_item(v.name or v.id[:8], f"/openstack/volumes#v-{v.id}", "Volumen",
                    f"{os}{v.size} GB · {v.status}", "disk") for v in lists["volumes"]]
    items += [_item(i.name or i.id[:8], f"/openstack/images#i-{i.id}", "Imagen",
                    os + ("tuya" if i.owner == project else "pública"), "image")
              for i in lists["images"]]
    items += [_item(k.name, f"/openstack/keypairs#k-{k.name}", "Par de claves", os + "clave SSH", "key")
              for k in lists["keypairs"]]
    items += [_item(f.floating_ip_address, f"/openstack/floating-ips#f-{f.id}", "IP flotante",
                    os + ("asociada" if f.port_id else "libre"), "globe")
              for f in lists["floating_ips"]]
    return items


def _bounded(fn, wait: float) -> list[dict]:
    try:
        return _pool.submit(fn).result(timeout=wait)
    except (FutureTimeout, DriverError, Exception):     # noqa: BLE001 — el buscador nunca falla
        return []


@router.get("/api/search-index")
def search_index(part: str = ""):
    if part == "openstack":
        return {"items": _bounded(_openstack, CLOUD_WAIT)}
    networks = _pool.submit(_local_networks)
    items = _sections() + _machines()
    try:
        items += networks.result(timeout=LOCAL_WAIT)
    except Exception:            # noqa: BLE001
        pass
    return {"items": items, "openstack": "openstack" in DRIVERS}
