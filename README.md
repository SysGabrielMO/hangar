# Hangar

Aplicación para gestionar desde un solo sitio las máquinas KVM, los
contenedores LXC (`lxc-*`) y los contenedores Docker de este equipo, y
también las instancias de tu proyecto de **OpenStack**. Se usa
como **aplicación de escritorio** (ventana propia) o desde el **navegador**.

Se ejecuta siempre con tu usuario, **nunca con sudo** (solo se usa sudo para
instalar paquetes y, si usas LXC, el ayudante del paso 4).

## Cómo es

![Portada: todas las máquinas, agrupadas por módulo, con su estado, consumo e IP](docs/img/portada.png)

<table>
<tr>
<td width="50%"><img src="docs/img/maquina.png" alt="Ficha de una máquina"><br><b>Ficha de una máquina</b>: encender, apagar, consola, red, consumo, snapshots y notas.</td>
<td width="50%"><img src="docs/img/nueva-openstack.png" alt="Crear una instancia de OpenStack"><br><b>Nueva instancia de OpenStack</b>: red, IP flotante, grupos, clave y recetas de cloud-init en un paso.</td>
</tr>
<tr>
<td><img src="docs/img/topologia.png" alt="Topología de red de OpenStack"><br><b>Topología de red</b>, como la de Horizon.</td>
<td><img src="docs/img/grupos-seguridad.png" alt="Grupos de seguridad"><br><b>Grupos de seguridad</b> y sus reglas, sin salir de Hangar.</td>
</tr>
<tr>
<td colspan="2"><img src="docs/img/buscador.png" alt="Buscador global"><br><b>Buscador (Ctrl+K)</b>: salta a cualquier máquina, red o sección escribiendo su nombre.</td>
</tr>
</table>

## Instalar la aplicación de escritorio, paso a paso

Probado en Debian 13; en Ubuntu los paquetes se llaman igual.

**1. Instala los paquetes del sistema.** Los imprescindibles:

```bash
sudo apt install git python3-venv python3-libvirt libxcb-cursor0 libnotify-bin genisoimage
```

Y los de lo que vayas a gestionar (si ya usas KVM, LXC o Docker, ya los tendrás):

```bash
sudo apt install libvirt-daemon-system qemu-system-x86 qemu-utils virtinst virt-viewer
```

```bash
sudo apt install lxc docker.io
```

`virt-viewer` es lo que abre la «Pantalla» de las VMs. Si instalaste Docker
desde la web oficial de Docker, no instales `docker.io`.

**2. Dale permisos a tu usuario** sobre libvirt y Docker:

```bash
sudo usermod -aG libvirt,docker $USER
```

(Si no usas Docker, deja solo `libvirt`: el grupo `docker` no existe sin él.)
**Cierra sesión y vuelve a entrar** (o reinicia) para que se apliquen. Puedes
comprobarlo con `groups`: deben salir `libvirt` y `docker`.

**3. Descarga Hangar:**

```bash
git clone https://github.com/SysGabrielMO/hangar.git ~/hangar && cd ~/hangar
```

**4. (Solo si usas LXC)** instala el ayudante que permite gestionar los
contenedores de `/var/lib/lxc` sin ejecutar Hangar como root:

```bash
sudo ./scripts/install-lxc-helper.sh
```

**5. Instala la aplicación** (con tu usuario, sin sudo):

```bash
./scripts/install-desktop.sh
```

Crea el entorno de Python, descarga Qt (PySide6, unos 700 MB, solo la primera
vez) y añade **Hangar** al menú de aplicaciones con su icono.

**6. Ábrela** desde el menú de aplicaciones, como cualquier programa. También
se puede abrir desde la terminal con `./hangar-app`.

### Actualizar

```bash
cd ~/hangar && git pull
```

Al abrirla, Hangar instala solo las dependencias nuevas. Si cambia el
ayudante de LXC, repite el paso 4. Si mueves la carpeta, repite el paso 5.

### Desinstalar

```bash
./scripts/install-desktop.sh --remove
```

```bash
sudo rm -f /usr/local/sbin/hangar-lxc-helper /etc/sudoers.d/hangar
```

Y borra la carpeta `~/hangar`.

### Cómo funciona la aplicación

- El servidor arranca solo, en un puerto libre, y se apaga al cerrar la ventana.
- Solo esa ventana puede usarlo: entra con una clave aleatoria, así que otro
  usuario del mismo equipo no puede abrirlo aunque llegue a `127.0.0.1`.
- La consola se abre en su propia ventana; las exportaciones van a Descargas.
- Atajos: F5 recarga, Alt+← / Alt+→ atrás y adelante, Ctrl+W cierra la ventana.
- Abierta desde el menú, los mensajes van a `~/.cache/hangar/hangar.log`.
- Usa la GPU para dibujar (scroll a 60 fps; sin ella, por CPU, va a unos 35).
  Sin tarjeta gráfica, como en una VM, va por CPU. Si Chromium se cae con la
  GPU, `hangar-app` la vuelve a abrir sin ella y lo recuerda
  (`~/.cache/hangar/no-gpu`; bórralo para volver a probar). `HANGAR_NO_GPU=1`
  o `HANGAR_GPU=1` la fuerzan. `HANGAR_DEBUG=1` muestra cada página que carga.

## En el navegador

Sin instalar Qt: haz los pasos 1 a 4 y después

```bash
./run.sh            # http://127.0.0.1:8090
./run.sh --reload   # modo desarrollo: recarga al cambiar el código
```

### LXC

Los contenedores de `/var/lib/lxc` son de root. Para no ejecutar toda la app
como root, Hangar usa un script ayudante con un conjunto cerrado de acciones
y una regla de sudo solo para ese script:

```bash
sudo ./scripts/install-lxc-helper.sh
```

Instala `/usr/local/sbin/hangar-lxc-helper` y `/etc/sudoers.d/hangar`.
Vuelve a ejecutarlo cada vez que cambie `scripts/hangar-lxc-helper`.

Al modificar un contenedor, el ayudante guarda antes una copia del config en
`/var/lib/lxc/NOMBRE/config.hangar.bak`.

## Buscador (Ctrl+K)

Desde cualquier página, **Ctrl+K** (o la tecla **/**, o *Buscar…* en la barra
lateral) abre un buscador para saltar a cualquier cosa escribiendo su nombre:
máquinas (también por IP o descripción), secciones, módulos, redes de libvirt y
Docker y, si tienes OpenStack, sus redes, routers, grupos de seguridad,
volúmenes, imágenes, pares de claves e IPs flotantes. Da igual mayúsculas o
tildes; con las flechas te mueves y con Enter vas, y lo que buscabas se
resalta en la página. Dentro de una terminal, Ctrl+K sigue siendo de bash.

## Qué se aplica en caliente

| | CPU / memoria | Disco |
|---|---|---|
| KVM | en el próximo arranque si está encendida | al momento (luego amplía la partición dentro) |
| LXC | en caliente si está encendido (cgroups) | — |
| Docker | en caliente | — |

## Panel de capacidad

La barra lateral muestra siempre la RAM, la carga y el disco del host
(`/var/lib`: imágenes de VM, LXC y Docker). La portada añade la RAM/vCPU que
suman los límites configurados en las máquinas. Si entre todas superan la RAM del host,
avisa en ámbar.

Cada módulo indica lo que necesita y, si sus máquinas apagadas no caben en la
memoria libre, «Preparar clase» lo advierte antes de lanzar la tarea (se
puede forzar desde el diálogo de confirmación).

Los botones ▶/■ de cada fila arrancan o paran esa máquina sin abrir la ficha.
La papelera la borra: enseña lo mismo que Ajustes → Borrar (qué se borra, qué se
conserva y las opciones) y pide escribir el nombre para confirmar.
El estado, las IPs y las cifras del host se refrescan solos cada 6 segundos.

**Acciones en lote**: marca varias máquinas con la casilla de la izquierda (la
de la cabecera marca el grupo entero; con Mayús se marca un tramo) y aparece
una barra abajo para arrancarlas, apagarlas o moverlas de módulo de una vez.
Solo se toca lo que hace falta: no se arranca lo encendido ni se apaga lo
apagado. Borrar en lote no existe a propósito.

La IP de una máquina apagada sale atenuada y con «última»: es la última que
se le vio, no una que responda ahora.

La columna **Uso ahora** enseña, en las máquinas encendidas, dos barritas con
lo que consumen de verdad: la CPU sobre el total del equipo y la RAM sobre su
límite (o sobre la RAM del equipo si no tiene). Se lee de una vez por
tecnología (una conexión a libvirt, los cgroups de LXC, Docker en paralelo) y
solo si hay alguna encendida.

Solo se suma la RAM con límite configurado: un contenedor Docker o LXC sin
límite no reserva una cantidad concreta y no entra en la cuenta.

## Por qué responde rápido

- La lista de máquinas se guarda un par de segundos y se comparte entre la
  portada, su refresco, las consolas, las redes y las fichas. Cualquier cambio
  hecho desde Hangar la invalida al momento; si es algo más vieja, la página
  sale con ella y se refresca por detrás.
- Arrancar, apagar o reiniciar no deja la página esperando: si la acción tarda
  (apagar un contenedor son 10 s o más) sigue en segundo plano, y la portada y
  la ficha se actualizan solas cuando termina. Si acaba mal, sale un aviso.
- **Avisos del escritorio**: cuando termina algo largo (crear una máquina, un
  snapshot, un volumen o una imagen de OpenStack, ampliar un volumen…) sale
  una notificación del sistema, así no tienes que estar mirando la página.
  Usa `notify-send` (paquete `libnotify-bin`); `HANGAR_NOTIFY=0` los apaga.
- Las consultas a LXC (que pasan por `sudo`) se agrupan y se reutilizan, y la
  página Redes pregunta una vez por tecnología en lugar de una por máquina.
- CSS, JavaScript e iconos llevan su versión en la URL y el navegador no los
  vuelve a pedir.

## Seguridad

Hangar controla el host con permisos equivalentes a root (grupos `libvirt`
y `docker`, más el ayudante LXC), así que:

- Escucha solo en `127.0.0.1`.
- Rechaza peticiones cuyo `Host` no sea `localhost`/`127.0.0.1` (DNS rebinding).
- Rechaza POST enviados desde otras webs (CSRF): una página maliciosa no puede
  mandar un formulario oculto a Hangar.
- Las notas en Markdown no ejecutan HTML incrustado.
- La consola web (websocket) exige que el `Origin` sea el propio Hangar: una
  web externa no puede abrir una shell en tus máquinas.

- Como aplicación de escritorio, además exige una clave aleatoria que solo
  conoce su ventana: otros usuarios del mismo equipo no pueden usarlo.

En modo navegador (`run.sh`) no tiene usuarios ni contraseña: en un equipo
compartido usa la aplicación de escritorio, y no lo expongas nunca a la red.

## Estructura

```
hangar/
  desktop.py           aplicación de escritorio (ventana Qt + servidor interno)
  main.py              rutas de máquinas y API JSON (FastAPI)
  common.py            plantillas, seguridad y utilidades compartidas
  console.py           consola web (websocket ↔ pseudo-terminal) y /consoles
  networks.py          página de redes
  modules.py           preparar/recoger el laboratorio y exportación
  metrics.py           consumo de CPU/RAM para la pestaña Rendimiento
  jobs.py              tareas en segundo plano
  db.py                módulo, descripción, notas y etiquetas (SQLite en ~/.local/share/hangar)
  health.py            página «Estado»: qué funciona, qué no y cómo arreglarlo
  openstack_ui.py      lo de Horizon: redes, routers, grupos, IPs flotantes, volúmenes…
  drivers/
    base.py            modelo Machine y la interfaz común de los drivers
    kvm.py             libvirt (qemu:///system)
    lxc.py             lxc-* a través del ayudante
    docker_driver.py   SDK oficial de Docker
    openstack_driver.py  openstacksdk (clouds.yaml): instancias de la nube
  templates/           páginas HTML (Jinja2)
  static/              style.css, app.js, consolas.css y consolas.js
  static/fonts/        Barlow y Barlow Semi Condensed (licencia OFL, en OFL.txt)
tests/                 suite de pytest (API, drivers, modo clase, métricas)
scripts/               ayudante LXC, acceso directo del menú y env.sh (prepara .venv)
hangar-app             abre la aplicación de escritorio
run-tests.sh           ejecuta la suite de tests
run.sh                 abre el servidor para usarlo en el navegador
```

Para añadir algo nuevo a las tres tecnologías: añade el método en
`drivers/base.py`, impleméntalo en cada driver y úsalo desde `main.py`.

## Módulos

Cada máquina puede pertenecer a un módulo del grado (ASO, BBDD, IMPWEB,
SERVICIOS, INFRAESTRUCTURA, PROYECTO INTEGRADO, SEGURIDAD). Se asigna desde el
desplegable de la cabecera de su ficha, en «Notas», al crearla o, si aún no
tiene módulo, desde la portada. La lista
está en `MODULES` de `hangar/db.py`.

Por módulo puedes **preparar la clase** (arranca las máquinas en orden, espera
a que tengan IP y resume cómo ha ido), **recoger** (las apaga y espera a que
terminen) y **exportar** su documentación en Markdown (máquinas, recursos,
redes, IPs y tus notas), útil para la memoria de una práctica.

Preparar en orden evita arrancar nueve VMs a la vez y ahogar el host. Si una
máquina no consigue IP en el tiempo máximo (75 s en KVM, 45 s en LXC, 15 s en
Docker), el resto sigue y esa queda marcada como «sin IP» en el registro.

## Rendimiento

La pestaña **Rendimiento** de cada máquina encendida muestra su CPU (en % del
host) y su RAM (usada y límite), con una gráfica de los últimos minutos. Se
actualiza cada 3 s mientras la pestaña está abierta; el histórico vive en
memoria y se pierde al reiniciar Hangar. La primera lectura de CPU tarda una
muestra en estar lista y muestra «Midiendo…»; la RAM aparece desde el principio.

- **KVM**: tiempo de CPU de libvirt y la memoria que el invitado usa de verdad
  (globo virtio); sin globo, la del proceso de QEMU, sin pasar de la RAM de la VM.
- **Docker**: `container.stats()` (descontando la caché de página).
- **LXC**: el cgroup del contenedor (`/sys/fs/cgroup/lxc.payload.<nombre>`), sin
  pasar por el ayudante; si no existe (cgroup v1), `CPU use` y `Memory use` de
  `lxc-info`.

La pestaña **Resumen** enseña lo mismo en pequeño junto a las redes con sus
IPs, los discos, el último snapshot y las notas; los datos técnicos (UUID,
arquitectura…) quedan plegados en «Detalles técnicos».

Si una máquina no tiene límite de memoria (por ejemplo, un contenedor Docker
sin `--memory`), se muestra el consumo en MiB/GiB y «sin límite configurado».

## Consola

- **Consola** (máquinas encendidas): el botón de la ficha abre un **cajón
  inferior** con [xterm.js](https://xtermjs.org/) (incluido en
  `hangar/static/vendor`, funciona sin Internet). Se puede ocultar y volver a
  mostrar sin salir de la ficha, así que sigues viendo los datos de la máquina.
  KVM usa la consola serie (`virsh console`), LXC `lxc-attach` y Docker
  `docker exec -it`.
- **Copiar y pegar** en cualquier terminal: `Ctrl+Shift+C` y `Ctrl+Shift+V`,
  como en Terminator.
- **Varias consolas**: el enlace «Abrir en pestañas» del cajón (o **Consolas**
  en la barra lateral) abre un espacio con varias terminales en pestañas.
  Puedes añadir máquinas con «Añadir consola»; la URL y el navegador recuerdan
  las abiertas.
- **Pantalla** (VMs con SPICE/VNC): abre `virt-viewer` en tu escritorio.

## Red

Pestaña **Red** de cada máquina: añadir y quitar interfaces y cambiar su IP.

| | Cómo se cambia la IP |
|---|---|
| KVM, red con DHCP | reserva DHCP en la red de libvirt (y renovación dentro si tiene agente) |
| KVM, red sin DHCP o bridge | dentro de la VM con qemu-guest-agent: NetworkManager, netplan, systemd-networkd o `/etc/network/interfaces` (persistente); `netsh` en Windows |
| LXC | `lxc.net.N.ipv4.address/gateway` en el config, al reiniciar |
| Docker | reconecta a la red con IP fija (solo redes creadas por ti con subred) |

La página **Redes** muestra todas las redes libvirt, bridges y redes Docker
con las máquinas e IPs de cada una, y permite crear redes libvirt (NAT o
aisladas, con o sin DHCP) y redes Docker.

En la pestaña **Red** de la máquina puedes **anotar la IP configurada** de cada
interfaz. Se muestra aunque la máquina esté apagada, junto a las reservas DHCP
de libvirt y las IPs estáticas de LXC. Al cambiar una IP estática desde Hangar
también se guarda sola.

Hangar intenta descubrir la IP por el agente QEMU, las concesiones/reservas
DHCP y la tabla ARP del host, y recuerda la última IP vista. Si una VM tiene
una IP estática configurada **solo dentro** de ella y no tiene agente, DHCP ni
ARP, el hipervisor no puede conocerla: anótala en Red o instala
`qemu-guest-agent` para que aparezca sola.

## Agente QEMU

Las VM nuevas se crean ya con el canal `org.qemu.guest_agent.0`. Para una VM
antigua, abre **Ajustes → Agente QEMU** y pulsa **Añadir canal del
agente**; si está encendida se intenta en caliente y, si no, se aplica al
reiniciar.

Dentro de la VM hay que instalar y arrancar el agente:

```bash
sudo apt install qemu-guest-agent
sudo systemctl enable --now qemu-guest-agent
```

Con eso Hangar puede leer las IPs estáticas de redes privadas, además de usar
el agente para cambiar IPs o activar la consola serie.

## Crear máquinas

Botón **+ Nueva máquina**. La creación corre en segundo plano y abre una
página con el registro en directo (las tareas viven en memoria: si reinicias
Hangar se pierde el registro, no la máquina).

- **KVM**: usa `virt-install` (desde una ISO de cualquier pool activo; la VM
  arranca y la instalas con virt-manager/virt-viewer) o `virt-clone` (la VM
  origen debe estar apagada). Si osinfo no detecta la ISO, indica el sistema
  (p. ej. `debian13`, `win11`) para que elija los dispositivos adecuados.
  El formulario admite **varios discos** (`20:default:qcow2`, uno por línea) y
  **varias redes** con desplegables de red/bridge y modelo de tarjeta; también
  puedes crear una red de libvirt nueva sin salir del alta. Además puede arrancar
  una **imagen qcow2 existente** (por ejemplo, una cloud image): crea un disco
  diferencial de ese tamaño. Si pegas un **cloud-config en YAML**, Hangar
  genera la ISO seed (NoCloud) y la conecta como CD-ROM para que la VM se
  configure al arrancar.
- **LXC**: `lxc-create -t download`; la lista de imágenes se lee del servidor
  de linuxcontainers.org.
- **Docker**: si la imagen no está, se descarga antes de crear.

## OpenStack

Si en `~/.config/openstack/clouds.yaml` hay una nube llamada `openstack` (o la
que diga `OS_CLOUD` / `HANGAR_OS_CLOUD`), sus instancias salen en la portada
junto a las demás, con la etiqueta roja **OpenStack**. Hace falta la librería
`openstacksdk`, que ya viene con el cliente:

```bash
sudo apt install python3-openstackclient
```

El `clouds.yaml` es el que se descarga de Horizon (*Acceso a la API →
Descargar fichero clouds.yaml*) con la contraseña añadida en `auth`. Si no hay
ninguno, Hangar funciona igual y simplemente no enseña OpenStack
(`HANGAR_OPENSTACK=0` lo apaga aunque lo haya).

- **Crear** (*Nueva máquina → OpenStack*), lo mismo que `crear-vm-op.sh`:
  imagen, flavor (con los `vol.*` pide el tamaño del volumen de arranque),
  red, IP flotante (una libre del proyecto o una nueva), grupos de seguridad
  (con casillas, y al lado lo que deja entrar cada uno; si ninguno abre el 22
  te avisa de que no podrás entrar por SSH), par de claves (o **crear uno
  nuevo** en ese momento: la privada se guarda en `~/.ssh/<nombre>.pem`) y
  cloud-init. Antes de pedirla comprueba la cuota del proyecto. Al terminar
  dice con qué `ssh` entrar (con `-i` si la clave es una de las que guardó
  Hangar), y la terminal de Hangar ya entra con ese usuario y esa clave.
- **Cloud-init con recetas** (también al crear una VM KVM desde una imagen
  qcow2): marcas lo que quieres (actualizar el sistema, tu usuario con tu
  clave SSH y sudo, herramientas de red, Apache, Nginx, PHP, MariaDB, Docker,
  hora de Madrid) y Hangar escribe el YAML en el cuadro, donde lo puedes
  retocar. Los paquetes cambian solos entre Debian/Ubuntu y Rocky/Fedora.
  También vale una plantilla tuya de `~/cloudinit` (o de
  `HANGAR_CLOUDINIT_DIR`) o uno escrito a mano. Si lo marcas, cambia el
  `hostname:` (y el `fqdn:`) por el nombre de la instancia, sin tocar el
  fichero original.
- **Borrar** (Ajustes → Borrar), lo mismo que `borrar-vm-op.sh`: libera las
  IPs flotantes (o solo las desasocia, si desmarcas la casilla) y, si quieres,
  borra también los volúmenes. Se puede borrar encendida y va en segundo plano.
- **Arrancar, apagar, reiniciar** desde la portada o la ficha, también en lote.
- **Consola**: la terminal de Hangar entra por **SSH** a la IP flotante, con
  tu clave, igual que las de KVM o Docker (también en la página de consolas en
  pestañas). El usuario es el de la imagen (`debian`, `ubuntu`…); si tu
  cloud-init crea otro, cámbialo en el Resumen de la instancia (*Usuario SSH*).
  Cada instancia tiene su propio `known_hosts`, porque OpenStack reutiliza las
  IPs flotantes. Sin IP flotante queda la **Consola web** (noVNC).
- **Topología de red** (en la barra lateral): el mismo dibujo que «Red →
  Topología de red» de Horizon, con cada red como una barra de color, los
  routers y las instancias con la IP que tienen en cada red. Pulsa una
  instancia para abrir su ficha.
- **Cuota**: la portada enseña cuántas instancias, vCPU y RAM llevas usadas de
  tu proyecto, y el formulario de alta lo recuerda antes de crear.
- **Renombrar** desde Ajustes. El flavor se cambia desde Horizon.

### Lo de Horizon, dentro de Hangar

En la barra lateral, el grupo **OpenStack** tiene los mismos apartados que el
menú *Proyecto* de Horizon, con lo que se usa en clase:

- **Redes**: crear redes con su subred (CIDR, puerta de enlace o ninguna, DHCP,
  DNS), añadir y borrar subredes y borrar redes.
- **Routers**: crearlos con o sin salida a la red externa, conectar y
  desconectar subredes, dar o quitar la salida y borrarlos (les quita antes las
  interfaces).
- **Grupos de seguridad**: crearlos y borrarlos; añadir reglas con atajos
  (SSH, HTTP, HTTPS, ICMP, DNS, MySQL, PostgreSQL, MongoDB, RDP…) o
  personalizadas (protocolo, puertos, origen y dirección), quitar reglas y
  aplicar o quitar el grupo a una instancia.
- **IPs flotantes**: reservar, asociar a una instancia, desasociar y liberar.
- **Volúmenes**: crear (vacíos o desde una imagen), conectar a una instancia,
  desconectar, ampliar y borrar.
- **Pares de claves**: importar tu clave pública (o elegir una de `~/.ssh`) o
  crear un par nuevo; la clave privada se guarda en `~/.ssh/<nombre>.pem`,
  legible solo por ti.
- **Imágenes**: ver las de la nube y las tuyas, crear una imagen de una
  instancia y borrar las tuyas.
- **Topología** de red, como la de Horizon.

En la ficha de cada instancia, la pestaña **Snapshots** ya funciona: crea una
imagen de la instancia, **Volver a este** la reconstruye desde esa imagen
(conserva nombre, IPs y volúmenes) y se pueden borrar.

Todo es real en la nube, como en Horizon: lo que borra o corta algo pide
confirmación. Mientras un volumen o una imagen se están creando, la página se
recarga sola hasta que terminan.

No hay pestañas de Rendimiento ni Usuarios para OpenStack: la nube no da el
consumo de las instancias a usuarios normales. Tampoco cuentan para la RAM de este equipo. La lista se pide a la nube
como mucho cada 8 s. Si no hay conexión con ella (fuera del instituto, sin
VPN), **Hangar no se queda esperando**: la portada sale enseguida con lo demás
y un aviso (la librería de OpenStack tarda unos 40 s en rendirse, así que no se
espera más de 2,5 s), las páginas de OpenStack avisan como mucho a los 10 s, y
durante los 30 s siguientes ni lo intentan. En cuanto la nube contesta, sus
instancias aparecen solas.

## Discos (KVM)

La pestaña **Discos** de una VM lista sus discos y permite **añadir uno**:
tamaño en GiB, pool activo, formato (qcow2/raw) y bus (virtio/SCSI/SATA). Se
crea un volumen nuevo en el pool y se conecta en caliente si la VM lo admite;
si no, queda en la configuración para el próximo arranque. El disco se crea
vacío: después hay que formatearlo y montarlo dentro de la VM.

## Tus datos y la página de Estado

Las notas, descripciones, módulos, IPs anotadas y usuarios SSH se guardan en
`~/.local/share/hangar/hangar.db` (o en `HANGAR_DATA_DIR`), **fuera de la
carpeta de Hangar**: borrar y volver a clonar Hangar ya no se los lleva. Si
venías de una versión anterior, la primera vez que abras Hangar los mueve solo
desde `data/hangar.db` (la copia vieja queda como `data/hangar.db.movida`).

**Estado** (en la barra lateral) dice qué funciona y qué no, y para cada
problema da la orden que lo arregla, lista para copiar: si estás en la última
versión y si `origin` apunta al repositorio oficial, si falta `libxcb-cursor0`,
si la GPU quedó desactivada, si tienes acceso a libvirt y Docker, si el ayudante
de LXC está instalado y al día, y qué `clouds.yaml` usa OpenStack y cuánta cuota
te queda. Desde ahí también se **descarga una copia de seguridad** de tus datos
y se **restaura** (la actual se guarda al lado como `hangar.antes-de-restaurar.db`).

Si hay una versión nueva en GitHub, Estado enseña el botón **Actualizar**: hace
el `git pull` por ti (solo si es un avance limpio, sin pisar cambios tuyos, y
siempre desde el repositorio oficial por HTTPS) y Hangar se reinicia solo.
Además, **al abrir Hangar** sale una ventana si hay versión nueva, con lo que
trae y el botón **Actualizar ahora**; «Ahora no» la deja tranquila hasta la
próxima vez que lo abras.

Si OpenStack no te sale, Estado trae la guía **Cómo activar OpenStack en
Hangar**, paso a paso y con los pasos que ya tienes hechos marcados. En *Nueva
máquina* hay un acceso directo a ella.

**Si algo no funciona, mira primero Estado.**

## Problemas frecuentes

**«No se puede conectar a Docker»**: Hangar indica la causa en el mensaje.

- *Tu usuario no tiene permiso*: añádelo al grupo `docker` y **cierra sesión
  y vuelve a entrar** (o reinicia); si no, el grupo no se aplica.

  ```bash
  sudo usermod -aG docker $USER
  ```
- *El servicio no está arrancado*: `sudo systemctl enable --now docker`
- *Docker no está instalado*: Hangar funciona igual con KVM y LXC; para
  usarlo, `sudo apt install docker.io`.
- Con **Docker Desktop** o **Docker rootless**, Hangar usa el mismo contexto
  que el comando `docker` (`docker context show`), así que no hay que
  configurar nada.

**«No se puede conectar a qemu:///system»**: instala libvirt
(`sudo apt install libvirt-daemon-system`) y añade tu usuario al grupo
`libvirt` (`sudo usermod -aG libvirt $USER`, y vuelve a iniciar sesión).

**«.venv/bin/uvicorn: No existe el fichero o el directorio»**: pasaba con
versiones antiguas de `run.sh` cuando la primera instalación fallaba a medias.
Actualiza (`git pull`) y vuelve a ejecutar `./run.sh`: ahora repara el entorno
solo, y si falta algo del sistema (`python3-venv`, `python3-libvirt`) te dice
qué instalar. También reinstala las dependencias cuando cambian tras un
`git pull`.

**«address already in use»**: ya hay un Hangar en marcha en el puerto 8090;
úsalo, páralo o arranca otro con `PORT=8091 ./run.sh`. La aplicación de
escritorio no tiene este problema: elige sola un puerto libre.

**La aplicación no se abre desde el menú**: mira `~/.cache/hangar/hangar.log`
o lánzala desde una terminal con `./hangar-app` para ver el error.

## API

- `GET /api/machines`: todas las máquinas con sus metadatos
- `GET /api/status`: estado, IPs y cifras del host (lo usa el refresco de la portada)
- `GET /api/metrics/{kind}/{id}`: CPU/RAM actuales e histórico reciente
- `GET /api/machines/{kind}/{id}`: ficha completa
- Documentación interactiva en `/docs`

## Tests

```bash
./run-tests.sh
```

Instala `pytest`/`httpx` en el entorno la primera vez y ejecuta la suite. Las
pruebas no arrancan máquinas reales: simulan los drivers y usan `TestClient`
para la API. Cubren, entre otras cosas, la validación de IPs, las rutas
seguras, los parsers de LXC, el modo clase, las métricas y la página de
consolas. GitHub Actions las ejecuta en cada push y pull request
(`.github/workflows/tests.yml`).

## Hoja de ruta

- [x] Listar y ver la ficha de KVM, LXC y Docker
- [x] Descripción, etiquetas y notas en Markdown
- [x] Usuarios (`/etc/passwd`) de cada máquina
- [x] Arrancar, apagar, reiniciar, forzar apagado y reanudar si está pausada
- [x] Modificar CPU, memoria y arranque automático (KVM, LXC, Docker),
      ampliar discos KVM y política de reinicio Docker
- [x] Crear máquinas: KVM desde ISO o clonando, LXC desde las imágenes de
      `lxc-download`, Docker con puertos, volúmenes y variables
- [x] Módulos del grado, con acciones por módulo y exportación a Markdown
- [x] Consola web (terminal), consolas en pestañas y pantalla con virt-viewer
- [x] Añadir/quitar interfaces y cambiar IPs; página de redes
- [x] Panel de capacidad del host, aviso antes de encender un módulo que no
      cabe y acciones de arranque/parada por fila
- [x] Añadir discos a una VM KVM
- [ ] Quitar discos
- [x] Borrar, con plan de lo que se borra/conserva y confirmación escribiendo
      el nombre (KVM no borra ISOs ni discos que use otra VM)
- [x] Snapshots: crear, listar, volver y borrar (KVM internos, con memoria si
      está encendida; LXC con `lxc-snapshot`, contenedor apagado)
- [x] Métricas (gráficas de CPU/RAM)
- [x] Tests automáticos y CI
- [x] Crear desde imagen qcow2 con cloud-init
- [x] Canal del agente QEMU en VM nuevas y existentes
