#!/usr/bin/env python3
"""Creativa 1 de CDPS: define, start, stop y undefine del escenario KVM.

Opcionales: monitor, start/stop de una sola VM, Apache + HAProxy automáticos
(services.py) y cortafuegos en FW (firewall.py).
"""

import argparse
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import time

# No dejar __pycache__ en el directorio de trabajo al importar los módulos propios.
sys.dont_write_bytecode = True

from firewall import servicios_fw
from lib_vm import ErrorEscenario, NET, VM, ejecutar
import services


LOG = logging.getLogger("auto-p2")
ROOT = Path.cwd()
CONFIG = ROOT / "auto-p2.json"
STATE = ROOT / ".auto-p2-state.json"
BASE = ROOT / "cdps-vm-base-pc1.qcow2"
TEMPLATE = ROOT / "plantilla-vm-pc1.xml"
NETWORKS = ("RED1", "RED2", "RED3")
HOST_ROUTES = ("10.0.10.128/26", "10.0.10.64/26")
HOST_ADDRESS = "10.0.10.3/26"
HOST_GATEWAY = "10.0.10.1"
ORDENES = ("define", "start", "stop", "undefine", "monitor")
SHUTDOWN_TIMEOUT = 300   # segundos máximos esperando a que se apaguen las VMs (8 VMs en un equipo cargado)
SHUTDOWN_RETRY = 15      # cada cuánto se repite la petición de apagado


def read_config():
    if not CONFIG.is_file():
        raise ErrorEscenario(f"Falta {CONFIG.name}")
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ErrorEscenario(f"JSON no válido: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ErrorEscenario("auto-p2.json debe contener un objeto JSON")
    count = cfg.get("num_servers")
    if type(count) is not int or not 1 <= count <= 5:
        raise ErrorEscenario("num_servers debe ser un entero de 1 a 5")
    if type(cfg.get("debug", False)) is not bool:
        raise ErrorEscenario("debug debe ser true o false")
    return cfg


def initialize_logging(debug):
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(levelname)s: %(message)s",
        stream=sys.stdout,
    )


def specifications(num_servers):
    """Describe la topología de la figura 1 del enunciado."""
    def iface(bridge, address, routes=()):
        return {"bridge": bridge, "addr": address, "routes": list(routes)}

    def route(destination, via):
        return {"to": destination, "via": via}

    specs = [
        ("c1", [iface("RED1", "10.0.10.2/26", [route("default", "10.0.10.1")])], False),
        ("fw", [
            iface("RED1", "10.0.10.1/26"),
            iface("RED2", "10.0.10.129/26", [route("10.0.10.64/26", "10.0.10.130")]),
        ], True),
        ("lb", [
            iface("RED2", "10.0.10.130/26", [route("default", "10.0.10.129")]),
            iface("RED3", "10.0.10.65/26"),
        ], True),
    ]
    for n in range(1, num_servers + 1):
        specs.append((
            f"s{n}",
            [iface("RED3", f"10.0.10.{65+n}/26", [route("default", "10.0.10.65")])],
            False,
        ))
    return specs


def save_state(state):
    """Escribe el estado de forma atómica para evitar archivos truncados."""
    temporary = STATE.with_name(STATE.name + ".tmp")
    try:
        temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)  # guarda la contraseña de gestión de HAProxy
        temporary.replace(STATE)
    except OSError as exc:
        raise ErrorEscenario(f"No se puede guardar el estado: {exc}") from exc


def load_state():
    """Valida el inventario antes de operar sobre VMs y archivos locales."""
    if not STATE.is_file():
        raise ErrorEscenario("Escenario no definido por auto-p2.py; ejecuta 'define'")
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ErrorEscenario(f"No se puede leer el estado: {exc}") from exc
    if not isinstance(state, dict) or state.get("created_by") != "auto-p2.py":
        raise ErrorEscenario("Archivo de estado no reconocido")

    vms = state.get("vms")
    if not isinstance(vms, list) or not 4 <= len(vms) <= 8:
        raise ErrorEscenario("Inventario de VMs inválido en el archivo de estado")
    expected = ["c1", "fw", "lb"] + [f"s{i}" for i in range(1, len(vms) - 2)]
    if vms != expected:
        raise ErrorEscenario("Nombres u orden de VMs inválidos en el archivo de estado")

    bridges = state.get("bridges_added")
    routes = state.get("host_routes_added")
    if (not isinstance(bridges, list) or len(bridges) != len(set(map(str, bridges)))
            or not all(isinstance(x, str) and x in NETWORKS for x in bridges)):
        raise ErrorEscenario("Bridges inválidos en el archivo de estado")
    if (not isinstance(routes, list) or len(routes) != len(set(map(str, routes)))
            or not all(isinstance(x, str) and x in HOST_ROUTES for x in routes)):
        raise ErrorEscenario("Rutas inválidas en el archivo de estado")
    if type(state.get("host_address_added")) is not bool:
        raise ErrorEscenario("Dirección del host inválida en el archivo de estado")
    password = state.get("haproxy_password")
    if password is not None and (not isinstance(password, str)
                                 or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", password)):
        raise ErrorEscenario("Contraseña de HAProxy inválida en el archivo de estado")
    return state


def select_vms(state, only):
    """Todas las VMs del inventario o solo la indicada (si pertenece a él)."""
    if only is None:
        return list(state["vms"])
    if only not in state["vms"]:
        raise ErrorEscenario(
            f"VM desconocida: {only} (opciones: {', '.join(state['vms'])})"
        )
    return [only]


def servicios(name, num_servers, password):
    """Configuración opcional de cada VM: cortafuegos en FW, Apache/HAProxy en el resto."""
    if name == "fw":
        return servicios_fw()
    return services.servicios_vm(name, num_servers, password)


def host_network(state):
    """Configura la interfaz RED1 del host y las rutas a RED2/RED3."""
    ejecutar(["sudo", "ip", "link", "set", "dev", "RED1", "up"])
    addresses = ejecutar(["ip", "-4", "-o", "addr", "show", "dev", "RED1"]).stdout
    if HOST_ADDRESS not in addresses:
        state["host_address_added"] = True
        save_state(state)
        ejecutar(["sudo", "ip", "addr", "add", HOST_ADDRESS, "dev", "RED1"])
    for network in HOST_ROUTES:
        existing = ejecutar(["ip", "-4", "route", "show", network]).stdout.strip()
        if not existing:
            if network not in state["host_routes_added"]:
                state["host_routes_added"].append(network)
                save_state(state)
            ejecutar(["sudo", "ip", "route", "add", network,
                      "via", HOST_GATEWAY, "dev", "RED1"])
        elif f"via {HOST_GATEWAY}" not in existing or "dev RED1" not in existing:
            raise ErrorEscenario(f"Existe una ruta conflictiva hacia {network}: {existing}")
    LOG.info("Host configurado en RED1 (%s)", HOST_ADDRESS)


def define(num_servers):
    if STATE.exists():
        raise ErrorEscenario("Ya existe el escenario; usa 'undefine' antes de redefinirlo")
    if not BASE.is_file() or not TEMPLATE.is_file():
        raise ErrorEscenario("Faltan la imagen base o la plantilla XML de PC1")

    specs = specifications(num_servers)
    for name, _, _ in specs:
        vm = VM(name)
        if vm.is_defined():
            raise ErrorEscenario(f"Ya existe la VM {name} en libvirt (¿prueba manual?)")
        for path in (vm.xml, vm.disk, vm.iso):
            if path.exists():
                raise ErrorEscenario(f"Existe un fichero que usaría el script: {path}")

    state = {
        "created_by": "auto-p2.py",
        "vms": [name for name, _, _ in specs],
        "bridges_added": [],
        "host_address_added": False,
        "host_routes_added": [],
        # Contraseña aleatoria de la página de gestión de HAProxy (no va en Git).
        "haproxy_password": secrets.token_urlsafe(18),
    }
    save_state(state)
    LOG.info("Definiendo escenario con %s servidores", num_servers)
    try:
        for name in NETWORKS:
            net = NET(name)
            if net.exists():
                LOG.info("El bridge %s ya existía; se reutiliza", name)
                continue
            state["bridges_added"].append(name)
            save_state(state)
            if not net.create_net():
                state["bridges_added"].remove(name)
                save_state(state)
        host_network(state)
        for name, interfaces, forwarding in specs:
            files, commands = servicios(name, num_servers, state["haproxy_password"])
            VM(name).define_vm(BASE, interfaces, forwarding=forwarding,
                               files=files, commands=commands)
    except (ErrorEscenario, OSError) as exc:
        LOG.error("Fallo durante define; intentando deshacer los cambios parciales")
        try:
            undefine()
        except (ErrorEscenario, OSError) as cleanup_error:
            raise ErrorEscenario(
                f"Falló define ({exc}) y la limpieza parcial ({cleanup_error}). "
                "Conservamos el estado para reintentar 'undefine'."
            ) from exc
        raise
    LOG.info("Escenario definido. Ahora ejecuta 'python3 auto-p2.py start'")
    LOG.info("Gestión de HAProxy: http://%s:%s/stats (usuario %s, contraseña en %s)",
             services.LB_IP, services.STATS_PORT, services.STATS_USER, STATE.name)


def start(only=None):
    """Arranca todo el escenario o solo la VM 'only' y abre sus consolas."""
    state = load_state()
    names = select_vms(state, only)
    for name in NETWORKS:
        net = NET(name)
        if net.exists():
            continue
        already_tracked = name in state["bridges_added"]
        if not already_tracked:
            state["bridges_added"].append(name)
            save_state(state)
        if not net.create_net() and not already_tracked:
            state["bridges_added"].remove(name)
            save_state(state)
    host_network(state)
    # Los routers se arrancan primero, pero el script no espera a que completen cloud-init.
    order = [n for n in ("fw", "lb", "c1") if n in names]
    order += [n for n in names if n.startswith("s")]
    for name in order:
        VM(name).start_vm()
    for name in order:
        VM(name).show_console_vm()
    LOG.info("VMs arrancadas; espera a que cloud-init termine en cada una")


def shutdown_all(names):
    """Apagado ordenado con 'virsh shutdown', esperando como máximo 120 s.

    Una VM que todavía está arrancando puede ignorar la petición ACPI de
    apagado (lo hemos visto al hacer undefine justo después de 'start s1'),
    así que se repite cada 15 s a las que siguen encendidas. Nunca se fuerza
    el apagado con 'virsh destroy'.
    """
    start = time.monotonic()
    deadline = start + SHUTDOWN_TIMEOUT
    next_request = start
    remaining = list(names)
    while remaining:
        for name in remaining:
            VM(name).stop_vm()
        # Calendario fijo (0, 15, 30… s) para que las esperas no acumulen retraso.
        next_request = min(next_request + SHUTDOWN_RETRY, deadline)
        while True:
            remaining = [name for name in remaining
                         if VM(name).state() not in (None, "shut off")]
            if not remaining or time.monotonic() >= next_request:
                break
            time.sleep(2)
        if remaining and time.monotonic() >= deadline:
            raise ErrorEscenario(
                "Las VMs no se han apagado dentro del plazo: " + ", ".join(remaining)
                + ". Comprueba 'sudo virsh list --all'; no se ha forzado su apagado."
            )


def stop(only=None):
    """Apagado ordenado de todo el escenario o solo de la VM 'only'."""
    state = load_state()
    names = select_vms(state, only)
    if only in ("fw", "lb"):
        LOG.warning("%s es un router: mientras esté parado no habrá tráfico entre "
                    "las redes que une", only)
    LOG.info("Solicitando apagado ordenado sin borrar discos")
    shutdown_all(names)
    LOG.info("VMs paradas: %s. Los datos permanecen en los QCOW2", ", ".join(names))


def ping(ip):
    return ejecutar(["ping", "-c", "1", "-W", "1", ip], comprobar=False).returncode == 0


def monitor():
    """Muestra el estado del escenario sin modificar nada (apto para 'watch')."""
    state = load_state()
    servers = len(state["vms"]) - 3
    print(f"Escenario CDPS PC1 con {servers} servidor(es) web")

    bridges = []
    for name in NETWORKS:
        try:
            bridges.append(f"{name} {'ok' if NET(name).exists() else 'FALTA'}")
        except ErrorEscenario:
            bridges.append(f"{name} ?")
    print("Bridges OVS: " + ", ".join(bridges))

    print(f"{'VM':<4} {'ESTADO':<11} {'IP':<13} {'PING':<5} HTTP")
    lb_running = False
    for name, interfaces, _ in specifications(servers):
        ip = interfaces[0]["addr"].split("/")[0]
        try:
            status = VM(name).state() or "no definida"
        except ErrorEscenario:
            status = "error virsh"
        reach, http = "-", "-"
        if status == "running":
            reach = "ok" if ping(ip) else "no"
            if name == "lb" or name.startswith("s"):
                code, headers, error = services.http_get(f"http://{ip}/")
                if code is None:
                    http = f"sin respuesta ({error})"
                elif name == "lb":
                    http = f"{code} atendido por {headers.get('X-Servidor', '?')}"
                else:
                    http = str(code)
            lb_running = lb_running or name == "lb"
        print(f"{name:<4} {status:<11} {ip:<13} {reach:<5} {http}")

    password = state.get("haproxy_password")
    if lb_running and password:
        print(f"HAProxy (http://{services.LB_IP}:{services.STATS_PORT}/stats):")
        try:
            rows = services.estado_backends(password)
        except OSError as exc:
            print(f"  {exc}")
        else:
            for row in rows:
                print(f"  {row['servidor']:<4} {row['estado']:<6} "
                      f"chequeo {row['chequeo'] or '-':<8} peticiones {row['peticiones']}")


def undefine():
    state = load_state()
    LOG.info("Liberando escenario (con apagado ordenado previo)")
    shutdown_all(state["vms"])
    for name in reversed(state["vms"]):
        VM(name).undefine_vm()
    for name in state["vms"]:
        VM(name).remove_files()
    cloud_root = ROOT / ".cloud-init"
    if cloud_root.exists() and not any(cloud_root.iterdir()):
        cloud_root.rmdir()

    # Eliminar solo los recursos del host creados por este escenario.
    # Si ya no existen, se permite continuar; otros fallos se notifican.
    for network in state["host_routes_added"]:
        result = ejecutar(
            ["sudo", "ip", "route", "del", network,
             "via", HOST_GATEWAY, "dev", "RED1"],
            comprobar=False,
        )
        if result.returncode != 0:
            remaining = ejecutar(
                ["ip", "-4", "route", "show", network]
            ).stdout.strip()
            if remaining:
                raise ErrorEscenario(
                    f"No se pudo eliminar la ruta {network}: "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            LOG.warning("Ruta ya ausente: %s", network)

    if state["host_address_added"]:
        result = ejecutar(
            ["sudo", "ip", "addr", "del", HOST_ADDRESS,
             "dev", "RED1"],
            comprobar=False,
        )
        if result.returncode != 0:
            addresses = ejecutar(
                ["ip", "-4", "-o", "addr", "show"]
            ).stdout.splitlines()
            still_present = any(
                line.split()[1].split("@")[0] == "RED1"
                and f"inet {HOST_ADDRESS}" in line
                for line in addresses
            )
            if still_present:
                raise ErrorEscenario(
                    f"No se pudo eliminar la dirección {HOST_ADDRESS}: "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            LOG.warning("Dirección del host ya ausente: %s", HOST_ADDRESS)
    for name in reversed(state["bridges_added"]):
        NET(name).destroy_net()
    STATE.unlink()
    STATE.with_name(STATE.name + ".tmp").unlink(missing_ok=True)
    LOG.info("Escenario liberado; se conservan la imagen base, XML plantilla y scripts")


def main():
    parser = argparse.ArgumentParser(
        description="CDPS Creativa 1: gestión de escenario KVM",
        epilog="Ejemplos: define | start | start s1 | stop s2 | monitor | undefine",
    )
    parser.add_argument("orden", choices=ORDENES)
    parser.add_argument("vm", nargs="?",
                        help="solo con start/stop: nombre de una VM (c1, fw, lb, s1..s5)")
    args = parser.parse_args()
    if args.vm is not None and args.orden not in ("start", "stop"):
        parser.error("el nombre de una VM solo se admite con start y stop")
    try:
        # Las órdenes de limpieza y consulta dependen del estado guardado, no del
        # JSON. Así se puede recuperar el laboratorio aunque el JSON esté dañado.
        if args.orden in ("stop", "undefine", "monitor"):
            try:
                cfg = read_config()
            except ErrorEscenario as config_error:
                initialize_logging(False)
                LOG.warning("Configuración inválida, se usa el estado guardado: %s", config_error)
            else:
                initialize_logging(cfg.get("debug", False))
        else:
            cfg = read_config()
            initialize_logging(cfg.get("debug", False))

        if args.orden == "define":
            define(cfg["num_servers"])
        else:
            extra = [args.vm] if args.vm else []
            {"start": start, "stop": stop, "undefine": undefine,
             "monitor": monitor}[args.orden](*extra)
    except (ErrorEscenario, OSError) as exc:
        LOG.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
