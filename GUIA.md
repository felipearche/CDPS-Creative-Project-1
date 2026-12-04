# Guía de puesta en marcha y demostración

Recorrido completo, en orden, para levantar el escenario desde cero y demostrar cada requisito y cada parte opcional. Todos los comandos se han probado en el laboratorio con 5 servidores. Bajo cada bloque se indica lo que debe salir y, en **Si preguntan**, dónde está en el código y cómo se explica.

Todo se ejecuta en el host, dentro del directorio del proyecto, salvo lo que se lanza con `vmssh`, que se ejecuta dentro de una VM (usuario `root`, contraseña `cdps`).

## 0. Preparación

```bash
/lab/cnvr/bin/prepare-vnx-debian
git clone https://github.com/felipearche/CDPS-Creative-Project-1.git
cd CDPS-Creative-Project-1
cp /lab/cdps/pc1/cdps-vm-base-pc1.qcow2 .
alias vmssh='ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null'
```

El alias solo vale en la terminal donde se crea: hay que repetirlo en cada pestaña nueva.

Punto de partida limpio:

```bash
ls                         # código, plantilla e imagen base
sudo virsh list --all      # vacío
sudo ovs-vsctl list-br     # vacío
ip route | grep 10.0.10    # vacío
cat auto-p2.json           # num_servers y debug
python3 -m unittest discover -s tests    # 45 pruebas, OK
```

Direcciones para tener a mano:

| VM | IP | VM | IP |
| --- | --- | --- | --- |
| c1 | 10.0.10.2 | s1 | 10.0.10.66 |
| fw | 10.0.10.1 / .129 | s2 | 10.0.10.67 |
| lb | 10.0.10.130 / .65 | s3 | 10.0.10.68 |
| host | 10.0.10.3 | s4, s5 | 10.0.10.69, .70 |

## RQ1: directorio de trabajo

```bash
ls
grep -n "BASE\|TEMPLATE" auto-p2.py | head
```

El script trabaja en el directorio actual, donde ya están la imagen y la plantilla. No copia ni descarga nada: solo comprueba que existen.

**Si preguntan:** `BASE` y `TEMPLATE` en `auto-p2.py`; `define()` lanza un error si falta alguno. La imagen base nunca se modifica, porque cada VM escribe en su propio disco de diferencias.

## RQ2: define, start, stop, undefine

### define

```bash
python3 auto-p2.py define
ls                         # <vm>.qcow2, <vm>.xml y <vm>-cdata.iso por cada VM
sudo virsh list --all      # todas en "apagado"
python3 auto-p2.py define  # ERROR: Ya existe el escenario
```

**Si preguntan:** `define()` en `auto-p2.py`. Crea los bridges, configura RED1 en el host y, para cada VM, llama a `VM.define_vm()`. Esta genera el disco, la ISO de cloud-init y el XML a partir de la plantilla, y ejecuta `sudo virsh define`, así que las VMs son persistentes. Todo lo que crea queda anotado en `.auto-p2-state.json`.

### start

```bash
python3 auto-p2.py start
sudo virsh list --all      # todas en "ejecutando"
```

Se abre una consola por VM (`xterm`/`gnome-terminal` con `sudo virsh console <vm>`), lanzada en segundo plano para que el script no se bloquee. Primero arrancan FW y LB, que son los routers.

**Si preguntan:** `start()` en `auto-p2.py`, y `VM.start_vm()` y `VM.show_console_vm()` en `lib_vm.py`. La consola se lanza con `subprocess.Popen(..., start_new_session=True)`, equivalente al `&` del enunciado.

### stop y persistencia

```bash
vmssh root@10.0.10.66 'echo hola > /root/prueba.txt; sync'
python3 auto-p2.py stop
sudo virsh list --all      # todas en "apagado"
ls *.qcow2                 # los discos siguen ahí
python3 auto-p2.py start
# esperar 1 minuto
vmssh root@10.0.10.66 'cat /root/prueba.txt'    # hola
```

**Si preguntan:** `stop()` y `shutdown_all()` en `auto-p2.py`. Usa `virsh shutdown`, un apagado ordenado por ACPI, nunca `destroy`. Si una VM ignora la petición, por ejemplo porque aún está arrancando, se repite cada 15 s hasta un máximo de 300 s. Los cambios persisten porque se escriben en el `.qcow2` de cada VM, que `stop` no borra.

## RQ3: número de servidores

```bash
echo '{"num_servers": 6}' > auto-p2.json && python3 auto-p2.py define     # error
echo '{"num_servers": "3"}' > auto-p2.json && python3 auto-p2.py define   # error
echo '{roto' > auto-p2.json && python3 auto-p2.py define                  # error
printf '{\n  "num_servers": 5,\n  "debug": false\n}\n' > auto-p2.json   # restaurar
```

**Si preguntan:** `read_config()` en `auto-p2.py`. Lee el fichero con el módulo `json` y exige un entero de 1 a 5. Se rechazan también `true` y `1.5`: se comprueba `type(x) is int`, porque con `isinstance` se colaría `True`, que en Python es un entero. Con un valor inválido no se crea nada, y se puede probar con el escenario en marcha porque el JSON se valida antes de tocar nada. Para cambiar el número de servidores de verdad, ver [Cambiar el número de servidores](#cambiar-el-número-de-servidores).

## RQ4: cloud-init (hostname y red)

En el host:

```bash
cat .cloud-init/s1/meta-data
cat .cloud-init/s1/network-config
cat .cloud-init/lb/user-data
sudo virsh dumpxml s1 | grep -A3 cdrom          # la ISO montada como CD-ROM
```

Dentro de una VM:

```bash
vmssh root@10.0.10.66 'hostname; cloud-init status; ip -4 addr; ip route'
vmssh root@10.0.10.66 'cat /var/lib/cloud/instance/user-data.txt'
```

Debe salir `s1`, `status: done`, la IP `10.0.10.66/26` y `default via 10.0.10.65` (lo que decía `network-config`), y el `user-data` que procesó cloud-init.

Hostname de todas las VMs (pide la contraseña en cada una):

```bash
for ip in 10.0.10.2 10.0.10.1 10.0.10.130 10.0.10.66 10.0.10.67 10.0.10.68 10.0.10.69 10.0.10.70; do vmssh root@$ip 'echo "$(hostname): $(cloud-init status)"'; done
```

**Si preguntan:** `VM._cloud_init()` en `lib_vm.py`. Escribe `meta-data` (identificador y hostname), `network-config` (Netplan v2 con IPs y rutas) y `user-data` (hostname, `ip_forward` en los routers y servicios), y los empaqueta con `genisoimage -volid cidata`. Si la plantilla no trae el CD-ROM, `define_vm()` lo añade. `runcmd` solo se ejecuta en el primer arranque; lo que debe persistir queda en disco o habilitado en systemd.

## RQ5: todas las VMs y conectividad IP

```bash
python3 auto-p2.py monitor                       # todas running, ping ok
for ip in 10.0.10.2 10.0.10.1 10.0.10.129 10.0.10.130 10.0.10.65 10.0.10.66 10.0.10.67 10.0.10.68 10.0.10.69 10.0.10.70; do
  ping -c1 -W1 $ip >/dev/null && echo "$ip ok" || echo "$ip FALLA"; done
vmssh root@10.0.10.2 'ping -c2 10.0.10.70'      # de C1 al último servidor
vmssh root@10.0.10.70 'ping -c2 10.0.10.2'      # y al revés
vmssh root@10.0.10.1 'sysctl net.ipv4.ip_forward; ip route'     # = 1, ruta a RED3 vía LB
vmssh root@10.0.10.130 'sysctl net.ipv4.ip_forward; ip route'   # = 1, por defecto vía FW
vmssh root@10.0.10.2 'ip route get 10.0.10.66'                  # C1 sale por FW
ip route | grep 10.0.10                                         # rutas del host hacia RED2 y RED3 vía FW
```

**Si preguntan:** `specifications()` en `auto-p2.py` describe toda la topología: interfaces, IPs y rutas de cada VM. FW y LB tienen `ip_forward=1`, escrito en `/etc/sysctl.d` para que persista. No hay NAT: todo se encamina con rutas estáticas. El host llega a RED2 y RED3 mediante rutas vía FW (`host_network()`).

## RQ6: discos de diferencias

```bash
qemu-img info -U s1.qcow2 | grep backing        # backing file: .../cdps-vm-base-pc1.qcow2
ls -lh *.qcow2                                  # los discos de las VMs ocupan poco
```

**Si preguntan:** en `VM.define_vm()` se ejecuta `qemu-img create -F qcow2 -f qcow2 -b <imagen base> <vm>.qcow2`. La base se lee y nunca se escribe. Con la VM encendida, QEMU bloquea su disco; `-U` permite leer su información sin tocarlo.

## RQ7: no interactivo

El script no pregunta nada: la orden va como argumento y el resto en `auto-p2.json`. Con un argumento incorrecto, `argparse` muestra la ayuda y termina:

```bash
python3 auto-p2.py --help
python3 auto-p2.py borrar      # error: invalid choice
```

## RQ8: logging

```bash
sed -i 's/"debug": false/"debug": true/' auto-p2.json
python3 auto-p2.py stop s2     # líneas DEBUG con cada comando ejecutado
python3 auto-p2.py start s2
sed -i 's/"debug": true/"debug": false/' auto-p2.json
```

**Si preguntan:** `initialize_logging()` en `auto-p2.py` pone el nivel `INFO` o `DEBUG` según el JSON. `ejecutar()` en `lib_vm.py` registra con `log.debug` cada comando y su salida.

## RQ9: librería con VM y Red

```bash
python3 -c "from lib_vm import VM, Red; print([m for m in dir(VM) if not m.startswith('_')]); print([m for m in dir(Red) if not m.startswith('_')])"
```

| Clase | Métodos |
| --- | --- |
| `VM` | `define_vm` (crear), `start_vm` (arrancar), `show_console_vm` (consola), `stop_vm` (parar), `undefine_vm` (liberar) |
| `Red` (`NET`) | `create_net` (crear), `destroy_net` (liberar) |

**Si preguntan:** el esqueleto oficial llama a la clase `NET` y el enunciado habla de `Red`; por eso `Red = NET`. Los comandos se ejecutan con `subprocess.run` sin `shell=True`, pasando una lista de argumentos, y el XML se modifica con `xml.etree.ElementTree`.

## RQ10: bridges con ovs-vsctl

```bash
sudo ovs-vsctl list-br         # RED1 RED2 RED3
sudo ovs-vsctl show            # con las VMs arrancadas, un puerto vnetX por interfaz
ip addr show RED1              # el host tiene 10.0.10.3/26 en RED1
sudo virsh dumpxml lb | grep -A4 "<interface"   # LB conectada a RED2 y RED3
```

**Si preguntan:** `NET.create_net()` ejecuta `ovs-vsctl add-br` y `destroy_net()` ejecuta `ovs-vsctl del-br`. Las interfaces de las VMs se conectan a los bridges desde el XML (`<interface type='bridge'>` con `<virtualport type='openvswitch'/>`).

## O1: monitor

```bash
python3 auto-p2.py monitor
watch -n 3 python3 auto-p2.py monitor           # en otra terminal, para el resto de la demo
```

Muestra los bridges, el estado de cada VM (`virsh domstate`), si responde a ping, el código HTTP de LB y servidores, y el estado de cada servidor en HAProxy.

**Si preguntan:** `monitor.py`. Solo consulta, nunca modifica, y cada comprobación tiene un tiempo límite para que `watch` no se cuelgue.

## O2: Apache y HAProxy automáticos

```bash
curl -s http://10.0.10.66/                                          # página de s1, directa
for i in $(seq 10); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done   # reparto por turnos
curl -si http://10.0.10.130/ | grep -i x-servidor                   # quién contestó
vmssh root@10.0.10.66 'systemctl is-enabled apache2; systemctl is-active apache2'
vmssh root@10.0.10.130 'systemctl is-active haproxy; haproxy -c -f /etc/haproxy/haproxy.cfg'
vmssh root@10.0.10.130 'grep "server s" /etc/haproxy/haproxy.cfg'  # exactamente N servidores
```

**Si preguntan:** `services.py`. La imagen ya trae Apache y HAProxy, pero sin arrancar. Por cloud-init se escribe la página de cada servidor y el `haproxy.cfg`, y se ejecuta `systemctl enable --now`. Por eso arrancan solos también tras `stop`/`start`. El reparto es `roundrobin`, y cada servidor se comprueba con `GET /` cada 2 s: 2 fallos lo marcan DOWN y 2 éxitos UP.

## O3: gestión de HAProxy

```bash
PASS=$(python3 -c "import json;print(json.load(open('.auto-p2-state.json'))['haproxy_password'])"); echo $PASS
curl -s -o /dev/null -w '%{http_code}\n' http://10.0.10.130:8404/stats              # 401
curl -s -u admin:$PASS "http://10.0.10.130:8404/stats;csv" | cut -d, -f1,2,18 | grep servidores   # todos UP
```

En el navegador del host: <http://10.0.10.130:8404/stats>, usuario `admin` y la contraseña de `$PASS`. Desde ahí se puede poner un servidor en mantenimiento y comprobar que deja de recibir peticiones.

Runtime API, por socket dentro de LB:

```bash
vmssh root@10.0.10.130 'haproxy-api show servers state'
vmssh root@10.0.10.130 'haproxy-api disable server servidores_web/s2'
for i in $(seq 8); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done   # sin s2
vmssh root@10.0.10.130 'haproxy-api enable server servidores_web/s2'
```

**Si preguntan:** la sección `listen gestion` de `config_haproxy()`. Tiene tres capas de protección:

1. Solo acepta peticiones del host `10.0.10.3` (`acl` + `http-request deny`).
2. Pide usuario y contraseña. La contraseña es aleatoria, se genera en `define` con `secrets` y se guarda en `.auto-p2-state.json` con permisos `0600`, nunca en Git.
3. Desde C1 ni siquiera se llega a la página, porque el cortafuegos lo impide.

El socket de la Runtime API solo lo puede usar root dentro de LB. La imagen no trae `socat`, así que `haproxy-api` usa `nc -U`.

## O4: arrancar y parar una VM

```bash
python3 auto-p2.py stop s1        # en el monitor: s1 shut off y DOWN en HAProxy
for i in $(seq 8); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done   # sin s1
python3 auto-p2.py start s1       # en un minuto vuelve a UP
python3 auto-p2.py start s9       # ERROR: VM desconocida
python3 auto-p2.py stop lb        # aviso: es un router; la web deja de responder
python3 auto-p2.py start lb
```

**Si preguntan:** `select_vms()` en `auto-p2.py` comprueba que el nombre pertenece al escenario guardado; así no se puede actuar sobre VMs ajenas. Sin nombre, `start` y `stop` actúan sobre todo el escenario.

## O5: cortafuegos en FW

```bash
vmssh root@10.0.10.1 'ufw status verbose'
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.130/ | grep -o "Servidor s[0-9]"'           # permitido
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.66/ || echo BLOQUEADO'                      # bloqueado
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.130:8404/stats || echo BLOQUEADO'           # bloqueado
vmssh root@10.0.10.2 'ping -c2 10.0.10.66'                                                    # permitido
vmssh root@10.0.10.1 'dmesg | grep "UFW BLOCK" | tail -3'                                     # bloqueos registrados
curl -s http://10.0.10.66/ | head -1                                                          # el host sí puede
```

Tras un `stop`/`start` completo, `ufw status` sigue en `active`.

**Si preguntan:** `firewall.py`. Política:

1. Por defecto se descarta lo que entra en FW y lo que FW encamina (`deny incoming`, `deny routed`).
2. ufw deja pasar siempre las respuestas y el ping, así se mantiene la conectividad IP de RQ5.
3. El host administrador puede ir a todas partes, y es el único que entra por SSH a FW.
4. C1 y el resto de RED1 solo pueden usar el puerto 80 de LB: no llegan directamente a los servidores ni a la gestión de HAProxy.

El tráfico entre LB y los servidores no pasa por FW. Los bloqueos quedan en el log del núcleo como `[UFW BLOCK]`, lo que permite distinguir un bloqueo de un servidor caído. La política se guarda en `/etc/ufw` y `ufw.service` la carga en cada arranque.

## Final: undefine (RQ2)

Se deja para el final, porque borra el escenario.

```bash
python3 auto-p2.py undefine
ls -a                      # solo el código, la plantilla y la imagen base
sudo virsh list --all      # vacío
sudo ovs-vsctl list-br     # vacío
ip route | grep 10.0.10    # vacío
```

**Si preguntan:** `undefine()` en `auto-p2.py`. Apaga, ejecuta `virsh undefine` y borra solo lo que aparece en `.auto-p2-state.json`: discos, XML e ISOs de las VMs, y los bridges, la IP y las rutas del host que creó el script. Si algo ya existía antes, no lo toca.

## Cambiar el número de servidores

Si piden probar con otro número de servidores, se libera el escenario, se cambia el JSON y se vuelve a crear:

```bash
python3 auto-p2.py undefine
sed -i 's/"num_servers": [0-9]/"num_servers": 2/' auto-p2.json
python3 auto-p2.py define && python3 auto-p2.py start
python3 auto-p2.py monitor     # solo s1 y s2, y HAProxy con 2 servidores
```

## Comprobación rápida

| Qué piden | Comando |
| --- | --- |
| VMs creadas y su estado | `sudo virsh list --all` |
| Bridges | `sudo ovs-vsctl list-br` / `sudo ovs-vsctl show` |
| Disco de diferencias | `qemu-img info -U s1.qcow2` |
| Hostname y cloud-init | `vmssh root@10.0.10.66 'hostname; cloud-init status'` |
| IPs y rutas de una VM | `vmssh root@10.0.10.1 'ip -4 addr; ip route'` |
| Reenvío IP | `vmssh root@10.0.10.1 'sysctl net.ipv4.ip_forward'` |
| Conectividad | `ping` desde el host o `vmssh root@10.0.10.2 'ping -c2 10.0.10.66'` |
| Persistencia | crear fichero, `stop`, `start`, `cat` del fichero |
| Trazas | `"debug": true` en `auto-p2.json` |
| Estado general | `python3 auto-p2.py monitor` |
| Balanceo | bucle de `curl -s http://10.0.10.130/` |
| Gestión de HAProxy | `http://10.0.10.130:8404/stats` o `haproxy-api show servers state` |
| Caída de un servidor | `stop s1` y `monitor` |
| Cortafuegos | `ufw status verbose` en FW y `curl` desde C1 |
| Limpieza | `undefine`, `ls -a`, `virsh list --all`, `ovs-vsctl list-br` |

## Preguntas generales frecuentes

- **¿Por qué `virsh define` y no `virsh create`?** `define` crea VMs persistentes, que sobreviven a apagados; `create` crea VMs temporales que desaparecen al pararlas.
- **¿Qué pasa si `define` falla a medias?** Se ejecuta `undefine` para deshacer lo creado. Si tampoco se puede, se conserva `.auto-p2-state.json` para reintentar la limpieza.
- **¿Por qué hay un servicio `cdps-netplan-apply`?** La imagen no siempre instala al arrancar las rutas que genera Netplan; el servicio vuelve a aplicar Netplan en cada arranque.
- **¿Qué guarda `.auto-p2-state.json`?** Las VMs, los bridges, la IP y las rutas del host que creó el script, y la contraseña de gestión de HAProxy. Así `stop`, `undefine` y `monitor` funcionan aunque cambie o se rompa `auto-p2.json`, y `undefine` borra solo lo propio.
- **¿Cómo se ha probado?** Con 45 pruebas automáticas (`tests/`) que simulan `virsh` y `ovs-vsctl`, y con `tests/validacion_real.sh` sobre el escenario arrancado.
