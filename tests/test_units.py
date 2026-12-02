# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests of the console that need no host, no root and no network beyond 127.0.0.1.

    python tests/test_units.py
"""
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "build"))
os.environ.setdefault("LSXMC_DEV", "1")
os.environ.setdefault("LSXMC_DEV_ROOT", tempfile.mkdtemp(prefix="lsxmc-test-"))

from lsxmc.common import db as dbmod  # noqa: E402
from lsxmc.common import proc  # noqa: E402
from lsxmc.common import validate as v  # noqa: E402
from lsxmc.inventory import client as cl  # noqa: E402
from lsxmc.inventory import manager as mg  # noqa: E402
from lsxmc.api import routes_inventory as ri  # noqa: E402


class Bus:
    def __init__(self):
        self.events, self.casts = [], []

    def event(self, *a, **kw):
        self.events.append(a)

    def broadcast(self, *a):
        self.casts.append(a)


class FakeClient:
    """Answers READS like an LSX-VE host; raise_kind makes every read fail like a host would."""

    def __init__(self, name="esx-a", raise_kind=None):
        self.name, self.raise_kind = name, raise_kind

    def get(self, path):
        if self.raise_kind:
            raise cl.HostError("boom", self.raise_kind)
        if path == "/api/v1/host/summary":
            return {"hostname": self.name, "version": "1.3.0", "cpu": {"mhz": 2000, "threads": 8},
                    "memory": {"total": 64 << 30, "used": 32 << 30}, "storage": {"capacity": 10 << 40, "used": 4 << 40},
                    "current": {"cpu": 25.0, "mem_used": 30 << 30}}
        if path == "/api/v1/vms":
            return [{"uuid": "11111111-1111-1111-1111-111111111111", "name": "web", "state": "running"},
                    {"uuid": "22222222-2222-2222-2222-222222222222", "name": "tpl", "state": "shutoff", "template": True}]
        if path == "/api/v1/storage/datastores":
            return [{"name": "datastore1", "type": "dir", "capacity": 100, "allocation": 40, "is_iso_library": False},
                    {"name": "nfs1", "type": "netfs", "capacity": 1000, "allocation": 10, "source_host": "10.0.0.2",
                     "source_path": "/x", "is_iso_library": False},
                    {"name": "iso", "type": "dir", "capacity": 1, "allocation": 0, "is_iso_library": True}]
        if path == "/api/v1/network/portgroups":
            return [{"name": "VM Network", "vswitch": "vSwitch0", "vlan": 0}]
        if path == "/api/v1/alarms":
            return {"alarms": [{"id": "a", "severity": "warning", "name": "Host memory", "message": "92%", "since": 1}]}
        if path.startswith("/api/v1/tasks"):
            return []
        if path == "/api/v1/host/maintenance":
            return {"enabled": False}
        if path == "/api/v1/containers":
            return [{"name": "ct1", "state": "running"}]
        return {}


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = dbmod.Database(Path(self.tmp) / "t.db")
        self.bus = Bus()
        self.inv = mg.Inventory(self.db, self.bus, {"host_timeout_seconds": 2})
        self.clients = {}
        self.inv.client = lambda h, timeout=None: self.clients[h["id"]]

    def tearDown(self):
        self.db._conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _host(self, dc, name, port=443):
        cur = self.db.execute("INSERT INTO hosts(datacenter_id, address, port, thumbprint, token, name, added, added_by,"
                              " disconnected) VALUES(?,?,?,?,?,?,?,?,0)", (dc, "10.0.0.1", port, "AA:BB", "tok", name, 1, "t"))
        hid = int(cur.lastrowid)
        self.clients[hid] = FakeClient(name)
        return hid

    def test_datacenters(self):
        dc = self.inv.add_datacenter("Prague")
        with self.assertRaises(v.ValidationError):
            self.inv.add_datacenter("prague")          # names are unique regardless of case
        with self.assertRaises(v.ValidationError):
            self.inv.add_datacenter("a/b")
        self.assertEqual(self.inv.rename_datacenter(dc["id"], "Brno")["name"], "Brno")
        self._host(dc["id"], "esx-a")
        with self.assertRaises(ValueError):
            self.inv.remove_datacenter(dc["id"])       # only an empty datacenter can be deleted

    def test_poll_views_and_totals(self):
        dc = self.inv.add_datacenter("DC")["id"]
        a, b = self._host(dc, "esx-a"), self._host(dc, "esx-b", 444)
        self.inv.poll(a)
        self.inv.poll(b)
        view = self.inv.host_view(a, True)
        self.assertEqual(view["status"], "connected")
        self.assertEqual(view["capacity"]["cpu_mhz"], 16000)
        self.assertEqual(view["capacity"]["cpu_used_mhz"], 4000)
        tree = self.inv.tree()
        self.assertEqual([len(h["vms"]) for h in tree["datacenters"][0]["hosts"]], [2, 2])
        self.assertNotIn("iso", {d["name"] for d in self.inv.datastores()})   # the ISO library is not a datastore
        t = self.inv.totals(dc)
        self.assertEqual((t["hosts"], t["vms"], t["templates"]), (2, 2, 2))
        self.assertEqual(t["capacity"]["mem"], 2 * (64 << 30))
        self.assertTrue(self.bus.casts)

    def test_status_transitions(self):
        dc = self.inv.add_datacenter("DC")["id"]
        a = self._host(dc, "esx-a")
        self.inv.poll(a)
        self.clients[a].raise_kind = "network"
        self.assertEqual(self.inv.poll(a)["status"], "not_responding")
        self.assertEqual(self.inv.host_view(a)["name"], "esx-a")       # last data stays
        self.clients[a].raise_kind = "auth"
        self.assertEqual(self.inv.poll(a)["status"], "auth_failed")
        self.clients[a].raise_kind = "thumbprint"
        self.assertEqual(self.inv.poll(a)["status"], "thumbprint")
        self.inv.disconnect(a)
        self.assertEqual(self.inv.poll(a)["status"], "disconnected")
        self.assertTrue(any(e[0] == "warning" for e in self.bus.events))

    def test_capacity_without_summary(self):
        self.assertEqual(mg.host_capacity({}), {})


class ClientTest(unittest.TestCase):
    def test_addresses(self):
        for ok in ("esx-a", "esx-a.lab.local", "192.168.1.10", "fe80::1", "2001:db8::5"):
            self.assertTrue(cl.valid_address(ok), ok)
        for bad in ("", "a b", "x;rm", "-x", "a" * 300, "http://x", "1.2.3.4/24"):
            self.assertFalse(cl.valid_address(bad), bad)
        self.assertEqual(cl.host_header("fe80::1", 443), "[fe80::1]")
        self.assertEqual(cl.host_header("esx", 8443), "esx:8443")

    def test_thumbprint_format(self):
        t = cl.thumbprint_of(b"x")
        self.assertRegex(t, r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")

    @unittest.skipUnless(shutil.which("openssl"), "openssl not available")
    def test_pinned_certificate(self):
        td = tempfile.mkdtemp()
        try:
            key, crt = os.path.join(td, "k.pem"), os.path.join(td, "c.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                            "-days", "1", "-subj", "/CN=esx-test"], check=True, capture_output=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(crt, key)
            srv = socket.socket()
            srv.bind(("127.0.0.1", 0))
            srv.listen(5)
            port = srv.getsockname()[1]
            stop = threading.Event()

            def serve():
                while not stop.is_set():
                    try:
                        conn, _ = srv.accept()
                    except OSError:
                        return
                    try:
                        s = ctx.wrap_socket(conn, server_side=True)
                        s.recv(4096)
                        s.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n"
                                  b"Connection: close\r\n\r\n{}")
                        s.close()
                    except (OSError, ssl.SSLError):
                        conn.close()

            threading.Thread(target=serve, daemon=True).start()
            c = cl.HostClient("127.0.0.1", port, "", "", 5)
            cert = c.certificate()
            self.assertRegex(cert["thumbprint"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
            ok = cl.HostClient("127.0.0.1", port, cert["thumbprint"], "t", 5)
            self.assertEqual(ok.get("/api/v1/host/summary"), {})
            bad = cl.HostClient("127.0.0.1", port, "00:" * 31 + "00", "t", 5)
            with self.assertRaises(cl.HostError) as e:
                bad.get("/api/v1/host/summary")
            self.assertEqual(e.exception.kind, "thumbprint")
            stop.set()
            srv.close()
        finally:
            shutil.rmtree(td, ignore_errors=True)


class PassThroughTest(unittest.TestCase):
    def allowed(self, method, path):
        return next((perm for m, rx, perm, _a in ri.PASS_RX if m == method and rx.match(path)), None)

    def test_allow_list(self):
        u = "11111111-1111-1111-1111-111111111111"
        self.assertEqual(self.allowed("GET", f"/api/v1/vms/{u}"), "inventory.view")
        self.assertEqual(self.allowed("POST", f"/api/v1/vms/{u}/power/start"), "vm.power")
        self.assertEqual(self.allowed("PUT", "/api/v1/host/maintenance"), "hosts.maintenance")
        self.assertEqual(self.allowed("POST", "/api/v1/host/update/install"), "hosts.update")
        for m, p in (("POST", f"/api/v1/vms/{u}/clone"), ("DELETE", f"/api/v1/vms/{u}"),
                     ("GET", "/api/v1/host/root-password"), ("POST", "/api/v1/host/management"),
                     ("DELETE", "/api/v1/host/management"), ("POST", "/api/v1/users"),
                     ("GET", f"/api/v1/vms/{u}/../../users"), ("POST", f"/api/v1/vms/{u}/power/start/x")):
            self.assertIsNone(self.allowed(m, p), f"{m} {p}")

    def test_permissions_exist(self):
        perms = set(dbmod.PERMISSIONS)
        for _m, _rx, perm, _a in ri.PASS_RX:
            self.assertIn(perm, perms)


class ApplianceTest(unittest.TestCase):
    def test_no_hypervisor_programs(self):
        for p in proc.ALLOWED:
            self.assertNotRegex(p, r"virsh|qemu|lxc|swtpm|smartctl|pvcreate|mkfs", p)
        self.assertEqual(proc.TTY_ALLOWED, set())

    def test_toolcheck_covers_subprocess_calls(self):
        import toolcheck
        names = {Path(p).name for p in proc.ALLOWED}
        self.assertFalse(names - set(toolcheck.REQUIRED), names - set(toolcheck.REQUIRED))

    def test_packages(self):
        import json
        pk = json.loads((ROOT / "build/packages.json").read_text())
        self.assertFalse([p for p in pk["packages"] if re.match(r"qemu|libvirt|lxc|swtpm|edk2", p)])
        self.assertFalse(any("cockpit" in p or "webmin" in p for p in pk["packages"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
