"""Pruebas offline de las partes opcionales. No ejecutan virsh, sudo, OVS ni KVM.

Ejecutar desde la raíz: python3 -m unittest discover -s tests -v
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

try:
    import yaml
except ImportError:  # PyYAML no es obligatorio para la práctica
    yaml = None

SOURCE = Path(__file__).resolve().parents[1]
MODULES = ("lib_vm", "services", "firewall", "monitor")


class OpcionalesSinKvm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cdps_pc1_opc_")
        self.work = Path(self.tmp.name)
        self.old_cwd = Path.cwd()
        os.chdir(self.work)
        for filename in ("auto-p2.py", "lib_vm.py", "services.py", "firewall.py", "monitor.py",
                         "plantilla-vm-pc1.xml", "auto-p2.json"):
            shutil.copy2(SOURCE / filename, self.work / filename)
        (self.work / "cdps-vm-base-pc1.qcow2").touch()
        sys.path.insert(0, str(self.work))
        for module in MODULES:
            sys.modules.pop(module, None)
        import firewall
        import lib_vm
        import services
        self.lib, self.services, self.firewall = lib_vm, services, firewall
        spec = importlib.util.spec_from_file_location("cdps_app_opc", self.work / "auto-p2.py")
        self.app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.app)

    def tearDown(self):
        os.chdir(self.old_cwd)
        sys.path = [entry for entry in sys.path if entry != str(self.work)]
        for module in MODULES:
            sys.modules.pop(module, None)
        self.tmp.cleanup()

    def state(self, servers=2, password="p" * 24):
        state = {
            "created_by": "auto-p2.py",
            "vms": ["c1", "fw", "lb"] + [f"s{i}" for i in range(1, servers + 1)],
            "bridges_added": ["RED1", "RED2", "RED3"],
            "host_address_added": True,
            "host_routes_added": ["10.0.10.128/26", "10.0.10.64/26"],
        }
        if password:
            state["haproxy_password"] = password
        return state

    def generar_vm(self, name, servers, password="clave_de_prueba_123"):
        """Genera los ficheros de una VM simulando solo los comandos externos."""
        def fake(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, "", "")
        specs = {n: (i, f) for n, i, f in self.app.specifications(servers)}
        files, commands = self.app.servicios(name, servers, password)
        vm = self.lib.VM(name)
        with patch.object(self.lib, "ejecutar", side_effect=fake):
            vm.define_vm(self.app.BASE, specs[name][0], forwarding=specs[name][1],
                         files=files, commands=commands)
        return vm

    # --- O2: Apache y HAProxy -------------------------------------------------

    def test_haproxy_tiene_exactamente_n_backends(self):
        for n in range(1, 6):
            with self.subTest(n=n):
                cfg = self.services.config_haproxy(n, "x" * 20)
                servers = [line.split() for line in cfg.splitlines()
                           if line.strip().startswith("server ")]
                self.assertEqual([s[1] for s in servers], [f"s{i}" for i in range(1, n + 1)])
                self.assertEqual([s[2] for s in servers],
                                 [f"10.0.10.{65 + i}:80" for i in range(1, n + 1)])
                self.assertTrue(all("check" in s for s in servers))
                self.assertIn("balance roundrobin", cfg)
                self.assertIn("option httpchk GET /", cfg)

    @unittest.skipUnless(shutil.which("haproxy"), "haproxy no instalado")
    def test_haproxy_acepta_la_configuracion(self):
        for n in (1, 5):
            with self.subTest(n=n):
                path = self.work / f"haproxy-{n}.cfg"
                path.write_text(self.services.config_haproxy(n, "Clave_aleatoria_123"))
                result = subprocess.run(["haproxy", "-c", "-f", str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_gestion_haproxy_protegida(self):
        cfg = self.services.config_haproxy(3, "Clave_aleatoria_123")
        self.assertIn("acl host_admin src 10.0.10.3", cfg)
        self.assertIn("http-request deny unless host_admin", cfg)
        self.assertIn("stats auth admin:Clave_aleatoria_123", cfg)
        self.assertIn("stats admin if host_admin", cfg)
        self.assertNotIn("stats admin if TRUE", cfg)
        self.assertIn("stats socket /run/haproxy/admin.sock mode 660 level admin", cfg)

    def test_servicios_por_vm(self):
        files, commands = self.services.servicios_vm("s3", 3, "x" * 20)
        self.assertEqual(files[0][0], "/var/www/html/index.html")
        self.assertIn("Servidor s3", files[0][1])
        self.assertIn("10.0.10.68", files[0][1])
        self.assertEqual(commands, [["systemctl", "enable", "--now", "apache2"]])

        files, commands = self.services.servicios_vm("lb", 3, "x" * 20)
        cfg = dict((f[0], f) for f in files)["/etc/haproxy/haproxy.cfg"]
        self.assertEqual(cfg[2:], ("0640", "root:haproxy"))
        self.assertIn("/usr/local/sbin/haproxy-api", dict((f[0], f) for f in files))
        self.assertEqual(commands, [["systemctl", "enable", "--now", "haproxy"]])

        self.assertEqual(self.services.servicios_vm("c1", 3, "x" * 20), ([], []))

    @unittest.skipIf(yaml is None, "PyYAML no instalado")
    def test_user_data_es_yaml_valido_y_conserva_ficheros(self):
        for n in range(1, 6):
            for name, _, _ in self.app.specifications(n):
                with self.subTest(n=n, vm=name):
                    vm = self.generar_vm(name, n)
                    data = yaml.safe_load((vm.cloud_dir / "user-data").read_text())
                    yaml.safe_load((vm.cloud_dir / "network-config").read_text())
                    self.assertEqual(data["hostname"], name)
                    written = {f["path"]: f for f in data["write_files"]}
                    expected_files, expected_cmds = self.app.servicios(name, n, "clave_de_prueba_123")
                    for path, content, perms, *owner in expected_files:
                        # El contenido sobrevive intacto al paso por YAML.
                        self.assertEqual(written[path]["content"], content)
                        self.assertEqual(written[path]["permissions"], perms)
                    for cmd in expected_cmds:
                        self.assertIn(cmd, data["runcmd"])
                    shutil.rmtree(vm.cloud_dir)
                    for path in (vm.disk, vm.xml, vm.iso):
                        path.unlink(missing_ok=True)

    @unittest.skipIf(yaml is None, "PyYAML no instalado")
    def test_contenido_con_caracteres_especiales(self):
        content = "linea: con dos puntos\n\n# almohadilla\n  'comillas' \"dobles\" {}[]\n"
        vm = self.lib.VM("c1")
        with patch.object(self.lib, "ejecutar",
                          side_effect=lambda a, **k: subprocess.CompletedProcess(a, 0, "", "")):
            vm._cloud_init([{"bridge": "RED1", "addr": "10.0.10.2/26"}], False,
                           files=[("/tmp/x", content, "0644")],
                           commands=[["echo", "a b", "--opcion", "#no-comentario"]])
        data = yaml.safe_load((vm.cloud_dir / "user-data").read_text())
        self.assertEqual(data["write_files"][-1]["content"], content)
        self.assertIn(["echo", "a b", "--opcion", "#no-comentario"], data["runcmd"])

    # --- O5: firewall -----------------------------------------------------------

    def test_firewall_politica_y_activacion(self):
        commands = self.firewall.comandos_firewall()
        self.assertIn(["ufw", "default", "deny", "routed"], commands)
        self.assertIn(["ufw", "default", "deny", "incoming"], commands)
        self.assertEqual(commands[-1], ["ufw", "--force", "enable"])
        # Las reglas van después de la política y antes de activar ufw.
        first_rule = commands.index(self.firewall.REGLAS[0][1])
        self.assertGreater(first_rule, commands.index(["ufw", "default", "deny", "routed"]))

    def test_firewall_no_abre_los_servidores_a_red1(self):
        rules = [rule for _, rule in self.firewall.REGLAS]
        for rule in rules:
            text = " ".join(rule)
            if "10.0.10.0/26" in text:
                # Los clientes de RED1 solo llegan al puerto 80 del balanceador.
                self.assertIn("to 10.0.10.130 port 80 proto tcp", text)
            self.assertNotIn("10.0.10.64/26", text)  # nunca se abre RED3 entera
        self.assertTrue(all(motivo for motivo, _ in self.firewall.REGLAS))

    def test_solo_fw_recibe_el_firewall(self):
        for name in ("c1", "lb", "s1"):
            _, commands = self.app.servicios(name, 1, "x" * 20)
            self.assertFalse(any(cmd[0] == "ufw" for cmd in commands), name)
        files, commands = self.app.servicios("fw", 1, "x" * 20)
        self.assertEqual(commands, self.firewall.comandos_firewall())
        self.assertEqual(files[0][0], "/etc/cdps-firewall.txt")

    # --- Estado y define ----------------------------------------------------------

    def test_define_genera_contrasena_privada_y_servicios(self):
        app, received = self.app, {}

        class FakeVM:
            def __init__(self, name):
                self.name = name
                self.xml = app.ROOT / f"{name}.xml"
                self.disk = app.ROOT / f"{name}.qcow2"
                self.iso = app.ROOT / f"{name}-cdata.iso"

            def is_defined(self):
                return False

            def define_vm(self, image, interfaces, forwarding=False, files=(), commands=()):
                received[self.name] = (files, commands)

        class FakeNET:
            def __init__(self, name):
                pass

            def exists(self):
                return False

            def create_net(self):
                return True

        with patch.object(app, "VM", FakeVM), patch.object(app, "NET", FakeNET), \
             patch.object(app, "host_network"):
            app.define(2)
        state = app.load_state()
        password = state["haproxy_password"]
        self.assertRegex(password, r"^[A-Za-z0-9_-]{16,64}$")
        self.assertEqual(stat.S_IMODE(app.STATE.stat().st_mode), 0o600)
        self.assertEqual(set(received), {"c1", "fw", "lb", "s1", "s2"})
        lb_cfg = dict((f[0], f[1]) for f in received["lb"][0])["/etc/haproxy/haproxy.cfg"]
        self.assertIn(f"stats auth admin:{password}", lb_cfg)
        self.assertNotIn("s3", lb_cfg.split("listen gestion")[0].split("backend")[1])

    def test_estado_contrasena_opcional_y_validada(self):
        self.app.save_state(self.state(password=None))       # estados anteriores
        self.assertNotIn("haproxy_password", self.app.load_state())
        for bad in ("corta", "con espacios y mas de 16", 123, "x" * 65, "a;b" * 8):
            with self.subTest(bad=bad):
                self.app.STATE.write_text(json.dumps({**self.state(), "haproxy_password": bad}))
                with self.assertRaises(self.lib.ErrorEscenario):
                    self.app.load_state()

    # --- O4: start/stop de una VM -------------------------------------------------

    def vm_recorder(self, events):
        class FakeVM:
            def __init__(self, name):
                self.name = name

            def start_vm(self):
                events.append(("start", self.name))

            def show_console_vm(self):
                events.append(("console", self.name))

            def stop_vm(self):
                events.append(("stop", self.name))

            def state(self):
                return "shut off"
        return FakeVM

    def test_start_y_stop_de_una_vm(self):
        app, events = self.app, []
        app.save_state(self.state(3))

        class FakeNET:
            def __init__(self, name):
                pass

            def exists(self):
                return True

        with patch.object(app, "VM", self.vm_recorder(events)), \
             patch.object(app, "NET", FakeNET), patch.object(app, "host_network"):
            app.start("s2")
            self.assertEqual(events, [("start", "s2"), ("console", "s2")])
            events.clear()
            app.stop("s2")
            self.assertEqual(events, [("stop", "s2")])
            events.clear()
            app.start()
            self.assertEqual([n for op, n in events if op == "start"],
                             ["fw", "lb", "c1", "s1", "s2", "s3"])

    def test_vm_desconocida_no_toca_nada(self):
        app, events = self.app, []
        app.save_state(self.state(2))
        with patch.object(app, "VM", self.vm_recorder(events)), \
             patch.object(app, "host_network") as host:
            for operation in (app.start, app.stop):
                for name in ("s3", "s9", "../c1", "C1", ""):
                    with self.subTest(op=operation.__name__, name=name):
                        with self.assertRaisesRegex(self.lib.ErrorEscenario, "VM desconocida"):
                            operation(name)
            host.assert_not_called()
        self.assertEqual(events, [])

    def test_parar_un_router_avisa(self):
        app, events = self.app, []
        app.save_state(self.state(1))
        with patch.object(app, "VM", self.vm_recorder(events)):
            with self.assertLogs("auto-p2", level="WARNING") as logs:
                app.stop("lb")
        self.assertIn("router", "\n".join(logs.output))
        self.assertEqual(events, [("stop", "lb")])

    def test_cli_nombre_de_vm(self):
        app = self.app
        app.CONFIG.write_text('{"num_servers": 1}')
        for argv, func, args in ((["start", "s1"], "start", ("s1",)),
                                 (["stop", "fw"], "stop", ("fw",)),
                                 (["start"], "start", ()),
                                 (["monitor"], "monitor", ())):
            with self.subTest(argv=argv):
                with patch.object(app, func) as mocked, \
                     patch.object(sys, "argv", ["auto-p2.py", *argv]):
                    self.assertEqual(app.main(), 0)
                mocked.assert_called_once_with(*args)
        for argv in (["define", "s1"], ["undefine", "s1"], ["monitor", "s1"],
                     ["start", "s1", "s2"]):
            with self.subTest(argv=argv):
                process = subprocess.run(
                    [sys.executable, str(self.work / "auto-p2.py"), *argv],
                    text=True, capture_output=True, cwd=self.work, timeout=5)
                self.assertEqual(process.returncode, 2)
                self.assertIn("usage:", process.stderr)

    def test_monitor_funciona_con_json_roto(self):
        self.app.CONFIG.write_text("{roto")
        with patch.object(self.app, "monitor") as mocked, \
             patch.object(sys, "argv", ["auto-p2.py", "monitor"]):
            self.assertEqual(self.app.main(), 0)
        mocked.assert_called_once_with()

    # --- O1/O3: monitor y gestión de HAProxy -------------------------------------

    def test_monitor_muestra_estado_sin_modificar_nada(self):
        app = self.app
        app.save_state(self.state(2))
        before = app.STATE.read_bytes()
        states = {"c1": "running", "fw": "running", "lb": "running",
                  "s1": "running", "s2": "shut off"}
        commands = []

        class FakeVM:
            def __init__(self, name):
                self.name = name

            def state(self):
                return states[self.name]

        class FakeNET:
            def __init__(self, name):
                self.name = name

            def exists(self):
                if self.name == "RED3":
                    raise self_error("ovs caído")
                return self.name == "RED1"

        def fake_exec(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 0 if args[-1] != "10.0.10.2" else 1, "", "")

        def fake_get(url, timeout=2, password=None):
            if url == "http://10.0.10.130/":
                return 200, {"X-Servidor": "s1"}, "Servidor s1"
            return 200, {}, "ok"

        backends = [{"servidor": "s1", "estado": "UP", "chequeo": "L7OK", "peticiones": "7"},
                    {"servidor": "s2", "estado": "DOWN", "chequeo": "L4TOUT", "peticiones": "3"}]
        self_error = self.lib.ErrorEscenario
        out = io.StringIO()
        mon = sys.modules["monitor"]
        with patch.object(mon, "VM", FakeVM), patch.object(mon, "NET", FakeNET), \
             patch.object(mon, "ejecutar", side_effect=fake_exec), \
             patch.object(self.services, "http_get", side_effect=fake_get), \
             patch.object(self.services, "estado_backends", return_value=backends), \
             contextlib.redirect_stdout(out):
            app.monitor()
        text = out.getvalue()
        self.assertIn("2 servidor(es)", text)
        self.assertIn("RED1 ok, RED2 FALTA, RED3 ?", text)
        self.assertRegex(text, r"c1\s+running\s+10\.0\.10\.2\s+no")
        self.assertRegex(text, r"lb\s+running\s+10\.0\.10\.130\s+ok\s+200 atendido por s1")
        self.assertRegex(text, r"s2\s+shut off\s+10\.0\.10\.67\s+-\s+-")
        self.assertRegex(text, r"s2\s+DOWN\s+chequeo L4TOUT")
        self.assertNotIn(["ping", "-c", "1", "-W", "1", "10.0.10.67"], commands)
        self.assertTrue(all(cmd[0] == "ping" for cmd in commands))
        self.assertEqual(app.STATE.read_bytes(), before)

    def test_monitor_sin_escenario_da_error_claro(self):
        with self.assertRaisesRegex(self.lib.ErrorEscenario, "no definido"):
            self.app.monitor()

    def test_estado_backends_lee_csv_de_haproxy(self):
        header = ("# pxname,svname,qcur,qmax,scur,smax,slim,stot,bin,bout,dreq,dresp,"
                  "ereq,econ,eresp,wretr,wredis,status,weight,act,bck,chkfail,chkdown,"
                  "lastchg,downtime,qlimit,pid,iid,sid,throttle,lbtot,tracked,type,rate,"
                  "rate_lim,rate_max,check_status,")
        def row(px, sv, stot, status, check):
            fields = [px, sv] + [""] * 35
            fields[7], fields[17], fields[36] = stot, status, check
            return ",".join(fields) + ","
        csv_text = "\n".join([
            header, row("web", "FRONTEND", "9", "OPEN", ""),
            row("servidores_web", "s1", "5", "UP", "L7OK"),
            row("servidores_web", "s2", "4", "DOWN", "L4CON"),
            row("servidores_web", "BACKEND", "9", "UP", ""),
            row("gestion", "FRONTEND", "1", "OPEN", ""),
        ]) + "\n"
        with patch.object(self.services, "http_get",
                          return_value=(200, {}, csv_text)) as get:
            rows = self.services.estado_backends("secreto_de_prueba_1")
        self.assertEqual(get.call_args.kwargs["password"], "secreto_de_prueba_1")
        self.assertEqual(rows, [
            {"servidor": "s1", "estado": "UP", "chequeo": "L7OK", "peticiones": "5"},
            {"servidor": "s2", "estado": "DOWN", "chequeo": "L4CON", "peticiones": "4"},
        ])
        with patch.object(self.services, "http_get", return_value=(401, {}, "")):
            with self.assertRaisesRegex(OSError, "401"):
                self.services.estado_backends("mala")

    def test_http_get_usa_autenticacion_basica(self):
        class Answer:
            status, headers = 200, {}
            def read(self):
                return b"ok"
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False

        with patch("urllib.request.urlopen", return_value=Answer()) as urlopen:
            self.assertEqual(self.services.http_get("http://x/", password="abc")[0], 200)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Basic YWRtaW46YWJj")
        with patch("urllib.request.urlopen", side_effect=OSError("sin ruta")):
            self.assertEqual(self.services.http_get("http://x/"), (None, None, "sin ruta"))

    # --- lib_vm: plantilla y consolas -----------------------------------------------

    def test_plantilla_sin_cdrom_recibe_el_cdrom_de_cloud_init(self):
        root = ET.parse(self.work / "plantilla-vm-pc1.xml").getroot()
        devices = root.find("devices")
        devices.remove(root.find("./devices/disk[@device='cdrom']"))
        ET.ElementTree(root).write(self.work / "plantilla-vm-pc1.xml")
        vm = self.generar_vm("s1", 1)
        xml = ET.parse(vm.xml).getroot()
        disks = xml.findall("./devices/disk")
        self.assertEqual([d.get("device") for d in disks], ["disk", "cdrom"])
        self.assertEqual(disks[1].find("source").get("file"), str(vm.iso))
        self.assertEqual(disks[1].find("target").get("dev"), "hdc")

    def test_consola_sin_entorno_grafico_no_falla(self):
        vm = self.lib.VM("s1")
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(self.lib.subprocess, "Popen") as popen:
            with self.assertLogs("auto-p2", level="WARNING"):
                self.assertFalse(vm.show_console_vm())
        popen.assert_not_called()
        with patch.dict(os.environ, {"DISPLAY": ":0"}), \
             patch.object(self.lib.shutil, "which",
                          side_effect=lambda p: "/usr/bin/xterm" if p == "xterm" else None), \
             patch.object(self.lib.subprocess, "Popen") as popen:
            self.assertTrue(vm.show_console_vm())
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], "xterm")
        self.assertEqual(cmd[-3:], ["virsh", "console", "s1"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
