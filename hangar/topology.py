"""Dibujo de la topología de red de OpenStack, como el de Horizon.

Cada red es una barra vertical de color; routers e instancias son cajas, una por
fila, pegadas a la primera red de la que cuelgan y unidas con líneas del color de
cada red, con la IP que tienen en ella. Aquí solo se calculan las coordenadas; la
plantilla pinta el SVG.
"""
from __future__ import annotations

# Los colores de Horizon (d3 category10), para que se reconozca de un vistazo
COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
          "#8c564b", "#e377c2", "#17becf", "#bcbd22", "#7f7f7f"]
MARGIN = 40
COL = 360            # distancia entre redes: caja + las IP de los dos lados
BAR = 16             # grosor de la barra de cada red
TOP = 30
ROW = 74             # alto de cada fila (un router o una instancia)
BOX_W, BOX_H = 124, 50
GAP = 132            # de la barra a la caja: cabe la IP encima de la línea


def layout(data: dict) -> dict:
    networks, devices = data["networks"], data["devices"]

    # Orden de las redes: la externa primero; luego en el orden en que aparecen
    # en routers e instancias (así las líneas cruzan lo menos posible)
    order: list[str] = [n["id"] for n in networks if n["external"]]
    for device in devices:
        for net_id, _ in device["links"]:
            if net_id not in order:
                order.append(net_id)
    order += [n["id"] for n in networks if n["id"] not in order]
    by_id = {n["id"]: n for n in networks}
    order = [i for i in order if i in by_id]
    column = {net_id: i for i, net_id in enumerate(order)}

    rows = [d for d in devices if any(n in column for n, _ in d["links"])]
    loose = [d for d in devices if d not in rows]          # sin red: se listan aparte
    height = TOP + max(len(rows), 1) * ROW + 160
    bars = []
    for i, net_id in enumerate(order):
        n = by_id[net_id]
        bars.append({**n, "x": MARGIN + i * COL, "color": COLORS[i % len(COLORS)],
                     "y1": TOP, "y2": height - 20, "mid": (TOP + height - 20) / 2})
    color = {b["id"]: b["color"] for b in bars}
    x_of = {b["id"]: b["x"] + BAR / 2 for b in bars}

    boxes = []
    for r, device in enumerate(rows):
        links = [(n, ip) for n, ip in device["links"] if n in column]
        links.sort(key=lambda link: column[link[0]])
        y = TOP + 50 + r * ROW
        first = links[0][0]
        bx = x_of[first] + GAP
        lines = []
        # Hacia la red de la izquierda (la primera), una línea al centro de la caja;
        # hacia las demás, repartidas a lo alto de la caja como hace Horizon
        right = links[1:]
        lines.append({"x1": x_of[first], "x2": bx, "y": y + BOX_H / 2, "color": color[first],
                      "ip": links[0][1], "label_x": x_of[first] + BAR / 2 + 6, "anchor": "start"})
        for k, (net_id, ip) in enumerate(right):
            ly = y + BOX_H / 2 if len(right) == 1 else y + 12 + k * (BOX_H - 24) / max(len(right) - 1, 1)
            # La IP va junto a la caja si la red es la de al lado; si la línea cruza
            # otras redes, junto a su propia barra, para no caer encima de las otras
            adjacent = column[net_id] == column[first] + 1
            lines.append({"x1": bx + BOX_W, "x2": x_of[net_id], "y": ly, "color": color[net_id],
                          "ip": ip,
                          "label_x": bx + BOX_W + 8 if adjacent else x_of[net_id] - BAR / 2 - 6,
                          "anchor": "start" if adjacent else "end"})
        boxes.append({**device, "x": bx, "y": y, "lines": lines})

    width = MARGIN * 2 + max(len(order) - 1, 0) * COL + BAR
    width = max(width, max((b["x"] + BOX_W + 120 for b in boxes), default=0))
    return {"width": width, "height": height, "bars": bars, "boxes": boxes, "loose": loose,
            "box_w": BOX_W, "box_h": BOX_H, "bar_w": BAR}
