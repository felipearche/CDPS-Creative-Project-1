#!/usr/bin/env bash
# Batería de pruebas REALES del escenario (no usa mocks). Se ejecuta en el host,
# en el directorio de trabajo, después de 'python3 auto-p2.py define' y 'start':
#
#   bash tests/validacion_real.sh              # comprobaciones con el escenario arrancado
#   bash tests/validacion_real.sh --caidas     # además: parar/arrancar s1 y ver HAProxy
#   bash tests/validacion_real.sh --reinicio   # además: stop/start completo y persistencia
#
# Las comprobaciones dentro de las VMs usan SSH como root (contraseña 'cdps' de la
# imagen) mediante sshpass; si sshpass no está instalado se omiten (SKIP) y se
# indican los comandos para hacerlas a mano desde la consola.
set -u

ESPERA=${ESPERA:-900}          # segundos máximos esperando a cloud-init
PASS=0; FAIL=0; SKIP=0
ok()   { PASS=$((PASS+1)); echo "  [OK]   $*"; }
mal()  { FAIL=$((FAIL+1)); echo "  [FALLO] $*"; }
omit() { SKIP=$((SKIP+1)); echo "  [SKIP] $*"; }
check() { local desc=$1; shift; if "$@" >/dev/null 2>&1; then ok "$desc"; else mal "$desc"; fi; }
titulo() { echo; echo "== $*"; }

[ -f .auto-p2-state.json ] || { echo "Ejecuta antes 'python3 auto-p2.py define' y 'start'"; exit 2; }
estado() { python3 -c "import json;print(json.load(open('.auto-p2-state.json'))$1)"; }
N=$(( $(estado "['vms'].__len__()") - 3 ))
PASSWD=$(estado ".get('haproxy_password','')")
SERVERS=$(seq 1 "$N" | sed 's/^/s/' | tr '\n' ' ')
declare -A IP=([c1]=10.0.10.2 [fw]=10.0.10.1 [lb]=10.0.10.130)
for i in $(seq 1 "$N"); do IP[s$i]=10.0.10.$((65+i)); done
VMS="c1 fw lb $SERVERS"
LB=10.0.10.130

SSH=""
if command -v sshpass >/dev/null; then
  SSH="sshpass -p cdps ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5"
fi
en() { local vm=$1; shift; $SSH "root@${IP[$vm]}" "$@"; }   # ejecutar dentro de una VM

esperar() {  # esperar <segundos> <comando...>
  local fin=$((SECONDS + $1)); shift
  until "$@" >/dev/null 2>&1; do [ $SECONDS -ge $fin ] && return 1; sleep 3; done
}

reparto() {  # imprime los servidores que contestan a 4*N peticiones al balanceador
  for _ in $(seq 1 $((4 * N))); do
    curl -s -m 3 "http://$LB/" | grep -o 'Servidor s[0-9]'
  done | awk '{print $2}' | sort | uniq -c | awk '{printf "%s:%s ", $2, $1}'
}

backends() {  # nombre,estado de cada servidor según la página de gestión
  curl -s -m 3 -u "admin:$PASSWD" "http://$LB:8404/stats;csv" \
    | awk -F, '$1=="servidores_web" && $2!="BACKEND" {print $2","$18}'
}

export LB PASSWD N SSH
export -f backends reparto

titulo "Escenario con $N servidor(es)"
check "auto-p2.json válido para el escenario" python3 -c "import json;assert json.load(open('auto-p2.json'))['num_servers']==$N"

titulo "Recursos del host (RQ1, RQ6, RQ10)"
check "imagen base presente" test -f cdps-vm-base-pc1.qcow2
check "plantilla presente" test -f plantilla-vm-pc1.xml
for br in RED1 RED2 RED3; do check "bridge OVS $br" sudo ovs-vsctl br-exists $br; done
check "host con 10.0.10.3/26 en RED1" bash -c "ip -4 addr show dev RED1 | grep -q 10.0.10.3/26"
for vm in $VMS; do
  check "$vm.qcow2 es diferencial sobre la imagen base" \
    bash -c "qemu-img info -U $vm.qcow2 | grep -q 'backing file: .*cdps-vm-base-pc1.qcow2'"
  check "$vm arrancada en libvirt" bash -c "sudo virsh domstate $vm | grep -q -E 'running|ejecut'"
done

titulo "Arranque y cloud-init (RQ4)"
for vm in $VMS; do
  if esperar "$ESPERA" ping -c1 -W1 "${IP[$vm]}"; then ok "ping host -> $vm (${IP[$vm]})"; else mal "ping host -> $vm"; fi
done
if [ -n "$SSH" ]; then
  for vm in $VMS; do
    esperar 120 en "$vm" true
    st=$(en "$vm" "cloud-init status --wait >/dev/null; cloud-init status" 2>/dev/null)
    case "$st" in *done*) ok "$vm: cloud-init $st";; *) mal "$vm: cloud-init '$st'";; esac
    check "$vm: hostname = $vm" bash -c "[ \"\$($SSH root@${IP[$vm]} hostname)\" = $vm ]"
  done
  check "/etc/network/interfaces no existe (imagen corregida)" bash -c "! $SSH root@${IP[c1]} test -e /etc/network/interfaces"
  for vm in fw lb; do check "$vm: ip_forward=1" bash -c "[ \"\$($SSH root@${IP[$vm]} sysctl -n net.ipv4.ip_forward)\" = 1 ]"; done
  check "c1: ruta por defecto vía FW" bash -c "$SSH root@${IP[c1]} ip route | grep -q 'default via 10.0.10.1'"
  check "fw: ruta a RED3 vía LB" bash -c "$SSH root@${IP[fw]} ip route | grep -q '10.0.10.64/26 via 10.0.10.130'"
  check "lb: ruta por defecto vía FW" bash -c "$SSH root@${IP[lb]} ip route | grep -q 'default via 10.0.10.129'"
else
  omit "sin sshpass: en cada consola ejecutar 'cloud-init status', 'hostname', 'ip route'"
fi

titulo "Conectividad IP entre todos los sistemas (RQ5)"
if [ -n "$SSH" ]; then
  for src in $VMS; do
    fallos=""
    for dst in $VMS; do
      [ "$src" = "$dst" ] && continue
      en "$src" ping -c1 -W2 "${IP[$dst]}" >/dev/null 2>&1 || fallos="$fallos $dst"
    done
    en "$src" ping -c1 -W2 10.0.10.3 >/dev/null 2>&1 || fallos="$fallos host"
    [ -z "$fallos" ] && ok "$src hace ping a todos (y al host)" || mal "$src no llega a:$fallos"
  done
else
  omit "sin sshpass: matriz de ping desde las VMs"
fi

titulo "Apache en S1..S$N y balanceo HAProxy (opcional O2)"
for s in $SERVERS; do
  check "Apache de $s responde con su nombre" bash -c "curl -s -m 3 http://${IP[$s]}/ | grep -q 'Servidor $s'"
done
r=$(reparto); echo "  reparto de $((4*N)) peticiones: $r"
for s in $SERVERS; do case " $r" in *" $s:"*) ok "HAProxy envía peticiones a $s";; *) mal "HAProxy no envía a $s";; esac; done
check "cabecera X-Servidor presente" bash -c "curl -s -m 3 -i http://$LB/ | grep -qi '^X-Servidor: s'"
if [ -n "$SSH" ]; then
  for s in $SERVERS; do check "$s: apache2 habilitado en systemd" en "$s" systemctl is-enabled apache2; done
  check "lb: haproxy habilitado en systemd" en lb systemctl is-enabled haproxy
fi

titulo "Gestión de HAProxy (opcional O3)"
check "página de gestión sin contraseña -> 401" bash -c "[ \"\$(curl -s -m 3 -o /dev/null -w '%{http_code}' http://$LB:8404/stats)\" = 401 ]"
check "página de gestión con contraseña -> 200" bash -c "[ \"\$(curl -s -m 3 -o /dev/null -w '%{http_code}' -u admin:$PASSWD http://$LB:8404/stats)\" = 200 ]"
echo "  backends: $(backends | tr '\n' ' ')"
check "la gestión lista exactamente $N servidores UP" bash -c "[ \"\$(backends | grep -c ',UP')\" = $N ]"
if [ -n "$SSH" ]; then
  check "Runtime API (haproxy-api) dentro de LB" bash -c "$SSH root@${IP[lb]} haproxy-api show servers state | grep -q servidores_web"
  check "C1 no accede a la gestión (puerto 8404)" bash -c "[ \"\$($SSH root@${IP[c1]} curl -s -m 4 -o /dev/null -w '%{http_code}' -u admin:$PASSWD http://$LB:8404/stats)\" != 200 ]"
fi

titulo "Firewall en FW (opcional O5)"
if [ ! -f firewall.py ]; then
  omit "firewall.py no está en esta versión"
elif [ -n "$SSH" ]; then
  check "ufw activo en FW" bash -c "$SSH root@${IP[fw]} ufw status | grep -q 'Status: active'"
  check "ufw.service habilitado (persistente)" en fw systemctl is-enabled ufw
  check "C1 -> LB:80 permitido" bash -c "$SSH root@${IP[c1]} curl -s -m 4 http://$LB/ | grep -q Servidor"
  check "C1 -> s1:80 BLOQUEADO (debe usar el balanceador)" bash -c "! $SSH root@${IP[c1]} curl -s -m 4 http://${IP[s1]}/"
  check "C1 -> s1 ping permitido" en c1 ping -c1 -W2 "${IP[s1]}"
  check "C1 -> SSH a s1 BLOQUEADO" bash -c "! $SSH root@${IP[c1]} timeout 5 bash -c '</dev/tcp/${IP[s1]}/22'"
  check "FW registra el bloqueo ([UFW BLOCK])" bash -c "$SSH root@${IP[fw]} dmesg | grep -q 'UFW BLOCK.*DST=${IP[s1]}'"
  check "host -> SSH a fw permitido" en fw true
else
  omit "sin sshpass: en C1 'curl -m4 http://10.0.10.130' (OK) y 'curl -m4 http://10.0.10.66' (bloqueado); en FW 'ufw status verbose'"
fi

titulo "Monitor (opcional O1)"
python3 auto-p2.py monitor | sed 's/^/  | /'
check "monitor termina sin error" python3 auto-p2.py monitor

if [ "${1:-}" = "--caidas" ] || [ "${2:-}" = "--caidas" ]; then
  titulo "Caída y recuperación de un servidor (opcional O4 + O3)"
  if [ "$N" -lt 2 ]; then omit "hace falta más de un servidor"; else
    check "stop s1 (una sola VM)" python3 auto-p2.py stop s1
    check "s1 apagada y el resto sigue" bash -c "sudo virsh domstate s1 | grep -q -E 'shut|apag' && sudo virsh domstate s2 | grep -q -E 'running|ejecut'"
    if esperar 30 bash -c "backends | grep -q -E '^s1,(DOWN|MAINT)'"; then ok "HAProxy marca s1 DOWN"; else mal "HAProxy no marca s1 DOWN"; fi
    r=$(reparto); echo "  reparto con s1 caído: $r"
    case " $r" in *" s1:"*) mal "se siguen enviando peticiones a s1";; *) ok "no se envían peticiones a s1";; esac
    check "start s1 (una sola VM)" python3 auto-p2.py start s1
    if esperar "$ESPERA" bash -c "backends | grep -q '^s1,UP'"; then ok "s1 vuelve a UP"; else mal "s1 no vuelve a UP"; fi
  fi
fi

if [ "${1:-}" = "--reinicio" ] || [ "${2:-}" = "--reinicio" ]; then
  titulo "stop/start completo y persistencia (RQ2)"
  if [ -n "$SSH" ]; then esperar 300 en s1 true; en s1 "echo persistente > /root/prueba-persistencia.txt; sync"; fi
  check "stop global ordenado" python3 auto-p2.py stop
  check "todas las VMs apagadas" bash -c "! sudo virsh list --name | grep -q ."
  check "discos conservados" bash -c "for v in $VMS; do test -f \$v.qcow2 || exit 1; done"
  check "start global" python3 auto-p2.py start
  esperar "$ESPERA" bash -c "backends | grep -c ',UP' | grep -qx $N"
  check "HAProxy y los $N servidores UP tras reiniciar" bash -c "[ \"\$(backends | grep -c ',UP')\" = $N ]"
  if [ -n "$SSH" ]; then
    esperar 300 en s1 true
    check "fichero creado en s1 sigue tras stop/start" bash -c "$SSH root@${IP[s1]} cat /root/prueba-persistencia.txt | grep -q persistente"
    if [ -f firewall.py ]; then
      esperar 300 en fw true
      check "ufw sigue activo tras reiniciar FW" bash -c "$SSH root@${IP[fw]} ufw status | grep -q 'Status: active'"
      check "C1 -> s1:80 sigue bloqueado" bash -c "! $SSH root@${IP[c1]} curl -s -m 4 http://${IP[s1]}/"
    fi
    check "ruta de c1 tras reinicio" bash -c "$SSH root@${IP[c1]} ip route | grep -q 'default via 10.0.10.1'"
  fi
fi

echo
echo "RESULTADO: $PASS correctas, $FAIL fallidas, $SKIP omitidas"
[ "$FAIL" -eq 0 ]
