"""Política de filtrado de FW, aplicada con ufw (ya instalado en la imagen base).

Papeles de cada sistema:
  * Host 10.0.10.3: puesto de administración. Necesita llegar a todo para
    gestionar el escenario (monitor, SSH, página de gestión de HAProxy).
  * C1 y el resto de RED1: clientes no confiables. Solo deben usar el servicio
    web a través del balanceador, nunca los servidores directamente.
  * RED2 y RED3 (LB y servidores): zona interna protegida por FW.

Política (de lo general a lo particular):
  1. Por defecto se descarta todo lo que entra en FW y todo lo que FW encamina
     ('deny incoming' y 'deny routed'). FW puede iniciar conexiones ('allow outgoing').
  2. ufw ya acepta siempre el tráfico de respuesta (conexiones establecidas) y
     los ICMP de control y 'echo-request' (ping), tanto hacia FW como a través
     de FW. Así se mantiene la conectividad IP entre todos los sistemas (RQ5).
  3. Reglas propias, en la lista REGLAS de abajo.
  4. Lo bloqueado se registra en el log del núcleo con el prefijo "[UFW BLOCK]",
     lo que permite distinguir un bloqueo de un servidor caído.

La política se guarda en disco (/etc/ufw) y ufw.service la carga en cada
arranque, antes de levantar la red; por eso sigue activa tras stop/start.
"""

from services import ADMIN_HOST, LB_IP

RED1 = "10.0.10.0/26"

# (justificación, comando ufw). El orden importa: ufw aplica la primera que coincide.
REGLAS = [
    ("SSH a FW solo desde el host de administración",
     ["ufw", "allow", "in", "from", ADMIN_HOST, "to", "any",
      "port", "22", "proto", "tcp"]),
    ("Host de administración: acceso completo a RED2 y RED3",
     ["ufw", "route", "allow", "from", ADMIN_HOST, "to", "any"]),
    ("Clientes de RED1: solo HTTP al balanceador (no a los servidores)",
     ["ufw", "route", "allow", "from", RED1, "to", LB_IP,
      "port", "80", "proto", "tcp"]),
]

POLITICA = [
    ["ufw", "default", "deny", "incoming"],
    ["ufw", "default", "allow", "outgoing"],
    ["ufw", "default", "deny", "routed"],
]


def comandos_firewall():
    """Comandos de runcmd que configuran y activan ufw en FW (primer arranque)."""
    commands = list(POLITICA)
    commands += [regla for _, regla in REGLAS]
    commands += [["ufw", "logging", "low"], ["ufw", "--force", "enable"]]
    return commands


def servicios_fw():
    """(files, commands) para VM.define_vm de FW."""
    resumen = "\n".join(f"# - {motivo}" for motivo, _ in REGLAS)
    files = [("/etc/cdps-firewall.txt",
              "# Política de FW generada por auto-p2.py\n"
              "# Por defecto: deny incoming, allow outgoing, deny routed\n"
              + resumen + "\n# Ver estado: sudo ufw status verbose\n", "0644")]
    return files, comandos_firewall()
