"""OpenStack dentro de Hangar: lo de Horizon que se usa en clase.

Grupos de seguridad (y sus reglas), IPs flotantes, volúmenes, redes y subredes,
routers, pares de claves e imágenes. Cada página lee de la nube y cada acción es
un POST que vuelve a la página con un aviso. Todo es real en la nube: lo que
borra pide confirmación en las plantillas.
"""
from __future__ import annotations

import ipaddress
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from . import notify
from .common import templates
from .drivers import DRIVERS, DriverError
from .drivers.openstack_driver import image_source

router = APIRouter(prefix="/openstack")

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}$")
KEY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
SECTIONS = {
    "networks": "Redes", "routers": "Routers", "security-groups": "Grupos de seguridad",
    "floating-ips": "IPs flotantes", "volumes": "Volúmenes", "keypairs": "Pares de claves",
    "images": "Imágenes",
}
# Reglas típicas: (protocolo, puerto desde, puerto hasta)
RULE_PRESETS = {
    "ssh": ("SSH (22)", "tcp", 22, 22), "http": ("HTTP (80)", "tcp", 80, 80),
    "https": ("HTTPS (443)", "tcp", 443, 443), "icmp": ("ICMP (ping)", "icmp", None, None),
    "dns": ("DNS (53/udp)", "udp", 53, 53), "dns-tcp": ("DNS (53/tcp)", "tcp", 53, 53),
    "mysql": ("MySQL / MariaDB (3306)", "tcp", 3306, 3306),
    "postgres": ("PostgreSQL (5432)", "tcp", 5432, 5432), "mongodb": ("MongoDB (27017)", "tcp", 27017, 27017),
    "rdp": ("Escritorio remoto (3389)", "tcp", 3389, 3389),
    "all-tcp": ("Todo el TCP", "tcp", 1, 65535), "all-udp": ("Todo el UDP", "udp", 1, 65535),
    "custom": ("Personalizada…", "", None, None),
}
BUSY_VOLUME = {"creating", "attaching", "detaching", "extending", "deleting", "downloading",
               "reserved", "backing-up", "restoring-backup", "uploading"}
BUSY_IMAGE = {"queued", "saving", "importing", "uploading", "pending_delete"}


def _driver():
    return DRIVERS.get("openstack")


def _back(section: str, msg: str = "", error: str = "", anchor: str = "") -> RedirectResponse:
    query = f"?msg={quote(msg)}" if msg else (f"?error={quote(error)}" if error else "")
    return RedirectResponse(f"/openstack/{section}{query}{('#' + anchor) if anchor else ''}", 303)


def _do(section: str, action, done: str, anchor: str = "") -> RedirectResponse:
    """Hace la acción en la nube y vuelve a la página con el resultado."""
    d = _driver()
    if d is None:
        return RedirectResponse("/status#openstack", 303)
    try:
        result = action(d, d._c())
    except (DriverError, ValueError) as e:
        return _back(section, error=str(e), anchor=anchor)
    finally:
        d.invalidate()
    return _back(section, msg=result if isinstance(result, str) and result else done, anchor=anchor)


def _page(request: Request, section: str, loader, msg: str, error: str):
    d = _driver()
    if d is None:
        return RedirectResponse("/status#openstack", 303)
    ctx, load_error = {}, ""
    try:
        d.check_online()                 # sin conexión: avisar ya, no a los 40 s
        ctx = d.bounded(lambda: loader(d, d._c()))
        _prefetch(d, d._c())
    except DriverError as e:
        load_error = str(e)
    return templates.TemplateResponse(request, f"os_{section.replace('-', '_')}.html", {
        "section": section, "title": SECTIONS[section], "msg": msg,
        "error": error or load_error, **ctx,
    })


def _name(value: str, what: str = "Nombre") -> str:
    value = value.strip()
    if not NAME_RE.match(value):
        raise ValueError(f"{what} no válido: letras, números, espacios, '.', '_' o '-'.")
    return value


def _watch_volume(d, c, volume_id: str, name: str, doing: str) -> None:
    """Aviso del escritorio cuando el volumen deja de estar a medias."""
    def check():
        v = c.block_storage.get_volume(volume_id)
        if v.status in BUSY_VOLUME:
            return None
        d.invalidate()
        if v.status.startswith("error"):
            return f"El volumen «{name}» ha fallado ({doing})", True
        return f"Volumen «{name}» listo: {doing} ({v.size} GB, {v.status})", False
    notify.watch(check)


def _watch_image(d, c, image_id: str, name: str) -> None:
    def check():
        i = c.image.get_image(image_id)
        if i.status in BUSY_IMAGE:
            return None
        d.invalidate()
        if i.status != "active":
            return f"La imagen «{name}» ha fallado ({i.status})", True
        return f"Imagen «{name}» lista ({(i.size or 0) / 2**30:.1f} GiB)", False
    notify.watch(check)


def _sorted_servers(servers) -> list:
    return sorted(servers, key=lambda s: s.name.lower())


def _call(d, fn, *args, **kwargs):
    return d._call(fn, *args, **kwargs)


# Lo que leen las páginas. Se pide todo a la vez (no una petición detrás de otra,
# que con la VPN son varios segundos) y se guarda un momento: pasar de una sección
# a otra no vuelve a preguntar a la nube. Cualquier acción desde Hangar lo borra.
LIST_TTL = 20
LISTERS = {
    "networks": lambda c: list(c.network.networks()),
    "subnets": lambda c: list(c.network.subnets()),
    "ports": lambda c: list(c.network.ports()),
    "routers": lambda c: list(c.network.routers()),
    "floating_ips": lambda c: list(c.network.ips()),
    "security_groups": lambda c: list(c.network.security_groups()),
    "security_group_rules": lambda c: list(c.network.security_group_rules()),
    "volumes": lambda c: list(c.block_storage.volumes(details=True)),
    "images": lambda c: list(c.image.images()),
    "keypairs": lambda c: list(c.compute.keypairs()),
}
_fetch_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="hangar-os-lists")
_warm_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hangar-os-warm")
_live: set[str] = set()      # listas con algo a medias (creándose…): siempre frescas


def _lists(d, c, *names: str) -> dict:
    """Las listas pedidas, a la vez; «servers» sale de la caché del driver."""
    now, out, missing = time.monotonic(), {}, []
    for name in names:
        hit = d._catalog.get("ui:" + name)
        if hit and now - hit[0] < LIST_TTL:
            out[name] = hit[1]
        else:
            missing.append(name)
    jobs = {n: _fetch_pool.submit(_call, d, d._servers) if n == "servers"
            else _fetch_pool.submit(_call, d, LISTERS[n], c) for n in missing}
    for name, job in jobs.items():
        out[name] = job.result()
        if name != "servers" and name not in _live:
            d._catalog["ui:" + name] = (time.monotonic(), out[name])
    return out


def _keep_live(d, name: str, busy: bool, data: list) -> None:
    """Mientras algo está cambiando (un volumen creándose…) esa lista no se guarda:
    la página se recarga sola y tiene que ver el estado nuevo."""
    if busy:
        _live.add(name)
        d._catalog.pop("ui:" + name, None)
    elif name in _live:
        _live.discard(name)
        d._catalog["ui:" + name] = (time.monotonic(), data)


def _prefetch(d, c) -> None:
    """Mientras se mira una sección, se van pidiendo las demás: al pinchar en
    otra ya está todo y sale al momento."""
    def warm():
        try:
            _lists(d, c, *LISTERS)
        except Exception:                   # noqa: BLE001 — la página ya avisará
            pass
    _warm_pool.submit(warm)


# --- Grupos de seguridad -------------------------------------------------------

def _rule_text(rule) -> dict:
    proto = rule.protocol or "cualquiera"
    if rule.port_range_min is None:
        ports = "todos" if proto in ("tcp", "udp", "cualquiera") else "—"
    elif rule.port_range_min == rule.port_range_max:
        ports = str(rule.port_range_min)
    else:
        ports = f"{rule.port_range_min}–{rule.port_range_max}"
    if proto == "icmp":
        ports = "—"
    remote = rule.remote_ip_prefix or ("grupo " + (rule.remote_group_id or "")[:8] if rule.remote_group_id
                                       else ("0.0.0.0/0" if rule.ether_type == "IPv4" else "::/0"))
    return {"id": rule.id, "direction": rule.direction, "ether": rule.ether_type,
            "proto": proto, "ports": ports, "remote": remote}


@router.get("/security-groups")
def security_groups(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        L = _lists(d, c, "security_groups", "security_group_rules", "servers")
        groups = sorted(L["security_groups"], key=lambda g: g.name)
        rules = L["security_group_rules"]
        servers = _sorted_servers(L["servers"])
        names = {g.id: g.name for g in groups}
        out = []
        for g in groups:
            own = [r for r in rules if r.security_group_id == g.id]
            own.sort(key=lambda r: (r.direction != "ingress", r.ether_type, r.protocol or "", r.port_range_min or 0))
            rows = [_rule_text(r) for r in own]
            for row, r in zip(rows, own):
                if r.remote_group_id:
                    row["remote"] = f"grupo «{names.get(r.remote_group_id, r.remote_group_id[:8])}»"
            using = [s for s in servers if g.name in {x["name"] for x in s.security_groups or []}]
            out.append({"id": g.id, "name": g.name, "description": g.description, "rules": rows,
                        "servers": using, "others": [s for s in servers if s not in using]})
        return {"groups": out, "presets": RULE_PRESETS}
    return _page(request, "security-groups", load, msg, error)


@router.post("/security-groups/create")
def sg_create(name: str = Form(""), description: str = Form("")):
    def act(d, c):
        n = _name(name)
        g = _call(d, c.network.create_security_group, name=n, description=description.strip())
        return f"Grupo «{g.name}» creado. Añádele reglas: sin ellas no deja entrar nada."
    return _do("security-groups", act, "")


@router.post("/security-groups/{group_id}/delete")
def sg_delete(group_id: str):
    def act(d, c):
        g = _call(d, c.network.get_security_group, group_id)
        if g.name == "default":
            raise ValueError("El grupo «default» no se puede borrar.")
        _call(d, c.network.delete_security_group, g)
        return f"Grupo «{g.name}» borrado."
    return _do("security-groups", act, "")


@router.post("/security-groups/{group_id}/rules")
def sg_rule_add(group_id: str, preset: str = Form("ssh"), protocol: str = Form(""),
                port_from: str = Form(""), port_to: str = Form(""), remote: str = Form("0.0.0.0/0"),
                direction: str = Form("ingress")):
    def act(d, c):
        if preset not in RULE_PRESETS:
            raise ValueError("Elige un tipo de regla.")
        label, proto, low, high = RULE_PRESETS[preset]
        if preset == "custom":
            proto = protocol.strip().lower()
            if proto not in ("tcp", "udp", "icmp", ""):
                raise ValueError("Protocolo: tcp, udp, icmp o vacío (cualquiera).")
            low = int(port_from) if port_from.strip() else None
            high = int(port_to) if port_to.strip() else low
            for p in (low, high):
                if p is not None and not 1 <= p <= 65535:
                    raise ValueError("Los puertos van del 1 al 65535.")
            if low and high and high < low:
                raise ValueError("El puerto final no puede ser menor que el inicial.")
            label = f"{proto or 'todo'} {low or ''}{'-' + str(high) if high and high != low else ''}".strip()
        try:
            net = ipaddress.ip_network(remote.strip() or "0.0.0.0/0", strict=False)
        except ValueError as e:
            raise ValueError(f"Origen no válido: pon una red como 0.0.0.0/0 o 10.0.0.0/24 ({e}).") from e
        if direction not in ("ingress", "egress"):
            raise ValueError("Dirección no válida.")
        attrs = {"security_group_id": group_id, "direction": direction,
                 "ethertype": "IPv6" if net.version == 6 else "IPv4", "remote_ip_prefix": str(net)}
        if proto:
            attrs["protocol"] = proto
        if proto in ("tcp", "udp") and low is not None:
            attrs["port_range_min"], attrs["port_range_max"] = low, high
        _call(d, c.network.create_security_group_rule, **attrs)
        return f"Regla añadida: {label} desde {net}."
    return _do("security-groups", act, "", anchor=f"g-{group_id}")


@router.post("/security-groups/{group_id}/rules/{rule_id}/delete")
def sg_rule_delete(group_id: str, rule_id: str):
    def act(d, c):
        _call(d, c.network.delete_security_group_rule, rule_id, ignore_missing=False)
        return "Regla quitada."
    return _do("security-groups", act, "", anchor=f"g-{group_id}")


@router.post("/security-groups/{group_id}/servers")
def sg_server(group_id: str, server_id: str = Form(""), action: str = Form("add")):
    def act(d, c):
        g = _call(d, c.network.get_security_group, group_id)
        s = _call(d, c.compute.get_server, server_id)
        if action == "remove":
            _call(d, c.compute.remove_security_group_from_server, s, g)
            return f"«{g.name}» quitado de {s.name}."
        _call(d, c.compute.add_security_group_to_server, s, g)
        return f"«{g.name}» aplicado a {s.name}."
    return _do("security-groups", act, "", anchor=f"g-{group_id}")


# --- IPs flotantes ------------------------------------------------------------------

def _port_choices(L: dict) -> list[dict]:
    """Puertos de instancias a los que se les puede asociar una IP flotante."""
    servers = {s.id: s.name for s in L["servers"]}
    nets = {n.id: n.name for n in L["networks"]}
    out = []
    for p in L["ports"]:
        if p.device_id in servers and (p.device_owner or "").startswith("compute:"):
            for f in p.fixed_ips or []:
                if ":" in f.get("ip_address", ""):
                    continue
                out.append({"port": p.id, "label": f"{servers[p.device_id]} · {f['ip_address']} "
                                                   f"({nets.get(p.network_id, '?')})",
                            "server": servers[p.device_id], "ip": f["ip_address"]})
    return sorted(out, key=lambda x: x["label"].lower())


@router.get("/floating-ips")
def floating_ips(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        L = _lists(d, c, "floating_ips", "servers", "networks", "ports")
        ips = sorted(L["floating_ips"], key=lambda i: tuple(
            int(x) for x in i.floating_ip_address.split(".")))
        ports = _port_choices(L)
        by_port = {p["port"]: p for p in ports}
        nets = {n.id: n.name for n in L["networks"] if n.is_router_external}
        rows = [{"id": i.id, "ip": i.floating_ip_address, "net": nets.get(i.floating_network_id, "?"),
                 "port": i.port_id, "fixed": i.fixed_ip_address,
                 "server": by_port.get(i.port_id, {}).get("server", "") if i.port_id else ""} for i in ips]
        used = {i.port_id for i in ips if i.port_id}
        return {"ips": rows, "ports": [p for p in ports if p["port"] not in used],
                "ext_nets": list(nets.items())}
    return _page(request, "floating-ips", load, msg, error)


@router.post("/floating-ips/allocate")
def fip_allocate(network_id: str = Form("")):
    def act(d, c):
        ip = _call(d, c.network.create_ip, floating_network_id=network_id)
        return f"IP flotante {ip.floating_ip_address} reservada para tu proyecto."
    return _do("floating-ips", act, "")


@router.post("/floating-ips/{ip_id}/associate")
def fip_associate(ip_id: str, port_id: str = Form("")):
    def act(d, c):
        if not port_id:
            raise ValueError("Elige la instancia.")
        ip = _call(d, c.network.update_ip, ip_id, port_id=port_id)
        return f"{ip.floating_ip_address} asociada."
    return _do("floating-ips", act, "")


@router.post("/floating-ips/{ip_id}/disassociate")
def fip_disassociate(ip_id: str):
    def act(d, c):
        ip = _call(d, c.network.update_ip, ip_id, port_id=None)
        return f"{ip.floating_ip_address} desasociada: sigue reservada en tu proyecto."
    return _do("floating-ips", act, "")


@router.post("/floating-ips/{ip_id}/release")
def fip_release(ip_id: str):
    def act(d, c):
        ip = _call(d, c.network.get_ip, ip_id)
        _call(d, c.network.delete_ip, ip)
        return f"{ip.floating_ip_address} liberada (devuelta al pool)."
    return _do("floating-ips", act, "")


# --- Volúmenes ------------------------------------------------------------------------

@router.get("/volumes")
def volumes(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        L = _lists(d, c, "volumes", "images", "servers")
        servers = {s.id: s.name for s in L["servers"]}
        vols = sorted(L["volumes"],
                      key=lambda v: (v.name or v.id).lower())
        rows = []
        for v in vols:
            att = [(servers.get(a.get("server_id"), (a.get("server_id") or "?")[:8]), a.get("device", ""))
                   for a in v.attachments or []]
            rows.append({"id": v.id, "name": v.name or v.id[:8], "size": v.size, "status": v.status,
                         "attached": att, "bootable": str(v.is_bootable).lower() == "true",
                         "description": v.description or "", "busy": v.status in BUSY_VOLUME})
        images = sorted((i for i in L["images"] if i.status == "active"),
                        key=lambda i: (i.name or "").lower())
        _keep_live(d, "volumes", any(r["busy"] for r in rows), L["volumes"])
        return {"volumes": rows, "servers": _sorted_servers(L["servers"]), "images": images,
                "busy": any(r["busy"] for r in rows)}
    return _page(request, "volumes", load, msg, error)


@router.post("/volumes/create")
def vol_create(name: str = Form(""), size: str = Form("1"), image_id: str = Form(""),
               description: str = Form("")):
    def act(d, c):
        n = _name(name)
        gb = int(size or 0)
        if gb < 1:
            raise ValueError("El tamaño es en GB y como mínimo 1.")
        attrs = {"name": n, "size": gb, "description": description.strip()}
        if image_id:
            attrs["image_id"] = image_id
        v = _call(d, c.block_storage.create_volume, **attrs)
        _watch_volume(d, c, v.id, n, "creado")
        return f"Creando el volumen «{n}» de {gb} GB…"
    return _do("volumes", act, "")


@router.post("/volumes/{volume_id}/attach")
def vol_attach(volume_id: str, server_id: str = Form("")):
    def act(d, c):
        if not server_id:
            raise ValueError("Elige la instancia.")
        s = _call(d, c.compute.get_server, server_id)
        _call(d, c.compute.create_volume_attachment, s, volume_id=volume_id)
        return f"Conectando el volumen a {s.name}… Dentro aparecerá como un disco nuevo (lsblk)."
    return _do("volumes", act, "")


@router.post("/volumes/{volume_id}/detach")
def vol_detach(volume_id: str):
    def act(d, c):
        v = _call(d, c.block_storage.get_volume, volume_id)
        for a in v.attachments or []:
            _call(d, c.compute.delete_volume_attachment, a["server_id"], volume_id)
        return f"Desconectando «{v.name or v.id[:8]}»… Desmóntalo antes dentro de la instancia."
    return _do("volumes", act, "")


@router.post("/volumes/{volume_id}/extend")
def vol_extend(volume_id: str, size: str = Form("")):
    def act(d, c):
        v = _call(d, c.block_storage.get_volume, volume_id)
        gb = int(size or 0)
        if gb <= v.size:
            raise ValueError(f"El tamaño nuevo tiene que ser mayor que {v.size} GB.")
        _call(d, c.block_storage.extend_volume, v, gb)
        _watch_volume(d, c, v.id, v.name or v.id[:8], f"ampliado a {gb} GB")
        return f"Ampliando «{v.name or v.id[:8]}» a {gb} GB. Dentro, amplía también la partición."
    return _do("volumes", act, "")


@router.post("/volumes/{volume_id}/delete")
def vol_delete(volume_id: str):
    def act(d, c):
        v = _call(d, c.block_storage.get_volume, volume_id)
        if v.attachments:
            raise ValueError("Está conectado a una instancia: desconéctalo antes de borrarlo.")
        _call(d, c.block_storage.delete_volume, v)
        return f"Borrando «{v.name or v.id[:8]}»…"
    return _do("volumes", act, "")


# --- Redes y subredes -----------------------------------------------------------------

@router.get("/networks")
def networks(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        project = d._c().current_project_id
        L = _lists(d, c, "networks", "subnets", "ports", "servers")
        nets = sorted(L["networks"], key=lambda n: (not n.is_router_external, n.name.lower()))
        subnets = L["subnets"]
        ports = L["ports"]
        servers = {s.id: s.name for s in L["servers"]}
        out = []
        for n in nets:
            subs = [s for s in subnets if s.network_id == n.id]
            members = sorted({servers[p.device_id] for p in ports
                              if p.network_id == n.id and p.device_id in servers})
            routers = sum(1 for p in ports if p.network_id == n.id
                          and (p.device_owner or "").startswith("network:router_interface"))
            out.append({"id": n.id, "name": n.name, "external": n.is_router_external,
                        "shared": n.is_shared, "mine": n.project_id == project,
                        "subnets": subs, "servers": members, "routers": routers})
        return {"networks": out}
    return _page(request, "networks", load, msg, error)


def _subnet_attrs(network_id: str, name: str, cidr: str, gateway: str, no_gateway: str,
                  dhcp: str, dns: str) -> dict:
    try:
        net = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError as e:
        raise ValueError(f"Subred no válida (ej. 10.0.10.0/24): {e}") from e
    attrs = {"network_id": network_id, "name": name, "cidr": str(net), "ip_version": net.version,
             "enable_dhcp": bool(dhcp)}
    if no_gateway:
        attrs["gateway_ip"] = None
    elif gateway.strip():
        gw = ipaddress.ip_address(gateway.strip())
        if gw not in net:
            raise ValueError(f"La puerta de enlace {gw} no está dentro de {net}.")
        attrs["gateway_ip"] = str(gw)
    servers = [s for s in re.split(r"[\s,]+", dns.strip()) if s]
    for s in servers:
        ipaddress.ip_address(s)
    if servers:
        attrs["dns_nameservers"] = servers
    return attrs


@router.post("/networks/create")
def net_create(name: str = Form(""), cidr: str = Form(""), gateway: str = Form(""),
               no_gateway: str = Form(""), dhcp: str = Form(""), dns: str = Form("")):
    def act(d, c):
        n = _name(name)
        attrs = _subnet_attrs("", f"{n}-subred", cidr, gateway, no_gateway, dhcp, dns)   # valida antes
        net = _call(d, c.network.create_network, name=n)
        try:
            attrs["network_id"] = net.id
            _call(d, c.network.create_subnet, **attrs)
        except DriverError:
            _call(d, c.network.delete_network, net)     # sin subred no sirve: se deshace
            raise
        return f"Red «{n}» creada con la subred {attrs['cidr']}. Para que salga a Internet, conéctala a un router."
    return _do("networks", act, "")


@router.post("/networks/{network_id}/subnets")
def subnet_add(network_id: str, name: str = Form(""), cidr: str = Form(""), gateway: str = Form(""),
               no_gateway: str = Form(""), dhcp: str = Form(""), dns: str = Form("")):
    def act(d, c):
        attrs = _subnet_attrs(network_id, _name(name, "Nombre de la subred"), cidr, gateway,
                              no_gateway, dhcp, dns)
        _call(d, c.network.create_subnet, **attrs)
        return f"Subred {attrs['cidr']} añadida."
    return _do("networks", act, "", anchor=f"n-{network_id}")


@router.post("/subnets/{subnet_id}/delete")
def subnet_delete(subnet_id: str):
    def act(d, c):
        s = _call(d, c.network.get_subnet, subnet_id)
        _call(d, c.network.delete_subnet, s)
        return f"Subred {s.cidr} borrada."
    return _do("networks", act, "")


@router.post("/networks/{network_id}/delete")
def net_delete(network_id: str):
    def act(d, c):
        n = _call(d, c.network.get_network, network_id)
        _call(d, c.network.delete_network, n)
        return f"Red «{n.name}» borrada."
    return _do("networks", act, "")


# --- Routers ------------------------------------------------------------------------------

@router.get("/routers")
def routers(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        L = _lists(d, c, "networks", "subnets", "ports", "routers")
        nets = {n.id: n for n in L["networks"]}
        subnets = {s.id: s for s in L["subnets"]}
        ports = L["ports"]
        out, attached = [], set()
        for r in sorted(L["routers"], key=lambda r: r.name.lower()):
            gw = r.external_gateway_info or {}
            ifaces = []
            for p in ports:
                if p.device_id == r.id and (p.device_owner or "").startswith("network:router_interface"):
                    for f in p.fixed_ips or []:
                        s = subnets.get(f.get("subnet_id"))
                        attached.add(f.get("subnet_id"))
                        ifaces.append({"subnet": f.get("subnet_id"), "ip": f.get("ip_address"),
                                       "cidr": s.cidr if s else "?",
                                       "net": nets[s.network_id].name if s and s.network_id in nets else "?"})
            out.append({"id": r.id, "name": r.name, "status": r.status,
                        "gw_net": nets[gw["network_id"]].name if gw.get("network_id") in nets else "",
                        "gw_ip": ", ".join(f["ip_address"] for f in gw.get("external_fixed_ips") or []),
                        "ifaces": ifaces})
        free = [{"id": s.id, "label": f"{nets[s.network_id].name} · {s.cidr}"}
                for s in subnets.values() if s.id not in attached and s.network_id in nets
                and not nets[s.network_id].is_router_external]
        return {"routers": out, "free_subnets": sorted(free, key=lambda x: x["label"].lower()),
                "ext_nets": [(n.id, n.name) for n in nets.values() if n.is_router_external]}
    return _page(request, "routers", load, msg, error)


@router.post("/routers/create")
def router_create(name: str = Form(""), external: str = Form("")):
    def act(d, c):
        attrs = {"name": _name(name)}
        if external:
            attrs["external_gateway_info"] = {"network_id": external}
        r = _call(d, c.network.create_router, **attrs)
        return f"Router «{r.name}» creado. Ahora conéctale las subredes."
    return _do("routers", act, "")


@router.post("/routers/{router_id}/gateway")
def router_gateway(router_id: str, network_id: str = Form("")):
    def act(d, c):
        r = _call(d, c.network.get_router, router_id)
        if network_id:
            _call(d, c.network.update_router, r, external_gateway_info={"network_id": network_id})
            return f"«{r.name}» ya tiene salida al exterior."
        _call(d, c.network.update_router, r, external_gateway_info={})
        return f"«{r.name}» ya no tiene salida al exterior."
    return _do("routers", act, "", anchor=f"r-{router_id}")


@router.post("/routers/{router_id}/interfaces")
def router_iface_add(router_id: str, subnet_id: str = Form("")):
    def act(d, c):
        if not subnet_id:
            raise ValueError("Elige la subred.")
        r = _call(d, c.network.get_router, router_id)
        _call(d, c.network.add_interface_to_router, r, subnet_id=subnet_id)
        return f"Subred conectada a «{r.name}»."
    return _do("routers", act, "", anchor=f"r-{router_id}")


@router.post("/routers/{router_id}/interfaces/{subnet_id}/delete")
def router_iface_delete(router_id: str, subnet_id: str):
    def act(d, c):
        r = _call(d, c.network.get_router, router_id)
        _call(d, c.network.remove_interface_from_router, r, subnet_id=subnet_id)
        return f"Subred desconectada de «{r.name}»."
    return _do("routers", act, "", anchor=f"r-{router_id}")


@router.post("/routers/{router_id}/delete")
def router_delete(router_id: str):
    def act(d, c):
        r = _call(d, c.network.get_router, router_id)
        # Como en Horizon, primero hay que quitarle las interfaces: aquí se hace solo
        for p in _call(d, lambda: list(c.network.ports(device_id=router_id))):
            if (p.device_owner or "").startswith("network:router_interface"):
                for f in p.fixed_ips or []:
                    _call(d, c.network.remove_interface_from_router, r, subnet_id=f["subnet_id"])
        _call(d, c.network.delete_router, r)
        return f"Router «{r.name}» borrado."
    return _do("routers", act, "")


# --- Pares de claves ----------------------------------------------------------------------

def _local_public_keys() -> list[Path]:
    ssh = Path.home() / ".ssh"
    return sorted(ssh.glob("*.pub")) if ssh.is_dir() else []


@router.get("/keypairs")
def keypairs(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        keys = sorted(_lists(d, c, "keypairs")["keypairs"], key=lambda k: k.name.lower())
        return {"keys": keys, "local_keys": [p.name for p in _local_public_keys()]}
    return _page(request, "keypairs", load, msg, error)


@router.post("/keypairs/create")
def key_create(name: str = Form("")):
    def act(d, c):
        n = name.strip()
        if not KEY_NAME_RE.match(n):
            raise ValueError("Nombre no válido: letras, números, '.', '_' o '-' (sin espacios).")
        target = Path.home() / ".ssh" / f"{n}.pem"
        if target.exists():
            raise ValueError(f"Ya tienes un fichero {target}: elige otro nombre.")
        key = _call(d, c.compute.create_keypair, name=n)
        # La privada solo la da OpenStack una vez: se guarda en ~/.ssh, solo para ti
        target.parent.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key.private_key)
        return (f"Par «{n}» creado. Tu clave privada está en {target} (solo tú puedes leerla): "
                f"ssh -i {target} usuario@IP")
    return _do("keypairs", act, "")


@router.post("/keypairs/import")
def key_import(name: str = Form(""), public_key: str = Form(""), local: str = Form("")):
    def act(d, c):
        n = name.strip()
        if not KEY_NAME_RE.match(n):
            raise ValueError("Nombre no válido: letras, números, '.', '_' o '-' (sin espacios).")
        text = public_key.strip()
        if local:
            match = [p for p in _local_public_keys() if p.name == local]
            if not match:
                raise ValueError("Esa clave ya no está en ~/.ssh.")
            text = match[0].read_text().strip()
        if not re.match(r"^(ssh-(rsa|ed25519|dss)|ecdsa-sha2-\S+) [A-Za-z0-9+/=]+", text):
            raise ValueError("Eso no parece una clave pública SSH (empieza por ssh-ed25519, ssh-rsa…).")
        _call(d, c.compute.create_keypair, name=n, public_key=text)
        return f"Clave «{n}» importada. Elígela al crear instancias."
    return _do("keypairs", act, "")


@router.post("/keypairs/{name}/delete")
def key_delete(name: str):
    def act(d, c):
        _call(d, c.compute.delete_keypair, name, ignore_missing=False)
        return f"Par «{name}» borrado de OpenStack (tu fichero local, si lo había, sigue ahí)."
    return _do("keypairs", act, "")


# --- Imágenes ---------------------------------------------------------------------------

@router.get("/images")
def images(request: Request, msg: str = "", error: str = ""):
    def load(d, c):
        project = d._c().current_project_id
        L = _lists(d, c, "images", "servers")
        servers = {s.id: s.name for s in L["servers"]}
        rows = []
        for i in L["images"]:
            props = i.properties or {}
            source = image_source(i)
            rows.append({"id": i.id, "name": i.name or i.id[:8], "status": i.status,
                         "size": i.size or 0, "visibility": i.visibility, "min_disk": i.min_disk,
                         "created": (i.created_at or "").replace("T", " ")[:16],
                         "mine": i.owner == project, "busy": i.status in BUSY_IMAGE,
                         "snapshot_of": servers.get(source, "") if source else "",
                         "is_snapshot": bool(source) or props.get("image_type") == "snapshot"})
        rows.sort(key=lambda r: (not r["mine"], r["name"].lower()))
        _keep_live(d, "images", any(r["busy"] for r in rows), L["images"])
        return {"images": rows, "servers": _sorted_servers(L["servers"]), "busy": any(r["busy"] for r in rows)}
    return _page(request, "images", load, msg, error)


@router.post("/images/snapshot")
def image_snapshot(server_id: str = Form(""), name: str = Form("")):
    def act(d, c):
        s = _call(d, c.compute.get_server, server_id)
        n = _name(name)
        image = _call(d, c.compute.create_server_image, s, n)
        _watch_image(d, c, getattr(image, "id", image), n)
        return f"Creando la imagen «{n}» de {s.name}… tarda unos minutos."
    return _do("images", act, "")


@router.post("/images/{image_id}/delete")
def image_delete(image_id: str):
    def act(d, c):
        i = _call(d, c.image.get_image, image_id)
        if i.owner != d._c().current_project_id:
            raise ValueError("Esa imagen no es de tu proyecto: no puedes borrarla.")
        _call(d, c.image.delete_image, i)
        return f"Imagen «{i.name}» borrada."
    return _do("images", act, "")

