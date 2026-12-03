"""Opcional O1: estado del escenario sin modificar nada (apto para 'watch')."""

from lib_vm import ErrorEscenario, NET, VM, ejecutar
import services


def ping(ip):
    return ejecutar(["ping", "-c", "1", "-W", "1", ip], comprobar=False).returncode == 0


def mostrar_estado(state, specs, networks):
    """Imprime bridges, estado de cada VM (ping/HTTP) y servidores de HAProxy."""
    print(f"Escenario CDPS PC1 con {len(specs) - 3} servidor(es) web")

    bridges = []
    for name in networks:
        try:
            bridges.append(f"{name} {'ok' if NET(name).exists() else 'FALTA'}")
        except ErrorEscenario:
            bridges.append(f"{name} ?")
    print("Bridges OVS: " + ", ".join(bridges))

    print(f"{'VM':<4} {'ESTADO':<11} {'IP':<13} {'PING':<5} HTTP")
    lb_running = False
    for name, interfaces, _ in specs:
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
