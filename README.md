# CDPS · Práctica Creativa 1

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)
![KVM](https://img.shields.io/badge/KVM-libvirt-E57000?logo=linux&logoColor=white)
![Open vSwitch](https://img.shields.io/badge/Open%20vSwitch-ovs--vsctl-0A66C2)
![cloud-init](https://img.shields.io/badge/cloud--init-NoCloud-E95420?logo=ubuntu&logoColor=white)
![HAProxy](https://img.shields.io/badge/HAProxy-2.8-106DA9)
![Tests](https://img.shields.io/badge/tests-45%20OK-2EA44F)

Script en Python que levanta desde cero el escenario del balanceador de la Práctica 2 de **Centros de Datos y Provisión de Servicios** (ETSIT-UPM, curso 2026-27): máquinas virtuales KVM, tres redes Open vSwitch y la configuración de cada VM con cloud-init. Todo con un solo comando por fase:

```bash
python3 auto-p2.py define     # crea redes, discos, ISOs y VMs
python3 auto-p2.py start      # arranca y abre las consolas
python3 auto-p2.py stop       # apagado ordenado, conserva los discos
python3 auto-p2.py undefine   # lo borra todo (solo lo que creó el script)
```

Además de los requisitos obligatorios incluye **todas las partes opcionales** del enunciado:

| | Opcional | Cómo |
| --- | --- | --- |
| O1 | Monitorización | `auto-p2.py monitor`, apta para `watch` |
| O2 | Servicio web balanceado automático | Apache en S1..Sn y HAProxy en LB, configurados por cloud-init |
| O3 | Gestión de HAProxy | Página web de estadísticas y Runtime API, con acceso restringido |
| O4 | VMs individuales | `auto-p2.py start s2`, `auto-p2.py stop s2` |
| O5 | Cortafuegos | Reglas `ufw` en FW, justificadas y persistentes |

> **Guía paso a paso** para ponerlo en marcha y demostrar cada requisito y cada opcional, con lo que debe salir en cada comando: [GUIA.md](GUIA.md). Solo los comandos, por requisito: [DEMO.md](DEMO.md).

## Escenario

```mermaid
flowchart TB
    host["Host<br/>10.0.10.3"]
    c1["C1<br/>10.0.10.2"]
    fw["FW · ufw<br/>.1 | .129"]
    lb["LB · HAProxy<br/>.130 | .65"]
    s["S1 .. S5 · Apache<br/>10.0.10.66 .. .70"]

    host --- RED1
    c1 --- RED1
    RED1(["RED1 · 10.0.10.0/26"]) --- fw
    fw --- RED2(["RED2 · 10.0.10.128/26"])
    RED2 --- lb
    lb --- RED3(["RED3 · 10.0.10.64/26"])
    RED3 --- s
```

| Sistema | Interfaces | Rutas | Reenvío IP |
| --- | --- | --- | --- |
| C1 | `10.0.10.2/26` (RED1) | por defecto vía FW `10.0.10.1` | no |
| FW | `10.0.10.1/26` (RED1), `10.0.10.129/26` (RED2) | `10.0.10.64/26` vía LB `10.0.10.130` | sí |
| LB | `10.0.10.130/26` (RED2), `10.0.10.65/26` (RED3) | por defecto vía FW `10.0.10.129` | sí |
| S1..S5 | `10.0.10.66`..`.70/26` (RED3) | por defecto vía LB `10.0.10.65` | no |
| Host | `10.0.10.3/26` (RED1) | RED2 y RED3 vía FW `10.0.10.1` | - |

Solo se crean los servidores que indica `auto-p2.json`. No hay NAT: todo se encamina con rutas estáticas.

## Puesta en marcha

En el laboratorio (una vez por sesión):

```bash
/lab/cnvr/bin/prepare-vnx-debian
```

Descarga el código y copia a su lado la imagen base (la **corregida del 25/11/2026**), que no está en Git:

```bash
git clone https://github.com/felipearche/CDPS-Creative-Project-1.git
cd CDPS-Creative-Project-1
cp /lab/cdps/pc1/cdps-vm-base-pc1.qcow2 .
```

También se puede descargar de <https://idefix.dit.upm.es/download/cdps/pc1/>. El script no copia ni modifica la imagen ni la plantilla: solo comprueba que están.

Elige cuántos servidores quieres en `auto-p2.json`:

```json
{
  "num_servers": 3,
  "debug": false
}
```

`num_servers` es un entero de 1 a 5; cualquier otra cosa (`0`, `6`, `true`, `"3"`, `null`, JSON roto...) se rechaza sin crear nada. Con `"debug": true` se ven todos los comandos que ejecuta el script.

## Órdenes

| Orden | Qué hace |
| --- | --- |
| `define` | Crea RED1-RED3 con `ovs-vsctl`, configura la red del host, los discos qcow2 de diferencias, las ISOs de cloud-init y define las VMs con `virsh define` |
| `start [vm]` | Arranca el escenario (FW y LB primero) o una sola VM y abre su consola sin bloquear el script |
| `stop [vm]` | `virsh shutdown` de todo o de una VM. Si una VM lo ignora se repite cada 15 s, hasta 300 s; nunca se fuerza con `destroy` |
| `undefine` | Apaga, `virsh undefine` y borra los ficheros generados, los bridges, la IP y las rutas **que creó el script** |
| `monitor` | Estado de bridges y VMs, ping, HTTP y servidores de HAProxy. No cambia nada |

```text
$ python3 auto-p2.py monitor
Escenario CDPS PC1 con 2 servidor(es) web
Bridges OVS: RED1 ok, RED2 ok, RED3 ok
VM   ESTADO      IP            PING  HTTP
c1   running     10.0.10.2     ok    -
fw   running     10.0.10.1     ok    -
lb   running     10.0.10.130   ok    200 atendido por s1
s1   running     10.0.10.66    ok    200
s2   shut off    10.0.10.67    -     -
HAProxy (http://10.0.10.130:8404/stats):
  s1   UP     chequeo L7OK     peticiones 12
  s2   DOWN   chequeo L4TOUT   peticiones 9
```

## Código

| Fichero | Contenido |
| --- | --- |
| [`auto-p2.py`](auto-p2.py) | Programa principal: lectura del JSON, topología, órdenes y estado del escenario |
| [`lib_vm.py`](lib_vm.py) | Librería obligatoria: clases `VM` y `NET` (también exportada como `Red`) |
| [`services.py`](services.py) | Página de cada servidor, `haproxy.cfg` y lectura de la gestión de HAProxy |
| [`monitor.py`](monitor.py) | Salida de la orden `monitor` |
| [`firewall.py`](firewall.py) | Política de filtrado de FW |
| [`auto-p2.json`](auto-p2.json) | Configuración: número de servidores y depuración |
| [`plantilla-vm-pc1.xml`](plantilla-vm-pc1.xml) | Plantilla oficial de las VMs |
| [`tests/`](tests) | Pruebas automáticas y script de validación del escenario real |
| [`GUIA.md`](GUIA.md) | Guía de puesta en marcha y demostración |
| [`DEMO.md`](DEMO.md) | Comandos de demostración por requisito |

La librería sigue la interfaz pedida en el enunciado:

```python
from lib_vm import VM, Red

red = Red("RED1"); red.create_net(); red.destroy_net()

vm = VM("s1")
vm.define_vm(imagen, interfaces)   # disco qcow2, ISO cloud-init, XML y virsh define
vm.start_vm(); vm.show_console_vm(); vm.stop_vm(); vm.undefine_vm()
```

### Cómo funciona por dentro

- **cloud-init.** Para cada VM se generan `meta-data` (hostname), `network-config` (Netplan v2: direcciones y rutas) y `user-data`, y se empaquetan en `<vm>-cdata.iso` con `genisoimage`. Como `runcmd` solo se ejecuta en el primer arranque, los servicios se dejan habilitados en systemd y la configuración escrita en disco: todo sobrevive a `stop`/`start`.
- **Estado.** `.auto-p2-state.json` (permisos `0600`) guarda las VMs, los bridges, la IP y las rutas del host que creó el script, y la contraseña de gestión de HAProxy. `undefine` borra exactamente eso. Si `define` falla a medias, deshace lo creado.
- **Plantilla.** La plantilla publicada en idefix no trae el CD-ROM de cloud-init (la del enunciado sí); si falta, `lib_vm.py` lo añade.

## Partes opcionales

### Apache y HAProxy (O2)

La imagen ya trae `apache2` y `haproxy`, pero sin arrancar. Por cloud-init:

- Cada servidor sirve una página con su nombre e IP, y Apache queda habilitado.
- LB recibe un `haproxy.cfg` con `balance roundrobin` entre **exactamente** los N servidores definidos. Cada uno se comprueba con `GET /` cada 2 s: 2 fallos lo marcan DOWN y 2 éxitos UP. La cabecera `X-Servidor` dice quién contestó.

```bash
for i in 1 2 3 4; do curl -s http://10.0.10.130/; done
curl -si http://10.0.10.130/ | grep -i x-servidor
```

### Gestión de HAProxy (O3)

- **Web**: <http://10.0.10.130:8404/stats>. Solo responde al host `10.0.10.3` y pide usuario `admin` y una contraseña aleatoria generada en `define`, que no está en Git. Muestra el estado de cada servidor y permite deshabilitarlo o ponerlo en mantenimiento.

  ```bash
  python3 -c "import json;print(json.load(open('.auto-p2-state.json'))['haproxy_password'])"
  ```

- **Runtime API**: socket local `/run/haproxy/admin.sock`, solo para root dentro de LB. La imagen no trae `socat`, así que se instala la ayuda `haproxy-api`:

  ```bash
  haproxy-api show servers state
  haproxy-api disable server servidores_web/s2
  haproxy-api enable server servidores_web/s2
  ```

Para ver la detección de caídas: `python3 auto-p2.py stop s1`; en unos segundos HAProxy marca `s1` como DOWN y deja de enviarle peticiones. Con `start s1` vuelve a UP.

### VMs individuales (O4)

`start <vm>` y `stop <vm>` aceptan `c1`, `fw`, `lb` y `s1`..`s5`, siempre que la VM pertenezca al escenario definido. Al parar `fw` o `lb` se avisa de que se corta el tráfico entre las redes que unen.

### Cortafuegos (O5)

Se usa `ufw`, que ya viene en la imagen. El host es el puesto de administración, C1 es un cliente y RED2/RED3 son la zona interna.

| Regla | Por qué |
| --- | --- |
| Por defecto `deny incoming` y `deny routed` | Lo que no se permite expresamente se descarta |
| Respuestas e ICMP permitidos (reglas base de ufw) | Se mantiene la conectividad IP entre todos los sistemas |
| SSH a FW solo desde `10.0.10.3` | Administrar el cortafuegos sin abrirlo a los clientes |
| Host `10.0.10.3` hacia cualquier destino | El administrador necesita llegar a todo |
| RED1 hacia `10.0.10.130:80/tcp` | Los clientes usan la web solo a través del balanceador |

Resultado: C1 hace ping a todos y navega por `http://10.0.10.130`, pero no puede entrar directamente a los servidores, a la gestión de HAProxy ni por SSH. Lo bloqueado queda registrado como `[UFW BLOCK]` (`dmesg` en FW), y la política se carga sola en cada arranque.

## Pruebas

```bash
python3 -m unittest discover -s tests -v       # 45 pruebas, sin VMs ni sudo
bash tests/validacion_real.sh --caidas         # con el escenario arrancado
bash tests/validacion_real.sh --reinicio       # además, stop/start completo
```

Las pruebas unitarias simulan `virsh`, `ovs-vsctl` y `qemu-img`. `validacion_real.sh` comprueba el escenario de verdad:

- cloud-init, hostnames, rutas, `ip_forward` y ping entre todos los sistemas;
- Apache, reparto de HAProxy y gestión (401 sin contraseña, 200 con ella);
- reglas del cortafuegos y `monitor`;
- caída y recuperación de un servidor, y persistencia tras `stop`/`start`.

Se ha probado el ciclo completo con la imagen corregida y 1, 2, 3 y 5 servidores. La máquina de pruebas no tenía KVM y las VMs iban emuladas, mucho más lentas.

| N | Reparto de HAProxy | Con `s1` parado |
| --- | --- | --- |
| 1 | s1:4 | - |
| 2 (con cortafuegos) | s1:4 s2:4 | s2:8 |
| 3 | s1:4 s2:4 s3:4 | s2:6 s3:6 |
| 5 | 4 peticiones cada uno | 5 peticiones cada uno |

En todos los casos `undefine` dejó el host como estaba y la imagen base sin cambios.

## Requisitos del enunciado

| | Requisito | Dónde |
| --- | --- | --- |
| RQ1 | Se ejecuta junto a la imagen base y la plantilla, sin copiarlas | `auto-p2.py` (`BASE`, `TEMPLATE`) |
| RQ2 | Órdenes `define`, `start`, `stop`, `undefine` | `auto-p2.py` |
| RQ3 | `num_servers` de 1 a 5 en `auto-p2.json` | `read_config()` |
| RQ4 | Hostname y red con cloud-init | `VM._cloud_init()` |
| RQ5 | Todas las VMs con conectividad IP | `specifications()` y rutas |
| RQ6 | Discos qcow2 de diferencias | `qemu-img create -b` en `VM.define_vm()` |
| RQ7 | No interactivo | Todo sale de la CLI y del JSON |
| RQ8 | Trazas con `logging`, detalladas con `debug` | `initialize_logging()` |
| RQ9 | Librería con `VM` y `Red` | `lib_vm.py` |
| RQ10 | Bridges con `ovs-vsctl` | `NET.create_net()` / `destroy_net()` |
