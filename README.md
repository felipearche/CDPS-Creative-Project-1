# CDPS: Práctica Creativa 1 (2026-27)

Automatización en Python del escenario de la Práctica 2 mediante KVM/libvirt, Open vSwitch y cloud-init. Implementa las órdenes obligatorias `define`, `start`, `stop` y `undefine` con 1 a 5 servidores y, como partes opcionales, `monitor`, arranque/parada de una sola VM, Apache + HAProxy automáticos, gestión protegida de HAProxy y cortafuegos en FW.

## Estado

| | Estado |
| --- | --- |
| RQ1-RQ10 (obligatorios) | Implementados. Ver la matriz de requisitos más abajo. |
| O1 `monitor` | Implementado |
| O2 Apache en S1-Sn + HAProxy en LB arrancados por cloud-init | Implementado |
| O3 Gestión de HAProxy (web y Runtime API) con control de acceso | Implementado |
| O4 `start <vm>` / `stop <vm>` | Implementado |
| O5 Filtrado en FW con ufw | Implementado |
| Pruebas automáticas (mocks) | 45 |
| Pruebas reales | Escenario completo con la imagen corregida del 25/11 y N = 1, 2, 3 y 5. Ver [Pruebas realizadas](#pruebas-realizadas) |

## Topología y direccionamiento

```text
  Host (.3)      C1 (.2)
     |             |
     +---- RED1 ---+---- FW (.1 / .129)      cortafuegos (ufw)
                            |
                           RED2
                            |
                        LB (.130 / .65)      HAProxy :80, gestión :8404
                            |
                           RED3
                       +----+----+
                       S1   ...  S5          Apache :80
                      (.66)     (.70)
```

| Red | Subred | Interfaces |
| --- | --- | --- |
| RED1 | `10.0.10.0/26` | C1 `.2`, FW `.1`, host `.3` |
| RED2 | `10.0.10.128/26` | FW `.129`, LB `.130` |
| RED3 | `10.0.10.64/26` | LB `.65`, S1-S5 `.66`-`.70` |

| Sistema | Rutas | Reenvío IP |
| --- | --- | --- |
| C1 | por defecto vía `10.0.10.1` (FW) | no |
| FW | `10.0.10.64/26` vía `10.0.10.130` (LB) | sí |
| LB | por defecto vía `10.0.10.129` (FW) | sí |
| S1-S5 | por defecto vía `10.0.10.65` (LB) | no |
| Host | `10.0.10.128/26` y `10.0.10.64/26` vía `10.0.10.1` (FW) | - |

Se crean únicamente los servidores indicados en `auto-p2.json`. No hay NAT: todo el tráfico se encamina con rutas estáticas.

## Archivos

| Archivo | Función |
| --- | --- |
| `auto-p2.py` | Programa principal: órdenes, topología, estado y ciclo de vida del escenario |
| `lib_vm.py` | Librería obligatoria: clases `VM` y `NET` (exportada también como `Red`) |
| `services.py` | Opcional: página de cada servidor, `haproxy.cfg` y lectura de la gestión de HAProxy |
| `monitor.py` | Opcional: salida de `auto-p2.py monitor` |
| `firewall.py` | Opcional: política de filtrado de FW (reglas ufw justificadas) |
| `auto-p2.json` | Número de servidores (1–5) y nivel de depuración |
| `plantilla-vm-pc1.xml` | Plantilla XML oficial para las VMs |
| `tests/` | Pruebas automáticas con mocks y `validacion_real.sh` para el escenario real |

La imagen base `cdps-vm-base-pc1.qcow2` (usar la **corregida el 25/11/2026**) se obtiene de `/lab/cdps/pc1/` o de <https://idefix.dit.upm.es/download/cdps/pc1/> y **no se incluye en Git**. El script no copia ni modifica la imagen ni la plantilla: deben estar ya en el directorio de trabajo.

## Uso

```bash
/lab/cnvr/bin/prepare-vnx-debian       # una vez, en el laboratorio
cd <directorio con la imagen base, la plantilla y los scripts>
python3 auto-p2.py define
python3 auto-p2.py start
python3 auto-p2.py monitor             # o: watch -n 5 python3 auto-p2.py monitor
python3 auto-p2.py stop
python3 auto-p2.py undefine
```

| Orden | Qué hace |
| --- | --- |
| `define` | Crea los bridges OVS, la red del host, los discos QCOW2 diferenciales, las ISOs cloud-init, los XML y las definiciones de libvirt (`virsh define`) |
| `start` | Arranca las VMs (FW y LB primero) y abre una consola por VM sin bloquear el script |
| `stop` | Apagado ordenado (`virsh shutdown`, repetido cada 15 s si una VM lo ignora, máximo 300 s; nunca fuerza con `destroy`); conserva discos y cambios |
| `undefine` | Apaga, libera las VMs (`virsh undefine`) y borra solo lo que creó el script |
| `start <vm>` / `stop <vm>` | Lo mismo para una sola VM del escenario (`c1`, `fw`, `lb`, `s1`...`s5`) |
| `monitor` | Estado de bridges y VMs, ping y HTTP desde el host y estado de los servidores en HAProxy. No modifica nada |

`auto-p2.json`:

```json
{
  "num_servers": 2,
  "debug": false
}
```

`num_servers` debe ser un entero de 1 a 5 (se rechazan `0`, `6`, `true`, `1.5`, `"3"`, `null`...). Con `"debug": true` se muestran todos los comandos ejecutados. `stop`, `undefine` y `monitor` funcionan aunque el JSON esté dañado, porque usan el inventario guardado.

### cloud-init

Para cada VM se generan `meta-data` (identificador y hostname), `network-config` (direcciones y rutas, Netplan v2) y `user-data` (hostname, reenvío IP persistente en FW/LB, reaplicación de Netplan tras cada arranque y los servicios opcionales). Se empaquetan en `<vm>-cdata.iso` (NoCloud) con `genisoimage`.

`runcmd` solo se ejecuta en el primer arranque; por eso los servicios se dejan habilitados en systemd (`systemctl enable --now`) y la configuración queda escrita en disco: sobreviven a `stop`/`start`.

La plantilla publicada en idefix no incluye el CD-ROM de cloud-init (la del enunciado sí): si falta, `lib_vm.py` lo añade al XML de cada VM.

### Estado y limpieza

El inventario se guarda en `.auto-p2-state.json` (permisos `0600`): VMs, bridges, dirección y rutas del host que **creó** el script, y la contraseña de gestión de HAProxy. `undefine` elimina exactamente eso y los ficheros generados (`*.qcow2` de las VMs, `*.xml`, `*-cdata.iso`, `.cloud-init/`), conserva la imagen base, la plantilla y los recursos preexistentes. Si `define` falla a medias, se deshace lo creado; si tampoco se puede deshacer, se conserva el estado para reintentar `undefine`.

## Partes opcionales

### O1: Monitor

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

Solo consulta (`virsh domstate`, `ovs-vsctl br-exists`, `ping`, HTTP con tiempo límite de 2 s). Apto para `watch -n 5 python3 auto-p2.py monitor`.

### O2: Apache y HAProxy automáticos (`services.py`)

La imagen ya trae `apache2` y `haproxy` instalados pero sin arrancar. Por cloud-init:

- **S1...Sn**: `/var/www/html/index.html` con el nombre y la IP del servidor y `systemctl enable --now apache2`.
- **LB**: `/etc/haproxy/haproxy.cfg` con un frontal en el puerto 80 y `balance roundrobin` entre **exactamente** los `num_servers` servidores definidos. Cada servidor lleva `check` (`option httpchk GET /`, cada 2 s; 2 fallos → DOWN, 2 éxitos → UP). HAProxy añade la cabecera `X-Servidor` con el servidor que contestó.

```bash
for i in 1 2 3 4; do curl -s http://10.0.10.130/; done      # alterna s1, s2, ...
curl -si http://10.0.10.130/ | grep X-Servidor
```

### O3: Gestión de HAProxy

Dos interfaces, ambas con control de acceso (no se expone una gestión abierta):

1. **Web**: <http://10.0.10.130:8404/stats>. Solo acepta peticiones del host de administración `10.0.10.3` (`acl` + `http-request deny`) y pide usuario `admin` y una contraseña aleatoria generada en `define` (no está en Git):

   ```bash
   python3 -c "import json;print(json.load(open('.auto-p2-state.json'))['haproxy_password'])"
   ```

   Muestra cada servidor (UP/DOWN, último chequeo, peticiones) y permite deshabilitarlo, ponerlo en mantenimiento o volver a habilitarlo (`stats admin`). Por comandos desde el host: `curl -u admin:<contraseña> "http://10.0.10.130:8404/stats;csv"`. `monitor` ya muestra esta información.

2. **Runtime API**: socket local `/run/haproxy/admin.sock` (solo root dentro de LB). La imagen no trae `socat`, así que se instala la ayuda `haproxy-api` (usa `nc -U`):

   ```bash
   haproxy-api show servers state
   haproxy-api disable server servidores_web/s2
   haproxy-api enable server servidores_web/s2
   ```

Prueba de detección de caídas: `python3 auto-p2.py stop s1`; en unos segundos la gestión marca `s1` como DOWN y no se le envían peticiones; con `start s1` vuelve a UP.

### O4: Arranque y parada de una VM

`python3 auto-p2.py start s2` / `stop s2`. El nombre se valida contra el inventario guardado (`s9`, `../c1`... se rechazan sin tocar nada). Al parar `fw` o `lb` se avisa de que se corta el tráfico entre las redes que unen. `start` y `stop` sin nombre siguen actuando sobre todo el escenario.

### O5: Cortafuegos en FW (`firewall.py`)

Se usa `ufw` (incluido en la imagen y sugerido por el enunciado). Papeles: el **host** es el puesto de administración; **C1** (y RED1) son clientes no confiables; **RED2/RED3** son la zona interna.

| Regla | Justificación |
| --- | --- |
| Por defecto `deny incoming`, `deny routed`, `allow outgoing` | Todo lo no permitido expresamente se descarta |
| Respuestas de conexiones establecidas e ICMP (ping) permitidos | Reglas base de ufw: mantienen la conectividad IP exigida en RQ5 |
| SSH a FW solo desde `10.0.10.3` | Administración del cortafuegos sin abrirlo a los clientes |
| Host `10.0.10.3` → cualquier destino | El administrador necesita llegar a todo (monitor, SSH, gestión de HAProxy) |
| RED1 → `10.0.10.130:80/tcp` | Los clientes solo usan el servicio web a través del balanceador |

Consecuencias: C1 puede hacer ping a todos y usar `http://10.0.10.130`, pero **no** puede abrir conexiones directas a los servidores (`curl http://10.0.10.66` falla), ni a la gestión de HAProxy, ni por SSH a la zona interna. El tráfico LB↔servidores no atraviesa FW. Los paquetes bloqueados se registran con el prefijo `[UFW BLOCK]` (`dmesg` en FW), lo que distingue un bloqueo de un servidor caído. La política queda en `/etc/ufw` y `ufw.service` la carga en cada arranque.

```bash
# en FW
ufw status verbose
dmesg | grep 'UFW BLOCK'
```

## Matriz de requisitos

| Req. | Dónde | Evidencia |
| --- | --- | --- |
| RQ1 | `auto-p2.py` (`BASE`, `TEMPLATE`): solo comprueba que existen | Sin copias ni descargas en el código |
| RQ2 | `define`, `start`, `stop`, `undefine` en `auto-p2.py` | Pruebas con mocks y ciclo real |
| RQ3 | `read_config()` | `test_json_limites` |
| RQ4 | `VM._cloud_init()` | ISOs NoCloud, `cloud-init status`, `hostname` |
| RQ5 | `specifications()` + rutas | Matriz de ping |
| RQ6 | `qemu-img create -b ... -F qcow2` en `VM.define_vm()` | `qemu-img info` |
| RQ7 | Parámetros solo por CLI/JSON | Sin `input()` |
| RQ8 | `logging` con `INFO`/`DEBUG` según `debug` | `test_cli_aplica_realmente_nivel_info_y_debug` |
| RQ9 | `lib_vm.VM` (`define_vm`, `start_vm`, `show_console_vm`, `stop_vm`, `undefine_vm`) y `NET`/`Red` (`create_net`, `destroy_net`) | API importable |
| RQ10 | `ovs-vsctl add-br/del-br` en `NET` | `ovs-vsctl show` |
| O1-O5 | `auto-p2.py`, `services.py`, `monitor.py`, `firewall.py` | `tests/test_opcionales.py`, `tests/validacion_real.sh` |

## Validación

```bash
python3 -m unittest discover -s tests -v       # 45 pruebas, sin VMs ni sudo
bash tests/validacion_real.sh --caidas         # escenario real arrancado
bash tests/validacion_real.sh --reinicio       # además, stop/start completo
```

Las pruebas unitarias usan mocks: no sustituyen la prueba real. `validacion_real.sh` comprueba en el escenario arrancado recursos del host, `cloud-init`, hostnames, rutas, `ip_forward`, matriz de ping, Apache, reparto de HAProxy, gestión (401 sin contraseña, 200 con ella, N servidores UP), Runtime API, reglas del cortafuegos, `monitor`, caída/recuperación de `s1` y persistencia tras `stop`/`start`. Usa `sshpass` (usuario `root`, contraseña `cdps` de la imagen) para las comprobaciones internas; si no está, las omite e indica cómo hacerlas en la consola.

### Pruebas realizadas

Probado con la imagen base corregida del 25/11 y N = 1, 2, 3 y 5: `define`, `start`, `validacion_real.sh` y `undefine`. No hubo acceso al laboratorio, así que se usó un Linux con libvirt y Open vSwitch pero sin KVM (dominio `qemu`, mucho más lento).

| N | Resultado | Reparto de HAProxy | Con `s1` parado |
| --- | --- | --- | --- |
| 1 | todo correcto | s1:4 | - |
| 2 (con cortafuegos) | todo correcto | s1:4 s2:4 | s2:8 |
| 3 | todo correcto | s1:4 s2:4 s3:4 | s2:6 s3:6 |
| 5 | todo correcto salvo la prueba de persistencia, por un fallo del propio script de pruebas (ya corregido) | 4 cada uno | 5 cada uno |

En todos los casos `undefine` dejó el directorio y el host como estaban y la imagen base sin cambios. Problemas encontrados y resueltos durante las pruebas:

- Una VM que aún está arrancando puede ignorar `virsh shutdown`. Por eso la petición se repite cada 15 s, hasta 300 s, sin forzar nunca con `destroy`.
- La plantilla publicada en idefix no trae el CD-ROM de cloud-init; `lib_vm.py` lo añade si falta.

Para repetirlo en el laboratorio:

```bash
/lab/cnvr/bin/prepare-vnx-debian
cd ~ && unzip <ruta>/CDPS-PC1.zip && cd CDPS-PC1
cp /lab/cdps/pc1/cdps-vm-base-pc1.qcow2 .
python3 auto-p2.py define && python3 auto-p2.py start
bash tests/validacion_real.sh --caidas --reinicio
python3 auto-p2.py undefine
```
