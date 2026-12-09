// Hangar · comportamiento de la interfaz (sin dependencias).

// base.html deja en HANGAR_ICONS la URL del sprite con su versión
const ICONS = window.HANGAR_ICONS || "/static/icons.svg";
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="${ICONS}#${name}"/></svg>`;

const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

// Igual que human_bytes() del servidor
const fmtBytes = (n) => {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${i <= 1 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
};

function toast(text, isError = false) {
  const box = document.getElementById("toasts");
  if (!box) return;
  const item = document.createElement("div");
  item.className = "toast" + (isError ? " error" : "");
  item.textContent = text;
  box.appendChild(item);
  setTimeout(() => item.remove(), 4500);
}

// Los avisos de «hecho» que trae la página pasan a ser flotantes: no empujan el
// contenido y se van solos. Sin JavaScript se quedan como banda. Los errores no se tocan.
document.querySelectorAll(".alert[data-toast]").forEach((alert) => {
  toast(alert.textContent.trim());
  alert.remove();
});
// ...y se quitan de la dirección, para que recargar o volver atrás no los repita
(() => {
  const url = new URL(location.href);
  if (!url.searchParams.has("msg")) return;
  url.searchParams.delete("msg");
  history.replaceState(null, "", url.pathname + url.search + url.hash);
})();

// --- Reiniciar Hangar tras una actualización -----------------------------------
// El servidor se reinicia (mismo proceso, misma ventana) y la página espera a que
// vuelva con la versión nueva antes de recargarse.
async function restartHangar(target) {
  let response;
  try {
    response = await fetch("/restart", { method: "POST", headers: { Accept: "application/json" } });
  } catch (error) {
    toast("No se pudo reiniciar Hangar.", true);
    return;
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    toast(data.detail || "No se pudo reiniciar Hangar.", true);
    return;
  }
  const overlay = document.createElement("div");
  overlay.className = "restart-overlay";
  overlay.innerHTML = '<div><span class="spinner"></span><strong>Reiniciando Hangar…</strong>'
    + '<span>Vuelve en unos segundos con la versión nueva.</span></div>';
  document.body.appendChild(overlay);
  const started = Date.now();
  await new Promise((resolve) => setTimeout(resolve, 1200));
  while (Date.now() - started < 45000) {
    try {
      const check = await fetch("/api/version-state", { cache: "no-store" });
      if (check.ok && !(await check.json()).stale) {
        if (target) location.href = target; else location.reload();
        return;
      }
    } catch (error) {
      // todavía arrancando
    }
    await new Promise((resolve) => setTimeout(resolve, 600));
  }
  overlay.remove();
  toast("Hangar tarda en volver. Si no responde, ciérralo y vuelve a abrirlo.", true);
}

document.addEventListener("click", (event) => {
  if (event.target.closest(".js-restart")) restartHangar();
});

function showUpdateBanner(state) {
  const banner = document.getElementById("update-banner");
  if (!banner || !state) return;
  banner.hidden = !state.stale;
  if (state.full) {
    banner.querySelector(".js-update-text").innerHTML = "Hangar se ha actualizado y esta versión trae "
      + "librerías nuevas: <strong>ciérralo y vuelve a abrirlo</strong>.";
  }
  banner.querySelector(".js-restart").hidden = state.full || !state.can_restart;
}

// Al abrir Hangar, una vez por sesión: si en GitHub hay una versión más nueva,
// sale una ventana con lo que trae y el botón de actualizar. «Ahora no» la
// deja tranquila hasta la próxima vez que abras Hangar.
(() => {
  const dialog = document.getElementById("update-dialog");
  if (!dialog || typeof dialog.showModal !== "function") return;
  if (sessionStorage.getItem("hangar-update-asked") || location.pathname.startsWith("/jobs/")) return;
  setTimeout(async () => {
    let data;
    try {
      const response = await fetch("/api/version/news", { cache: "no-store" });
      if (!response.ok) return;
      data = await response.json();
    } catch (error) {
      return;                                 // sin Internet: ya preguntará otra vez
    }
    if (data.state === "unknown") return;     // GitHub no contestó: se reintenta en la próxima página
    sessionStorage.setItem("hangar-update-asked", "1");
    if (data.state !== "behind" || document.querySelector("dialog[open]")) return;
    const list = dialog.querySelector(".js-news");
    (data.changes || []).forEach((text) => {
      const item = document.createElement("li");
      item.textContent = text;
      list.appendChild(item);
    });
    list.hidden = !(data.changes || []).length;
    if (data.can_update === false) {
      dialog.querySelector(".js-news-branch").hidden = false;
      document.getElementById("update-now").hidden = true;
    }
    document.getElementById("update-later").addEventListener("click", () => dialog.close());
    dialog.showModal();
  }, 800);
})();

// --- Buscador global (Ctrl+K) ------------------------------------------------
// Pide el índice al abrirse (lo de OpenStack llega aparte, cuando conteste la
// nube) y filtra aquí mientras escribes: sin tildes ni mayúsculas, y primero lo
// que empieza por lo escrito.
(() => {
  const dialog = document.getElementById("search-dialog");
  const input = document.getElementById("search-input");
  const list = document.getElementById("search-results");
  if (!dialog || !input || !list || typeof dialog.showModal !== "function") return;
  const status = dialog.querySelector(".js-search-status");
  const sprite = dialog.dataset.icons;
  const plain = (text) => (text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  let items = [], loadedAt = 0, shown = [], active = 0;

  const load = async () => {
    if (Date.now() - loadedAt < 30000) return;
    loadedAt = Date.now();
    status.textContent = "· cargando…";
    try {
      const data = await (await fetch("/api/search-index", { cache: "no-store" })).json();
      items = data.items.map((item) => ({ ...item, key: plain(`${item.t} ${item.s} ${item.g}`), name: plain(item.t) }));
      render();
      status.textContent = data.openstack ? "· buscando también en OpenStack…" : "";
      if (data.openstack) {
        const cloud = await (await fetch("/api/search-index?part=openstack", { cache: "no-store" })).json();
        items = items.concat(cloud.items.map((item) => ({ ...item, key: plain(`${item.t} ${item.s} ${item.g}`), name: plain(item.t) })));
        status.textContent = cloud.items.length ? "" : "· OpenStack no ha contestado";
        render();
      }
    } catch (error) {
      loadedAt = 0;
      status.textContent = "· no se pudo cargar";
    }
  };

  const score = (item, words) => {
    let total = 0;
    for (const word of words) {
      if (item.name === word) total += 100;
      else if (item.name.startsWith(word)) total += 60;
      else if (item.name.includes(word)) total += 30;
      else if (` ${item.key}`.includes(` ${word}`)) total += 10;   // el resto, por principio de palabra
      else return -1;
    }
    return total + (item.g === "Máquina" ? 5 : 0);
  };

  const render = () => {
    const words = plain(input.value).split(/\s+/).filter(Boolean);
    shown = words.length
      ? items.map((item) => [score(item, words), item]).filter(([s]) => s >= 0)
          .sort((a, b) => b[0] - a[0] || a[1].t.localeCompare(b[1].t)).slice(0, 40).map(([, item]) => item)
      : items.filter((item) => ["Sección", "OpenStack"].includes(item.g));
    active = Math.min(active, Math.max(shown.length - 1, 0));
    list.innerHTML = "";
    shown.forEach((item, index) => {
      const li = document.createElement("li");
      li.id = `search-${index}`;
      li.setAttribute("role", "option");
      li.className = index === active ? "active" : "";
      li.innerHTML = `<svg class="icon" aria-hidden="true"><use href="${sprite}#${item.i || "list"}"/></svg>`
        + '<span class="palette-text"><strong></strong><small class="muted"></small></span><span class="tag"></span>';
      li.querySelector("strong").textContent = item.t;
      li.querySelector("small").textContent = item.s;
      li.querySelector(".tag").textContent = item.g;
      li.addEventListener("mousemove", () => { if (active !== index) { active = index; mark(); } });
      li.addEventListener("click", () => go(item));
      list.appendChild(li);
    });
    if (!shown.length) {
      list.innerHTML = `<li class="palette-empty muted">${items.length ? "Nada con ese nombre" : "Cargando…"}</li>`;
    }
    mark();
  };

  const mark = () => {
    [...list.children].forEach((li, index) => li.classList.toggle("active", index === active));
    const current = list.children[active];
    if (current && shown.length) {
      input.setAttribute("aria-activedescendant", current.id);
      current.scrollIntoView({ block: "nearest" });
    }
  };

  const go = (item) => {
    dialog.close();
    const url = new URL(item.u, location.href);
    if (url.pathname === location.pathname && url.search === location.search && url.hash) {
      location.hash = url.hash;               // misma página: solo saltar al elemento
    } else {
      location.href = item.u;
    }
  };

  const open = () => {
    if (dialog.open) return;
    if (document.querySelector("dialog[open]")) return;   // otra ventana abierta
    input.value = "";
    active = 0;
    render();
    dialog.showModal();
    input.focus();
    load();
  };

  input.addEventListener("input", () => { active = 0; render(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!shown.length) return;
      active = (active + (event.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length;
      mark();
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (shown[active]) go(shown[active]);
    }
  });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  document.addEventListener("click", (event) => {
    if (event.target.closest(".js-open-search")) open();
  });
  document.addEventListener("keydown", (event) => {
    if (event.target.closest?.(".xterm")) return;   // en la terminal, Ctrl+K es de bash
    const typing = event.target.closest?.("input, textarea, select, [contenteditable]");
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      open();
    } else if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      open();
    }
  });
})();

// Páginas de OpenStack con algo en marcha: se recargan solas hasta que termina,
// salvo que estés escribiendo en algún formulario
(() => {
  const flag = document.querySelector("[data-autorefresh]");
  if (!flag) return;
  let typing = false;
  document.addEventListener("input", () => { typing = true; });
  setTimeout(() => {
    if (!typing && !document.querySelector("dialog[open]")) location.reload();
  }, Number(flag.dataset.autorefresh || 5) * 1000);
})();

// Grupos de seguridad: los campos de protocolo y puertos solo en «Personalizada»
document.querySelectorAll("[data-rule-form]").forEach((form) => {
  const preset = form.querySelector("[data-rule-preset]");
  const sync = () => form.querySelectorAll("[data-custom]").forEach((el) => {
    el.hidden = preset.value !== "custom";
  });
  preset.addEventListener("change", sync);
  sync();
});

// Pares de claves: si eliges una clave de ~/.ssh, no hace falta pegarla
(() => {
  const local = document.getElementById("k-local");
  const paste = document.querySelector("[data-paste]");
  if (!local || !paste) return;
  const sync = () => { paste.hidden = local.value !== ""; };
  local.addEventListener("change", sync);
  sync();
})();

// --- Tema claro / oscuro --------------------------------------------------

document.getElementById("theme-toggle")?.addEventListener("click", () => {
  const root = document.documentElement;
  const current = root.dataset.theme
    || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = current === "dark" ? "light" : "dark";
  root.dataset.theme = next;
  try {
    localStorage.setItem("hangar.theme", next);
  } catch (error) {
    // sin almacenamiento local: el tema dura hasta recargar
  }
  window.dispatchEvent(new Event("resize"));   // las gráficas se repintan con los colores nuevos
});

// --- Confirmaciones -------------------------------------------------------
// Diálogo propio en vez de window.confirm(), que algunos navegadores
// integrados bloquean y devuelven "cancelar" sin mostrar nada.

function askConfirm({ title, text, label, danger }) {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog || typeof dialog.showModal !== "function") {
    return Promise.resolve(window.confirm(`${title}\n\n${text || ""}`));
  }
  if (dialog.open) return Promise.resolve(false);
  const ok = document.getElementById("confirm-ok");
  document.getElementById("confirm-title").textContent = title || "¿Seguro?";
  const body = document.getElementById("confirm-text");
  body.textContent = text || "";
  body.hidden = !text;
  ok.textContent = label || "Confirmar";
  ok.className = `btn ${danger ? "danger-solid" : "primary"}`;
  return new Promise((resolve) => {
    dialog.returnValue = "";
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
    dialog.showModal();
    // En lo peligroso el foco empieza en «Cancelar»: un Enter de más no rompe nada
    (danger ? document.getElementById("confirm-cancel") : ok).focus();
  });
}

document.getElementById("confirm-dialog")?.addEventListener("click", (event) => {
  if (event.target === event.currentTarget) event.currentTarget.close("cancel");   // clic fuera
});

// Evita enviar dos veces el mismo formulario (doble clic en «Crear snapshot»…)
function markSent(form) {
  form.dataset.sent = "1";
  form.querySelectorAll("button").forEach((button) => {
    if (button.disabled) return;
    button.setAttribute("aria-busy", "true");
    setTimeout(() => { button.disabled = true; }, 0);
  });
}

document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || form.method === "dialog") return;
  if (form.dataset.sent === "1") {
    event.preventDefault();
    return;
  }
  if (form.dataset.confirm === undefined) {
    if (form.method === "post") markSent(form);
    return;
  }
  event.preventDefault();
  const button = event.submitter || form.querySelector("button");
  const confirmed = await askConfirm({
    title: form.dataset.confirmTitle,
    text: form.dataset.confirm,
    label: form.dataset.confirmLabel || button?.textContent.trim(),
    danger: form.dataset.confirmDanger !== undefined,
  });
  if (!confirmed) return;
  markSent(form);
  form.submit();
});

// Al volver atrás el navegador restaura la página tal cual: se reactivan los botones
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-sent]").forEach((form) => {
    delete form.dataset.sent;
    form.querySelectorAll("button[aria-busy]").forEach((button) => {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    });
  });
});

// --- Pequeñas ayudas ------------------------------------------------------

// El mensaje de la última acción viaja en la URL (?msg=…). Una vez pintado se
// quita, para que al recargar o volver atrás no reaparezca un «Apagando…» viejo.
(() => {
  const url = new URL(location.href);
  if (!url.searchParams.has("msg") && !url.searchParams.has("error")) return;
  url.searchParams.delete("msg");
  url.searchParams.delete("error");
  history.replaceState(null, "", url.pathname + url.search + url.hash);
})();

// Los enlaces de navegación responden al pulsar el botón del ratón, sin esperar
// a soltarlo: son unos 100 ms menos en cada cambio de página.
document.addEventListener("mousedown", (event) => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest("a[href]");
  if (!link || link.target || link.hasAttribute("download") || link.origin !== location.origin) return;
  if (!link.closest(".sidebar, .tabs, .seg, .crumbs, .m-name, .members, .kind-tabs")) return;
  if (link.pathname === location.pathname && link.search === location.search) return;
  event.preventDefault();
  location.href = link.href;
});

function showNotices(notices) {
  (notices || []).forEach((text) => toast(text, true));
}

// Selects que guardan al cambiar (p. ej. el módulo)
document.querySelectorAll("select[data-autosubmit]").forEach((select) => {
  select.addEventListener("change", () => select.form.submit());
});

// Elegir un fichero lo envía, pasando por el diálogo de confirmación del formulario
document.querySelectorAll("input[type=file][data-autosubmit]").forEach((input) => {
  input.addEventListener("change", () => {
    if (input.files.length) input.form.requestSubmit();
  });
});

// Página de estado: ¿hay una versión nueva en GitHub? (se pregunta aparte: tarda)
(async () => {
  const row = document.getElementById("version-remote");
  if (!row) return;
  const text = row.querySelector(".js-version-text");
  const mark = row.querySelector(".status-mark");
  const fix = row.querySelector(".js-version-fix");
  const show = (state, message) => {
    mark.className = `status-mark ${state}`;
    text.textContent = message;
    text.classList.toggle("muted", state === "off");
  };
  try {
    const response = await fetch(row.dataset.url, { headers: { Accept: "application/json" } });
    const data = await response.json();
    if (data.state === "current") show("ok", `Estás en la última versión (comprobado a las ${data.checked}).`);
    else if (data.state === "behind") {
      show("warn", "Hay una versión nueva en GitHub.");
      fix.hidden = false;
    } else if (data.state === "ahead") show("ok", "Tienes cambios tuyos encima de la última versión.");
    else if (data.state === "norepo") show("off", "No se puede comprobar: no es un repositorio git.");
    else show("off", "No se ha podido preguntar a GitHub (¿sin conexión?).");
  } catch (error) {
    show("off", "No se ha podido preguntar a GitHub (¿sin conexión?).");
  }
})();

// Filas de tabla clicables, salvo cuando se pulsa un enlace, botón o select
document.querySelectorAll("tr[data-href]").forEach((row) => {
  row.addEventListener("click", (event) => {
    if (event.target.closest("a, button, select, input, form")) return;
    if (window.getSelection()?.toString()) return;   // está seleccionando texto (una IP)
    location.href = row.dataset.href;
  });
});

// Formulario de cambiar IP: en modo DHCP no hacen falta IP, gateway ni DNS
document.querySelectorAll("select[data-ip-mode]").forEach((select) => {
  const update = () => select.form.querySelectorAll("[data-static]")
    .forEach((el) => { el.hidden = select.value === "dhcp"; });
  select.addEventListener("change", update);
  update();
});

// Botones que copian un texto (las IPs)
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  event.preventDefault();
  const text = button.dataset.copy;
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } catch (e) { /* sin permiso */ }
    area.remove();
    if (!copied) {
      toast("No se pudo copiar al portapapeles.", true);
      return;
    }
  }
  toast(`Copiado: ${text}`);
});

// Alta de OpenStack: el tamaño del volumen solo tiene sentido con flavors sin disco (vol.*)
(() => {
  const form = document.getElementById("new-machine-form");
  const flavor = form?.querySelector("#f-flavor");
  const volume = form?.querySelector('[data-field="volume_size"]');
  if (!form || form.dataset.kind !== "openstack" || !flavor || !volume) return;
  const sync = () => {
    const option = flavor.options[flavor.selectedIndex];
    volume.hidden = !(option && option.text.includes("disco en volumen"));
  };
  flavor.addEventListener("change", sync);
  sync();
})();

// Alta de KVM: solo se enseñan los campos que aplican al origen elegido
(() => {
  const form = document.getElementById("new-machine-form");
  const origin = form?.querySelector("#f-origin");
  if (!form || form.dataset.kind !== "kvm" || !origin) return;
  const show = (key, visible) => {
    const field = form.querySelector(`[data-field="${key}"]`);
    if (field) field.hidden = !visible;
  };
  const update = () => {
    const kind = origin.value.split(":")[0];
    ["cloud_init", "cloud_init_recipes", "cloud_init_user"].forEach((key) => show(key, kind === "image"));
    ["osinfo", "disks", "networks"].forEach((key) => show(key, kind !== "clone"));
    // Un bloque sin ningún campo a la vista (Cloud-init con una ISO) no se enseña vacío
    form.querySelectorAll("fieldset.form-block").forEach((block) => {
      block.hidden = [...block.querySelectorAll(".field")].every((f) => f.hidden);
    });
  };
  origin.addEventListener("change", update);
  update();
})();

// Recetas de cloud-init: al marcarlas, Hangar escribe el YAML en el cuadro (se
// puede retocar). Si ya has escrito algo a mano, no se pisa.
(() => {
  const form = document.getElementById("new-machine-form");
  const box = form?.querySelector("#f-cloud_init");
  const recipes = form ? [...form.querySelectorAll('input[name="cloud_init_recipes"]')] : [];
  if (!box || !recipes.length) return;
  const user = form.querySelector("#f-cloud_init_user");
  const userField = form.querySelector('[data-field="cloud_init_user"]');
  const image = form.querySelector("#f-image") || form.querySelector("#f-origin");
  const name = form.querySelector("#f-name");
  let written = box.value;                    // lo último que puso Hangar
  let timer = 0, asked = 0;
  const refresh = async () => {
    const mine = ++asked;                     // si se marcan dos seguidas, vale la última
    const marked = recipes.filter((r) => r.checked).map((r) => r.value);
    if (userField) userField.hidden = !marked.includes("user");
    if (box.value.trim() && box.value !== written) return;   // editado a mano
    const query = new URLSearchParams({ image: image?.value || "", user: user?.value || "",
                                        name: name?.value || "" });
    marked.forEach((r) => query.append("recipe", r));
    try {
      const response = await fetch(`/api/cloud-init?${query}`);
      const data = await response.json();
      if (!response.ok) return toast(data.error || "No se pudo escribir el cloud-init", true);
      if (mine !== asked || (box.value.trim() && box.value !== written)) return;
      box.value = written = data.text;
    } catch { /* sin conexión con Hangar: se generará al crear */ }
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(refresh, 300); };
  recipes.forEach((r) => r.addEventListener("change", refresh));
  [user, name].forEach((input) => input?.addEventListener("input", later));
  image?.addEventListener("change", refresh);
  if (userField) userField.hidden = !recipes.some((r) => r.checked && r.value === "user");
})();

// --- Estado del host (barra lateral) y portada en vivo -------------------

function setBar(id, pct) {
  const bar = document.getElementById(id);
  if (!bar) return;
  bar.style.width = `${Math.min(Math.max(pct, 0), 100)}%`;
  bar.classList.toggle("hot", pct >= 90);
}

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

function updateHost(host) {
  if (!host || !host.mem_total) return;
  setText("host-ram-text", `${fmtBytes(host.mem_used)} / ${fmtBytes(host.mem_total)}`);
  setBar("host-ram-bar", host.mem_pct);
  setText("host-load-text", `${host.load.toFixed(1)} / ${host.cpus} núcleos`);
  setBar("host-load-bar", host.load_pct);
  setText("host-disk-text", `${fmtBytes(host.disk_used)} / ${fmtBytes(host.disk_total)}`);
  setBar("host-disk-bar", host.disk_pct);
}

const STATE_ES = { running: "Encendida", stopped: "Apagada", paused: "Pausada" };

// Mismo marcado que la macro power_buttons de index.html
function powerButtons(m) {
  const running = m.state === "running";
  const label = running ? "Apagar" : (m.state === "paused" ? "Reanudar" : "Arrancar");
  const name = escapeHtml(m.name);
  const base = `/m/${encodeURIComponent(m.kind)}/${encodeURIComponent(m.id)}`;
  const consoleLink = running
    ? `<a class="btn small icon-only ghost" href="${base}?console=1" title="Abrir consola"
         aria-label="Consola de ${name}">${icon("terminal")}</a>`
    : "";
  return `${consoleLink}<button class="btn small icon-only power" type="button"
    data-power="${running ? "stop" : "start"}" data-kind="${escapeHtml(m.kind)}"
    data-id="${escapeHtml(m.id)}" data-name="${name}" title="${label}"
    aria-label="${label} ${name}">${icon(running ? "stop" : "play")}</button><button
    class="btn small icon-only delete-row" type="button"
    data-delete="/api/delete-plan/${encodeURIComponent(m.kind)}/${encodeURIComponent(m.id)}"
    title="Borrar" aria-label="Borrar ${name}">${icon("trash")}</button>`;
}

let statusBusy = false;

// Barritas de consumo de una fila de la portada
const USE_ROW = (label) => `<div class="use"><span class="use-l">${label}</span>`
  + `<div class="meter"><span style="width: 0"></span></div><span class="use-v">…</span></div>`;

function updateUsage(cell, machine, usage, host) {
  if (!cell) return;
  const on = machine.state === "running";
  if (!on) {
    if (cell.dataset.on !== "") {
      cell.dataset.on = "";
      cell.innerHTML = '<span class="use-off">—</span>';
    }
    return;
  }
  if (cell.dataset.on !== "1") {
    cell.dataset.on = "1";
    cell.innerHTML = USE_ROW("CPU") + USE_ROW("RAM");
  }
  if (!usage) return;                       // recién arrancada: aún no hay lectura
  const [cpu, ram] = cell.querySelectorAll(".use");
  const paint = (rowEl, pct, text, title) => {
    const bar = rowEl.querySelector(".meter > span");
    const shown = pct == null ? 0 : Math.max(0, Math.min(pct, 100));
    bar.style.width = `${pct != null && shown > 0 && shown < 3 ? 3 : shown}%`;
    bar.className = shown >= 90 ? "over" : (shown >= 70 ? "hot" : "");
    rowEl.querySelector(".use-v").textContent = text;
    rowEl.title = title;
  };
  // La primera lectura no tiene con qué comparar: la CPU llega en la siguiente
  paint(cpu, usage.cpu, usage.cpu == null ? "…" : `${usage.cpu < 10 ? usage.cpu.toFixed(1) : Math.round(usage.cpu)} %`,
    "CPU que usa, sobre el total del equipo");
  const total = usage.limit || (host && host.mem_total) || 0;
  const pct = total ? (usage.mem / total) * 100 : null;
  paint(ram, pct, fmtBytes(usage.mem), usage.limit
    ? `${fmtBytes(usage.mem)} de ${fmtBytes(usage.limit)} (${Math.round(pct)} %)`
    : `${fmtBytes(usage.mem)}, sin límite: la barra es sobre la RAM del equipo`);
}

async function refreshStatus() {
  if (document.hidden || statusBusy) return;
  statusBusy = true;
  try {
    const response = await fetch("/api/status", {
      headers: { Accept: "application/json" }, cache: "no-store",
    });
    if (!response.ok) return;
    const data = await response.json();
    const machines = new Map(data.machines.map((m) => [`${m.kind}/${m.id}`, m]));

    document.querySelectorAll("tr[data-key]").forEach((row) => {
      const m = machines.get(row.dataset.key);
      if (!m) return;
      const dot = row.querySelector(".js-dot");
      if (dot) {
        dot.className = `dot ${m.state} js-dot`;
        dot.title = STATE_ES[m.state] || "Estado desconocido";
      }
      const ips = row.querySelector(".js-ips");
      if (ips) {
        ips.textContent = m.ips.length ? m.ips.join(", ") : "—";
        // Apagada: la IP es la última que se le vio, no una que responda ahora
        const stale = m.ips.length > 0 && m.state !== "running";
        ips.classList.toggle("stale", stale);
        ips.title = stale ? "Última IP conocida: ahora no está encendida" : "";
      }
      updateUsage(row.querySelector(".js-usage"), m, (data.usage || {})[row.dataset.key], data.host);
      const cell = row.querySelector(".js-power");
      if (cell && row.dataset.busy !== "1" && cell.dataset.state !== m.state) {
        cell.dataset.state = m.state;
        cell.innerHTML = powerButtons(m);
      }
    });

    document.querySelectorAll("[data-stat]").forEach((el) => {
      const key = el.dataset.stat;
      if (key === "total") el.textContent = data.total;
      else if (key === "running") el.textContent = data.running;
      else if (key.startsWith("kind-")) el.textContent = data.counts[key.slice(5)] ?? 0;
    });
    updateHost(data.host);
    showNotices(data.notices);
    showUpdateBanner(data.version);
  } catch (error) {
    // Un fallo puntual no molesta: el siguiente intento lo corrige.
  } finally {
    statusBusy = false;
  }
}

async function refreshHost() {
  if (document.hidden) return;
  try {
    const response = await fetch("/api/host", {
      headers: { Accept: "application/json" }, cache: "no-store",
    });
    if (response.ok) updateHost(await response.json());
  } catch (error) {
    // se reintenta en la siguiente vuelta
  }
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-power]");
  if (!button) return;
  event.preventDefault();
  const row = button.closest("tr");
  if (row && row.dataset.busy === "1") return;

  const name = button.dataset.name || "";
  const action = button.dataset.power;
  // Apagar pide confirmación, como en la ficha; arrancar es inmediato.
  if (action === "stop") {
    const confirmed = await askConfirm({
      title: `Apagar ${name}`,
      text: "Se le pide al sistema que se apague de forma ordenada.",
      label: "Apagar", danger: true,
    });
    if (!confirmed) return;
  }

  const url = `/m/${encodeURIComponent(button.dataset.kind)}`
    + `/${encodeURIComponent(button.dataset.id)}/${action}`;
  button.disabled = true;
  if (row) { row.dataset.busy = "1"; row.classList.add("busy"); }
  try {
    const response = await fetch(url, {
      method: "POST", headers: { Accept: "application/json" },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "No se pudo completar la acción.");
    toast(`${data.msg || "Hecho"}${name ? ` · ${name}` : ""}`);
    // Arrancar o apagar tarda unos segundos: se mira más a menudo un rato
    [700, 2000, 4000, 8000, 12000, 20000, 30000].forEach((ms) => setTimeout(refreshStatus, ms));
  } catch (error) {
    toast(error.message || "No se pudo completar la acción.", true);
  } finally {
    if (row) { row.dataset.busy = ""; row.classList.remove("busy"); }
    if (button.isConnected) button.disabled = false;
  }
});

if (document.querySelector("tr[data-key]")) {
  setTimeout(refreshStatus, 1200);           // la página puede salir de una lista de hace segundos
  setInterval(refreshStatus, 6000);          // la portada: máquinas y host
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshStatus();
  });
} else if (document.getElementById("host-ram-bar")) {
  setInterval(refreshHost, 10000);           // el resto de páginas: solo el host
}

// Ficha de una máquina: si su estado cambia (termina de apagarse, la arrancan
// desde otro sitio…) la página se recarga sola para enseñar los botones buenos.
(() => {
  const head = document.getElementById("machine-head");
  if (!head) return;
  let dirty = false;            // el usuario está escribiendo en algún formulario
  document.addEventListener("input", (event) => {
    if (!event.target.closest("[data-autosubmit]")) dirty = true;
  });
  let stopped = false;
  let changes = 0;

  const check = async () => {
    if (document.hidden || stopped) return;
    let data;
    try {
      const response = await fetch(head.dataset.stateUrl, {
        headers: { Accept: "application/json" }, cache: "no-store",
      });
      if (!response.ok) return;
      data = await response.json();
    } catch (error) {
      return;                   // Hangar no contesta: se reintenta en la siguiente vuelta
    }
    showNotices(data.notices);
    if (data.state === head.dataset.state) {
      changes = 0;
      return;
    }
    // Dos lecturas seguidas distintas: una sola podría venir de una lista de hace segundos
    changes += 1;
    if (changes < 2) return;
    stopped = true;
    if (data.state === "gone") {
      location.href = "/";      // la han borrado
      return;
    }
    const dialogOpen = document.getElementById("confirm-dialog")?.open;
    if (dirty || dialogOpen) {
      const notice = document.getElementById("state-changed");
      if (notice) notice.hidden = false;
      return;
    }
    // Si la consola estaba abierta y la máquina sigue encendida, se reabre
    const url = new URL(location.href);
    const drawerOpen = document.body.classList.contains("console-open");
    if (drawerOpen && data.state === "running") url.searchParams.set("console", "1");
    else url.searchParams.delete("console");
    location.replace(url.pathname + url.search);
  };
  setInterval(check, 3000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
})();

// Portada: marcar varias máquinas y arrancarlas, apagarlas o moverlas de módulo de golpe
(() => {
  const bar = document.getElementById("bulk-bar");
  if (!bar) return;
  const count = document.getElementById("bulk-count");
  const moduleSelect = document.getElementById("bulk-module");
  const boxes = () => [...document.querySelectorAll(".js-select")];
  const chosen = () => boxes().filter((box) => box.checked);

  const sync = () => {
    const picked = chosen();
    boxes().forEach((box) => box.closest("tr").classList.toggle("selected", box.checked));
    document.querySelectorAll(".js-select-all").forEach((all) => {
      const own = [...all.closest("table").querySelectorAll(".js-select")];
      const on = own.filter((box) => box.checked).length;
      all.checked = on > 0 && on === own.length;
      all.indeterminate = on > 0 && on < own.length;
    });
    count.textContent = `${picked.length} ${picked.length === 1 ? "seleccionada" : "seleccionadas"}`;
    bar.hidden = picked.length === 0;
    document.body.classList.toggle("selecting", picked.length > 0);
  };

  let last = null;                // con Mayús se marca el tramo entre dos casillas
  document.addEventListener("click", (event) => {
    const box = event.target.closest(".js-select");
    if (!box) return;
    if (event.shiftKey && last && last !== box) {
      const all = boxes();
      const [from, to] = [all.indexOf(last), all.indexOf(box)].sort((a, b) => a - b);
      all.slice(from, to + 1).forEach((item) => { item.checked = box.checked; });
    }
    last = box;
    sync();
  });
  document.addEventListener("change", (event) => {
    const all = event.target.closest(".js-select-all");
    if (!all) return;
    all.closest("table").querySelectorAll(".js-select").forEach((box) => { box.checked = all.checked; });
    sync();
  });
  const clear = () => { boxes().forEach((box) => { box.checked = false; }); sync(); };
  document.getElementById("bulk-clear").addEventListener("click", clear);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !bar.hidden && !document.getElementById("confirm-dialog")?.open) clear();
  });

  const send = async (action, module = "") => {
    const keys = chosen().map((box) => box.value);
    if (!keys.length) return;
    bar.classList.add("busy");
    try {
      const response = await fetch("/bulk", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ action, keys, module }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "No se pudo completar la acción.");
      if (action === "module") {
        location.reload();          // las máquinas cambian de grupo
        return;
      }
      const verb = action === "start" ? "Arrancando" : "Apagando";
      (data.errors || []).forEach((text) => toast(text, true));
      const ok = data.done - (data.errors || []).length;
      if (ok > 0) toast(`${verb} ${ok} ${ok === 1 ? "máquina" : "máquinas"}…`);
      else if (!data.errors?.length) {
        toast(action === "start" ? "Ya estaban todas encendidas." : "Ya estaban todas apagadas.");
      }
      clear();
      [700, 2000, 4000, 8000, 12000, 20000, 30000].forEach((ms) => setTimeout(refreshStatus, ms));
    } catch (error) {
      toast(error.message || "No se pudo completar la acción.", true);
    } finally {
      bar.classList.remove("busy");
    }
  };

  bar.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-bulk]");
    if (!button) return;
    const action = button.dataset.bulk;
    const n = chosen().length;
    if (action === "stop") {
      const confirmed = await askConfirm({
        title: `Apagar ${n} ${n === 1 ? "máquina" : "máquinas"}`,
        text: "Se les pide que se apaguen de forma ordenada. Las que ya estén apagadas no se tocan.",
        label: "Apagar", danger: true,
      });
      if (!confirmed) return;
    }
    send(action);
  });
  moduleSelect.addEventListener("change", () => {
    const value = moduleSelect.value;
    moduleSelect.selectedIndex = 0;
    send("module", value === "-" ? "" : value);
  });
  sync();                          // el navegador puede recordar casillas al volver atrás
})();

// Portada: borrar una máquina sin entrar en su ficha. Enseña el mismo plan
// (qué se borra, qué se conserva, opciones) y pide escribir el nombre.
(() => {
  const dialog = document.getElementById("delete-dialog");
  if (!dialog || typeof dialog.showModal !== "function") return;
  const form = document.getElementById("delete-form");
  const submit = document.getElementById("delete-submit");
  const confirmInput = document.getElementById("delete-confirm");
  const q = (selector) => dialog.querySelector(selector);
  let expected = null;
  let blocked = false;

  const sync = () => {
    submit.disabled = blocked || expected === null || confirmInput.value.trim() !== expected;
  };
  const list = (ul, items) => {
    ul.replaceChildren(...items.map((text) => {
      const li = document.createElement("li");
      li.textContent = text;
      return li;
    }));
  };

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-delete]");
    if (!button) return;
    event.preventDefault();
    const name = button.closest("tr")?.querySelector(".m-name a")?.textContent || "";
    expected = null;
    blocked = false;
    form.reset();
    form.removeAttribute("data-sent");
    dialog.querySelectorAll(".js-name").forEach((el) => { el.textContent = name; });
    q(".js-loading").hidden = false;
    q(".js-plan").hidden = true;
    q(".js-error").hidden = true;
    sync();
    dialog.showModal();
    document.getElementById("delete-cancel").focus();
    try {
      const response = await fetch(button.dataset.delete, { headers: { Accept: "application/json" } });
      const data = await response.json().catch(() => ({}));
      if (response.status === 404 && data.detail === "Not Found") {
        throw new Error("Hangar se ha actualizado pero sigue con la versión anterior: "
          + "pulsa «Reiniciar Hangar» arriba (o ciérralo y vuelve a abrirlo) y prueba otra vez.");
      }
      if (!response.ok) throw new Error(data.detail || "No se pudo leer la máquina.");
      expected = data.name;
      blocked = data.needs_stop;
      form.action = data.action;
      dialog.querySelectorAll(".js-name").forEach((el) => { el.textContent = data.name; });
      list(q(".js-delete"), data.delete);
      list(q(".js-keep"), data.keep);
      q(".js-keep-box").hidden = !data.keep.length;
      q(".js-needs-stop").hidden = !data.needs_stop;
      q(".js-options").replaceChildren(...data.options.map((option) => {
        const label = document.createElement("label");
        label.className = "checkbox";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.name = option.key;
        input.value = "1";
        input.checked = option.checked;
        label.append(input, ` ${option.label}`);
        return label;
      }));
      q(".js-loading").hidden = true;
      q(".js-plan").hidden = false;
      confirmInput.disabled = blocked;
      if (!blocked) confirmInput.focus();
    } catch (error) {
      q(".js-loading").hidden = true;
      const box = q(".js-error");
      box.querySelector("span").textContent = error.message || "No se pudo leer la máquina.";
      box.hidden = false;
    }
    sync();
  });

  confirmInput.addEventListener("input", sync);
  document.getElementById("delete-cancel").addEventListener("click", () => dialog.close("cancel"));
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close("cancel");          // clic fuera
  });
  form.addEventListener("submit", (event) => {
    if (submit.disabled) event.preventDefault();
  });
})();

// Grupos de la portada plegables; se recuerda cuáles están cerrados
(() => {
  const groups = document.querySelectorAll(".group[data-group]");
  if (!groups.length) return;
  const KEY = "hangar.groups.collapsed";
  let collapsed = [];
  try {
    collapsed = JSON.parse(localStorage.getItem(KEY) || "[]");
    if (!Array.isArray(collapsed)) collapsed = [];
  } catch (error) {
    collapsed = [];
  }
  // Con un módulo filtrado no tiene sentido enseñarlo plegado
  const filtered = new URLSearchParams(location.search).has("module");
  const apply = (group, closed) => {
    group.classList.toggle("collapsed", closed);
    group.querySelector(".group-toggle")?.setAttribute("aria-expanded", String(!closed));
  };
  groups.forEach((group) => {
    const key = group.dataset.group;
    if (!filtered && collapsed.includes(key)) apply(group, true);
    group.querySelector(".group-toggle")?.addEventListener("click", () => {
      const closed = !group.classList.contains("collapsed");
      apply(group, closed);
      collapsed = collapsed.filter((item) => item !== key);
      if (closed) collapsed.push(key);
      try {
        localStorage.setItem(KEY, JSON.stringify(collapsed));
      } catch (error) {
        // sin almacenamiento local: no se recuerda
      }
    });
  });
})();

// --- Página de una tarea: registro en vivo -------------------------------

(() => {
  const box = document.getElementById("job");
  const log = document.getElementById("log");
  if (!box || !log) return;
  log.scrollTop = log.scrollHeight;
  if (box.dataset.status !== "running") return;

  let failures = 0;
  const finish = (data) => {
    document.getElementById("job-running").hidden = true;
    if (data.status === "done") {
      if (data.url) document.getElementById("job-link").href = data.url;
      document.getElementById("job-done").hidden = false;
      if (data.after === "restart") restartHangar(data.url);
    } else {
      document.getElementById("job-error-text").textContent = data.error || "La tarea falló.";
      document.getElementById("job-error").hidden = false;
    }
  };

  const tick = async () => {
    let data;
    try {
      const response = await fetch(box.dataset.jobUrl, {
        headers: { Accept: "application/json" }, cache: "no-store",
      });
      if (response.status === 404) {
        finish({ status: "error", error: "Hangar se reinició y ya no recuerda esta tarea. "
          + "Lo que estuviera creando puede haberse quedado a medias." });
        return;
      }
      if (!response.ok) throw new Error("respuesta no válida");
      data = await response.json();
      failures = 0;
    } catch (error) {
      failures += 1;
      if (failures >= 5) {
        finish({ status: "error", error: "Se perdió la conexión con Hangar." });
        return;
      }
      setTimeout(tick, 2000);
      return;
    }
    const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 24;
    const text = data.lines.join("\n") || "…";
    if (log.textContent !== text) log.textContent = text;
    if (atBottom) log.scrollTop = log.scrollHeight;
    if (data.status === "running") setTimeout(tick, 1000);
    else finish(data);
  };
  setTimeout(tick, 700);
})();

// --- Pestaña Rendimiento --------------------------------------------------

function cssVar(name, fallback) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function drawSpark(canvas, values, maxValue, color) {
  if (!canvas) return;
  const width = Math.max(canvas.clientWidth, 1);
  const height = Math.max(canvas.clientHeight, 1);
  const dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  ctx.strokeStyle = cssVar("--border", "#e3e6ea");
  ctx.lineWidth = 1;
  for (const fraction of [0.25, 0.5, 0.75]) {
    const y = Math.round(height * fraction) + 0.5;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }
  if (!values.length) return;

  const max = Math.max(maxValue, 0.001);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const yOf = (value) => height - Math.min(Math.max(value / max, 0), 1) * (height - 4) - 2;

  ctx.beginPath();
  values.forEach((value, index) => {
    const x = values.length > 1 ? index * step : 0;
    const y = yOf(value);
    if (index === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.stroke();

  if (values.length < 2) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(1, yOf(values[0]), 2.5, 0, Math.PI * 2);
    ctx.fill();
  }
}

// Resumen de la ficha: CPU y RAM de la máquina, al día cada pocos segundos
(() => {
  const box = document.querySelector("[data-overview-usage]");
  if (!box) return;
  const part = (name) => box.querySelector(`[data-use="${name}"]`);
  const bar = (name, pct) => {
    const el = box.querySelector(`[data-bar="${name}"]`);
    const shown = Math.max(0, Math.min(pct || 0, 100));
    el.style.width = `${shown}%`;
    el.className = shown >= 90 ? "over" : (shown >= 70 ? "hot" : "");
  };
  const tick = async () => {
    if (document.hidden) return;
    try {
      const response = await fetch(box.dataset.overviewUsage, {
        headers: { Accept: "application/json" }, cache: "no-store",
      });
      if (!response.ok) return;
      const data = await response.json();
      if (data.state !== "running") return;       // la ficha se recarga sola al cambiar de estado
      part("cpu").textContent = data.cpu_pct == null ? "Midiendo…" : `${data.cpu_pct.toFixed(1)} %`;
      bar("cpu", data.cpu_pct);
      part("mem").textContent = fmtBytes(data.mem_used);
      bar("mem", data.mem_pct);
      part("mem-note").textContent = data.mem_limit
        ? `de ${fmtBytes(data.mem_limit)}` : "sin límite de memoria";
    } catch (error) {
      // se reintenta en la siguiente vuelta
    }
  };
  setTimeout(tick, 1500);
  setInterval(tick, 4000);
})();

function initMetrics() {
  const card = document.querySelector("[data-metrics-url]");
  if (!card) return;

  const cpuChart = document.getElementById("metric-cpu-chart");
  const memChart = document.getElementById("metric-mem-chart");
  const cpuValue = document.getElementById("metric-cpu");
  const memValue = document.getElementById("metric-mem");
  const memNote = document.getElementById("metric-mem-note");
  const updated = document.getElementById("metrics-updated");
  const cpuValues = [];
  const memValues = [];
  let memPercent = card.dataset.memLimit === "1";
  let stopped = false;
  let timer = null;

  // La primera muestra viene ya renderizada desde el servidor: así la pestaña
  // no aparece vacía mientras llega el primer fetch.
  try {
    const initial = JSON.parse(document.getElementById("metric-history")?.textContent || "[]");
    cpuValues.push(...initial.map((point) => point.cpu).filter((value) => value !== null));
    memValues.push(...initial.map((point) => (
      memPercent ? (point.mem ?? 0) : point.used / 2 ** 30
    )));
  } catch (error) {
    // Si el JSON no está, las gráficas empiezan vacías.
  }

  const draw = () => {
    drawSpark(cpuChart, cpuValues, 100, cssVar("--accent", "#2563eb"));
    const max = memPercent ? 100 : Math.max(1, ...memValues) * 1.2;
    drawSpark(memChart, memValues, max, cssVar("--lxc", "#0891b2"));
  };

  const tick = async () => {
    if (stopped) return;
    try {
      const response = await fetch(card.dataset.metricsUrl, {
        headers: { Accept: "application/json" }, cache: "no-store",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "No se pudo leer el consumo.");

      if (data.state !== "running") {
        stopped = true;
        if (timer) clearInterval(timer);
        cpuValue.textContent = "—";
        memValue.textContent = "—";
        updated.textContent = "La máquina ya no está encendida";
        return;
      }

      const history = data.history || [];
      cpuValues.length = 0;
      cpuValues.push(...history.map((point) => point.cpu).filter((value) => value !== null));
      memPercent = Boolean(data.mem_limit);
      memValues.length = 0;
      memValues.push(...history.map((point) => (
        memPercent ? (point.mem ?? 0) : point.used / 2 ** 30
      )));

      cpuValue.textContent = data.cpu_pct === null
        ? "Midiendo…"
        : `${data.cpu_pct.toFixed(1)} %`;
      memValue.textContent = data.mem_limit
        ? `${fmtBytes(data.mem_used)} / ${fmtBytes(data.mem_limit)}`
        : fmtBytes(data.mem_used);
      memNote.textContent = data.mem_limit
        ? `${data.mem_pct.toFixed(1)} % del límite`
        : "sin límite configurado";
      updated.textContent = `Actualizado ${new Date().toLocaleTimeString()}`;
      draw();
    } catch (error) {
      updated.textContent = error.message || "No se pudo leer el consumo";
    }
  };

  timer = setInterval(() => {
    if (!document.hidden) tick();
  }, 3000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !stopped) tick();
  });
  window.addEventListener("resize", draw);
  draw();
  tick();
}

initMetrics();

// --- Cajón de consola de la ficha -----------------------------------------
// Lo llama machine.html después de cargar xterm.js.

function initConsoleDrawer() {
  const toggle = document.getElementById("console-toggle");
  const drawer = document.getElementById("console-drawer");
  const host = document.getElementById("console-drawer-term");
  const status = document.getElementById("console-drawer-status");
  const close = document.getElementById("console-drawer-close");
  const resizeHandle = document.getElementById("console-drawer-resize");
  if (!toggle || !drawer || !host) return;
  if (typeof Terminal === "undefined" || typeof FitAddon === "undefined") return;

  let term = null;
  let fit = null;
  let ws = null;

  const sendResize = () => {
    if (term && ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "resize", rows: term.rows, cols: term.cols }));
    }
  };

  const ensureTerminal = () => {
    if (term) return;
    term = new Terminal({
      cursorBlink: true, fontSize: 14, scrollback: 5000,
      fontFamily: 'ui-monospace, "JetBrains Mono", Menlo, monospace',
      theme: { background: "#0b0e12", foreground: "#e6e8eb", cursor: "#e6e8eb" },
    });
    fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    attachTerminalClipboard(term);
    term.open(host);

    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}${toggle.dataset.consoleUrl}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      status.textContent = "Conectado";
      requestAnimationFrame(() => {
        fit.fit();
        sendResize();
        term.focus();
      });
    };
    ws.onmessage = (event) => term.write(
      typeof event.data === "string" ? event.data : new Uint8Array(event.data),
    );
    ws.onclose = () => {
      status.textContent = "Desconectado";
      term.options.cursorBlink = false;
    };
    term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "input", data }));
      }
    });
  };

  const fitTerminal = () => {
    if (!term || drawer.hidden) return;
    fit.fit();
    sendResize();
  };

  const HEIGHT_KEY = "hangar.console.height";
  const MIN_HEIGHT = 180;

  const maxHeight = () => Math.max(MIN_HEIGHT, window.innerHeight - 100);

  const saveHeight = () => {
    try {
      localStorage.setItem(HEIGHT_KEY, String(Math.round(drawer.getBoundingClientRect().height)));
    } catch (error) {
      // sin almacenamiento local
    }
  };

  const applyHeight = (value, persist = false) => {
    const height = Math.round(Math.max(MIN_HEIGHT, Math.min(value, maxHeight())));
    document.documentElement.style.setProperty("--console-drawer-height", `${height}px`);
    resizeHandle?.setAttribute("aria-valuenow", String(height));
    resizeHandle?.setAttribute("aria-valuemax", String(maxHeight()));
    if (persist) saveHeight();
    requestAnimationFrame(fitTerminal);
  };

  let storedHeight = 0;
  try {
    storedHeight = parseInt(localStorage.getItem(HEIGHT_KEY) || "0", 10) || 0;
  } catch (error) {
    storedHeight = 0;
  }

  // El botón lleva un icono: solo se cambia el texto
  const setToggleLabel = (text) => {
    const label = toggle.querySelector("span");
    if (label) label.textContent = text;
    else toggle.textContent = text;
  };

  const open = () => {
    drawer.hidden = false;
    document.body.classList.add("console-open");
    toggle.setAttribute("aria-expanded", "true");
    setToggleLabel("Ocultar consola");
    ensureTerminal();
    applyHeight(storedHeight || drawer.getBoundingClientRect().height);
    requestAnimationFrame(() => {
      fitTerminal();
      term.focus();
    });
  };

  const hide = () => {
    drawer.hidden = true;
    document.body.classList.remove("console-open");
    toggle.setAttribute("aria-expanded", "false");
    setToggleLabel("Consola");
  };

  toggle.addEventListener("click", () => {
    if (drawer.hidden) open();
    else hide();
  });
  close.addEventListener("click", hide);

  if (resizeHandle) {
    resizeHandle.addEventListener("pointerdown", (event) => {
      if (drawer.hidden || event.button !== 0) return;
      event.preventDefault();
      const startY = event.clientY;
      const startHeight = drawer.getBoundingClientRect().height;
      try {
        resizeHandle.setPointerCapture(event.pointerId);
      } catch (error) {
        // sin captura de puntero, se sigue pudiendo arrastrar
      }
      document.body.classList.add("console-resizing");

      const move = (moveEvent) => {
        applyHeight(startHeight + startY - moveEvent.clientY);
      };
      const finish = () => {
        resizeHandle.removeEventListener("pointermove", move);
        resizeHandle.removeEventListener("pointerup", finish);
        resizeHandle.removeEventListener("pointercancel", finish);
        document.body.classList.remove("console-resizing");
        saveHeight();
      };
      resizeHandle.addEventListener("pointermove", move);
      resizeHandle.addEventListener("pointerup", finish);
      resizeHandle.addEventListener("pointercancel", finish);
    });

    resizeHandle.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      event.preventDefault();
      const delta = event.key === "ArrowUp" ? 30 : -30;
      applyHeight(drawer.getBoundingClientRect().height + delta, true);
    });

    resizeHandle.addEventListener("dblclick", () => {
      applyHeight(Math.min(window.innerHeight * 0.45, 480), true);
    });
  }

  window.addEventListener("resize", () => {
    if (drawer.hidden) return;
    applyHeight(drawer.getBoundingClientRect().height);
    fitTerminal();
  });

  if (new URLSearchParams(location.search).get("console") === "1") open();
}
