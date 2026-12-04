# Comandos de demostración

Versión corta de [GUIA.md](GUIA.md): solo los comandos para enseñar cada requisito. Todo se ejecuta en el host, en el directorio del proyecto. `vmssh` entra en la VM, ejecuta lo que va entre comillas y vuelve (usuario `root`, contraseña `cdps`).

| VM | IP | VM | IP |
| --- | --- | --- | --- |
| c1 | 10.0.10.2 | s1 | 10.0.10.66 |
| fw | 10.0.10.1 / .129 | s2 | 10.0.10.67 |
| lb | 10.0.10.130 / .65 | s3..s5 | .68 .. .70 |

## Preparación

```bash
/lab/cnvr/bin/prepare-vnx-debian
cp /lab/cdps/pc1/cdps-vm-base-pc1.qcow2 .
alias vmssh='ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null'
```

```bash
python3 auto-p2.py define
python3 auto-p2.py start        # esperar 1-2 min a cloud-init
```

En otra terminal, abierta durante toda la demo:

```bash
watch -n 3 python3 auto-p2.py monitor
```

## RQ1 · imagen y plantilla ya en el directorio

```bash
ls                                                    # base y plantilla están antes de define
grep -nE 'shutil.copy|"cp"|wget' auto-p2.py lib_vm.py # nada: el script no copia ni descarga
```

## RQ2 · define / start / stop / undefine

```bash
sudo virsh list --all              # 8 VMs (apagadas tras define, en ejecución tras start)
ls *.qcow2 *.xml *-cdata.iso       # disco, XML e ISO de cada VM
```

Persistencia con `stop` / `start`:

```bash
vmssh root@10.0.10.66 'echo hola > /root/prueba.txt; sync'
python3 auto-p2.py stop
sudo virsh list --all              # todas "apagado", siguen definidas
python3 auto-p2.py start           # esperar 1 min
vmssh root@10.0.10.66 'cat /root/prueba.txt'      # hola
```

`undefine`, al final del todo (ver abajo).

## RQ3 · auto-p2.json

```bash
echo '{"num_servers": 6}' > auto-p2.json && python3 auto-p2.py define     # error: entero de 1 a 5
echo '{"num_servers": "3"}' > auto-p2.json && python3 auto-p2.py define   # error: es texto
echo '{roto' > auto-p2.json && python3 auto-p2.py define                  # error: JSON no válido
git checkout auto-p2.json && cat auto-p2.json                             # restaurar
```

Fuera de git (carpeta del ZIP), para restaurar:

```bash
printf '{\n  "num_servers": 5,\n  "debug": false\n}\n' > auto-p2.json
```

## RQ4 · cloud-init

```bash
cat .cloud-init/s1/meta-data .cloud-init/s1/network-config   # nombre, IP y ruta de s1
cat .cloud-init/s1/user-data                                 # ficheros y comandos de s1
sudo virsh dumpxml s1 | grep -A3 cdrom                       # la ISO conectada como CD-ROM
vmssh root@10.0.10.66 'hostname; cloud-init status; ip -4 addr; ip route'
# s1 · status: done · 10.0.10.66/26 · default via 10.0.10.65
```

## RQ5 · todas las VMs se comunican

```bash
for ip in 10.0.10.2 10.0.10.1 10.0.10.129 10.0.10.130 10.0.10.65 10.0.10.66 10.0.10.67 10.0.10.68 10.0.10.69 10.0.10.70; do
  ping -c1 -W1 $ip >/dev/null && echo "$ip ok" || echo "$ip FALLA"; done
```

```bash
vmssh root@10.0.10.2 'ping -c2 10.0.10.70'                  # C1 → s5: ttl=62 (2 routers)
vmssh root@10.0.10.1 'sysctl net.ipv4.ip_forward; ip route'   # FW: = 1, 10.0.10.64/26 via 10.0.10.130
vmssh root@10.0.10.130 'sysctl net.ipv4.ip_forward; ip route' # LB: = 1, default via 10.0.10.129
ip route | grep 10.0.10                                     # host: RED2 y RED3 via 10.0.10.1
```

## RQ6 · discos de diferencias

```bash
qemu-img info -U s1.qcow2 | grep backing     # backing file: .../cdps-vm-base-pc1.qcow2
ls -lh *.qcow2                               # la base pesa GB; los de las VMs, poco
```

## RQ7 · no interactivo

```bash
python3 auto-p2.py --help
python3 auto-p2.py borrar          # invalid choice
python3 auto-p2.py undefine s1     # el nombre de VM solo vale con start/stop
grep -n "input(" *.py              # nada: el script nunca pregunta
```

## RQ8 · logging

```bash
sed -i 's/"debug": false/"debug": true/' auto-p2.json
python3 auto-p2.py stop s2         # líneas DEBUG: Ejecutando: sudo virsh shutdown s2 ...
python3 auto-p2.py start s2
sed -i 's/"debug": true/"debug": false/' auto-p2.json
```

## RQ9 · lib_vm.py con VM y Red

```bash
grep -n "^class \|    def [a-z]\|^Red" lib_vm.py
```

VM: `define_vm`, `start_vm`, `show_console_vm`, `stop_vm`, `undefine_vm`. Red (`NET`): `create_net`, `destroy_net`.

## RQ10 · bridges OVS

```bash
sudo ovs-vsctl list-br                              # RED1 RED2 RED3
sudo ovs-vsctl show                                 # un puerto vnetX por interfaz de VM
sudo virsh dumpxml lb | grep -A4 "<interface"       # LB en RED2 y RED3, tipo openvswitch
```

## O1 · monitor

```bash
python3 auto-p2.py monitor         # bridges, estado, ping, HTTP y servidores en HAProxy
```

## O2 · Apache y HAProxy

```bash
curl -s http://10.0.10.66/                                                           # página de s1
for i in $(seq 10); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done  # reparto por turnos
curl -si http://10.0.10.130/ | grep -i x-servidor                                    # quién contestó
vmssh root@10.0.10.66 'systemctl is-enabled apache2; systemctl is-active apache2'    # enabled · active
vmssh root@10.0.10.130 'grep "server s" /etc/haproxy/haproxy.cfg'                    # N servidores
```

## O3 · gestión de HAProxy

```bash
PASS=$(python3 -c "import json;print(json.load(open('.auto-p2-state.json'))['haproxy_password'])"); echo $PASS
curl -s -o /dev/null -w '%{http_code}\n' http://10.0.10.130:8404/stats              # 401 sin contraseña
curl -s -u admin:$PASS "http://10.0.10.130:8404/stats;csv" | cut -d, -f1,2,18 | grep servidores   # UP
firefox http://10.0.10.130:8404/stats &                                             # usuario admin, $PASS
```

Runtime API dentro de LB:

```bash
vmssh root@10.0.10.130 'haproxy-api show servers state'
vmssh root@10.0.10.130 'haproxy-api disable server servidores_web/s2'
for i in $(seq 8); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done  # sin s2
vmssh root@10.0.10.130 'haproxy-api enable server servidores_web/s2'
```

## O4 · start / stop de una VM

```bash
python3 auto-p2.py stop s1         # monitor: s1 shut off, DOWN en HAProxy
for i in $(seq 8); do curl -s http://10.0.10.130/ | grep -o 'Servidor s[0-9]'; done  # sin s1
python3 auto-p2.py start s1        # en ~1 min vuelve a UP
python3 auto-p2.py start s9        # ERROR: VM desconocida
python3 auto-p2.py stop lb         # aviso de router; la web deja de responder
python3 auto-p2.py start lb
```

## O5 · cortafuegos en FW

```bash
vmssh root@10.0.10.1 'ufw status verbose'                                            # active + 3 reglas
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.130/ | grep -o "Servidor s[0-9]"'  # C1 → LB:80 permitido
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.66/ || echo BLOQUEADO'             # C1 → s1 bloqueado
vmssh root@10.0.10.2 'curl -s -m 3 http://10.0.10.130:8404/stats || echo BLOQUEADO'  # C1 → gestión bloqueado
vmssh root@10.0.10.2 'ping -c2 10.0.10.66'                                           # ping permitido
vmssh root@10.0.10.1 'dmesg | grep "UFW BLOCK" | tail -3'                            # bloqueos registrados
curl -s http://10.0.10.66/ | head -1                                                 # el host sí llega
```

## Final · undefine

```bash
python3 auto-p2.py undefine
sudo virsh list --all; sudo ovs-vsctl list-br; ip route | grep 10.0.10   # nada
ls                                 # solo código, plantilla e imagen base
```
