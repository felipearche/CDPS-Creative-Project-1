"""Servicios opcionales que configura cloud-init: Apache en S1..Sn y HAProxy en LB.

La imagen base ya trae apache2 y haproxy instalados pero sin arrancar. Este
módulo solo genera ficheros de configuración y los comandos para habilitarlos
con systemd ('enable --now'): así arrancan en el primer arranque y en todos
los siguientes, aunque cloud-init ya no vuelva a ejecutar runcmd.

Gestión de HAProxy (dos vías):
  * Web: página de estadísticas en http://10.0.10.130:8404/stats, solo desde el
    host de administración (10.0.10.3) y con usuario/contraseña. La contraseña
    se genera al hacer 'define' y se guarda en .auto-p2-state.json (no en Git).
  * Comandos: Runtime API por el socket local /run/haproxy/admin.sock, que solo
    puede usar root dentro de LB. El script 'haproxy-api' lo facilita.
"""

import base64
import csv
import io
import urllib.error
import urllib.request


LB_IP = "10.0.10.130"            # Interfaz de LB en RED2: frontal HTTP
ADMIN_HOST = "10.0.10.3"         # Host de administración (en RED1)
STATS_PORT = 8404
STATS_USER = "admin"
BACKEND = "servidores_web"


def server_ip(number):
    """IP de sN en RED3: s1 -> 10.0.10.66 ... s5 -> 10.0.10.70."""
    return f"10.0.10.{65 + number}"


def pagina_servidor(name, ip):
    """Página que identifica al servidor, para ver el reparto de HAProxy."""
    return (
        "<!DOCTYPE html>\n"
        f"<html><head><title>{name}</title></head>\n"
        f"<body><h1>Servidor {name}</h1><p>IP {ip} - CDPS PC1</p></body></html>\n"
    )


def config_haproxy(num_servers, password):
    """haproxy.cfg con frontal en :80, N backends y gestión protegida."""
    servers = "\n".join(
        f"    server s{n} {server_ip(n)}:80 check" for n in range(1, num_servers + 1)
    )
    return f"""# Generado por auto-p2.py (CDPS PC1)
global
    log /dev/log local0
    chroot /var/lib/haproxy
    # Runtime API: socket local, solo root/grupo haproxy dentro de LB.
    stats socket /run/haproxy/admin.sock mode 660 level admin
    stats timeout 30s
    user haproxy
    group haproxy
    daemon

defaults
    log global
    mode http
    option httplog
    option dontlognull
    timeout connect 5s
    timeout client 30s
    timeout server 30s

# Servicio web balanceado que usan los clientes (C1 y host).
frontend web
    bind *:80
    default_backend {BACKEND}

backend {BACKEND}
    balance roundrobin
    # Comprobación HTTP cada 2 s: 2 fallos -> DOWN, 2 éxitos -> UP.
    option httpchk GET /
    default-server inter 2s fall 2 rise 2
    # Cabecera para ver qué servidor ha contestado (curl -i).
    http-response set-header X-Servidor %s
{servers}

# Interfaz web de gestión: solo el host de administración y con contraseña.
listen gestion
    bind *:{STATS_PORT}
    acl host_admin src {ADMIN_HOST}
    http-request deny unless host_admin
    stats enable
    stats uri /stats
    stats refresh 5s
    stats realm Gestion\\ HAProxy\\ CDPS
    stats auth {STATS_USER}:{password}
    stats admin if host_admin
"""


# Ayuda para la Runtime API dentro de LB (la imagen no trae socat, sí nc).
HAPROXY_API = """#!/bin/sh
# Envía una orden a la Runtime API de HAProxy. Ejemplos (como root en LB):
#   haproxy-api show servers state
#   haproxy-api disable server servidores_web/s2
#   haproxy-api enable server servidores_web/s2
echo "$*" | nc -U /run/haproxy/admin.sock
"""


def servicios_vm(name, num_servers, password):
    """Ficheros y comandos extra de cloud-init para la VM 'name'.

    Devuelve (files, commands) en el formato de VM.define_vm.
    """
    if name.startswith("s"):
        ip = server_ip(int(name[1:]))
        files = [("/var/www/html/index.html", pagina_servidor(name, ip), "0644")]
        return files, [["systemctl", "enable", "--now", "apache2"]]
    if name == "lb":
        files = [
            # 0640 root:haproxy: la contraseña de gestión no es legible por otros.
            ("/etc/haproxy/haproxy.cfg", config_haproxy(num_servers, password),
             "0640", "root:haproxy"),
            ("/usr/local/sbin/haproxy-api", HAPROXY_API, "0755"),
        ]
        return files, [["systemctl", "enable", "--now", "haproxy"]]
    return [], []


def http_get(url, timeout=2, password=None):
    """GET sencillo. Devuelve (código, cabeceras, texto) o (None, None, error)."""
    request = urllib.request.Request(url)
    if password:
        token = base64.b64encode(f"{STATS_USER}:{password}".encode()).decode()
        request.add_header("Authorization", "Basic " + token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, answer.headers, answer.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, ""
    except (urllib.error.URLError, OSError) as exc:
        return None, None, str(getattr(exc, "reason", exc))


def estado_backends(password, timeout=2):
    """Lee el CSV de la página de gestión y devuelve una fila por servidor.

    Cada fila es un diccionario con nombre, estado (UP/DOWN/MAINT), resultado
    del último chequeo y número total de peticiones atendidas.
    """
    url = f"http://{LB_IP}:{STATS_PORT}/stats;csv"
    code, _, text = http_get(url, timeout=timeout, password=password)
    if code != 200:
        raise OSError(f"gestión de HAProxy no disponible ({code or text})")
    rows = csv.DictReader(io.StringIO(text.lstrip("# ")))
    return [
        {"servidor": row["svname"], "estado": row["status"],
         "chequeo": row.get("check_status", ""), "peticiones": row["stot"]}
        for row in rows
        if row.get("pxname") == BACKEND and row["svname"] not in ("FRONTEND", "BACKEND")
    ]
