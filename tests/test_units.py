# SPDX-License-Identifier: GPL-2.0-only
"""Unit tests of the console that need no host, no root and no network beyond 127.0.0.1.

    python tests/test_units.py
"""
import json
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
import unittest.mock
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
        self.assertEqual(self.allowed("PUT", "/api/v1/host/update/channel"), "hosts.update")
        for m, p in (("POST", f"/api/v1/vms/{u}/clone"), ("DELETE", f"/api/v1/vms/{u}"),
                     ("GET", "/api/v1/host/root-password"), ("POST", "/api/v1/host/management"),
                     ("DELETE", "/api/v1/host/management"), ("POST", "/api/v1/users"),
                     ("GET", f"/api/v1/vms/{u}/../../users"), ("POST", f"/api/v1/vms/{u}/power/start/x")):
            self.assertIsNone(self.allowed(m, p), f"{m} {p}")

    def test_permissions_exist(self):
        perms = set(dbmod.PERMISSIONS)
        for _m, _rx, perm, _a in ri.PASS_RX:
            self.assertIn(perm, perms)


class LdapTest(unittest.TestCase):
    def test_filters(self):
        from lsxmc.common import ldap
        for f in ("(uid=jdoe)", "uid=jdoe", "(&(objectClass=user)(sAMAccountName=j\\2adoe))", "(|(a=1)(!(b=*)))",
                  "(cn=J*D*e)", "(member:1.2.840.113556.1.4.1941:=CN=x,DC=y)", "(uidNumber>=1000)"):
            self.assertTrue(ldap.parse_filter(f).startswith(bytes([ldap.parse_filter(f)[0]])), f)
        self.assertEqual(ldap.parse_filter("(uid=a)"), ldap.tlv(0xA3, ldap.ber_str("uid") + ldap.ber_str("a")))
        self.assertEqual(ldap.parse_filter("(cn=*)"), ldap.ber_str("cn", 0x87))
        for bad in ("(uid=a", "(&)", "((uid=a))", "(=a)", "(uid=a)x", "(cn=\\zz)"):
            with self.assertRaises(ldap.LdapError, msg=bad):
                ldap.parse_filter(bad)
        self.assertEqual(ldap.escape("a*(b)\\"), "a\\2a\\28b\\29\\5c")
        # an escaped user name cannot widen the user filter
        self.assertEqual(ldap.parse_filter(f"(uid={ldap.escape('*)(uid=*')})")[0], 0xA3)
        self.assertEqual(ldap.normalize_dn("CN=LSX Admins, OU=Groups ,DC=Lab,DC=local"),
                         "cn=lsx admins,ou=groups,dc=lab,dc=local")
        for i in (0, 1, 127, 128, 255, 256, 65535, 2 ** 31 - 1, -1):
            tag, c, _ = ldap.decode(ldap.ber_int(i))
            self.assertEqual(ldap._int(c), i)
        tag, c, end = ldap.decode(ldap.ber_str("x" * 300))
        self.assertEqual((len(c), end), (300, 304))


class DirectoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "tests"))
        import fake_ldap
        cls.srv = fake_ldap.start()
        cls.url = f"ldap://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def cfg(self, **kw):
        from lsxmc.api import directory as d
        base = {"enabled": True, "type": "ad", "servers": [self.url], "bind_dn": "CN=svc-lsxmc,OU=Service,DC=lab,DC=local",
                "bind_password": "Svc-Passw0rd!", "user_base_dn": "DC=lab,DC=local",
                "role_mappings": [{"group": "CN=LSX Admins,OU=Groups,DC=lab,DC=local", "role": "Administrator"},
                                  {"group": "cn=lsx viewers, ou=groups, dc=lab, dc=local", "role": "ReadOnly"}]}
        base.update(kw)
        return d.validate(base, d.DEFAULTS)

    def test_authenticate(self):
        from lsxmc.api import directory as d
        cfg = self.cfg()
        u = d.authenticate(cfg, "jdoe", "Passw0rd!")
        self.assertEqual((u["role"], u["full_name"]), ("Administrator", "John Doe"))
        # asmith is in LSX Operators, which is nested in LSX Viewers (AD matching rule in chain)
        self.assertEqual(d.authenticate(cfg, "asmith", "Passw0rd!")["role"], "ReadOnly")
        for user, pw in (("jdoe", "wrong"), ("nobody", "Passw0rd!"), ("ghost", "Passw0rd!"), ("jdoe", ""),
                         ("*", "Passw0rd!"), ("j)(x=*", "Passw0rd!")):
            with self.assertRaises(d.AuthFailed, msg=user):
                d.authenticate(cfg, user, pw)
        # memberOf reads direct groups only: asmith's nested group does not count then
        with self.assertRaises(d.AuthFailed):
            d.authenticate(self.cfg(group_mode="member_of"), "asmith", "Passw0rd!")
        with self.assertRaises(d.DirectoryDown):
            d.authenticate(self.cfg(bind_password="bad"), "jdoe", "Passw0rd!")
        with self.assertRaises(d.DirectoryDown):
            d.authenticate(self.cfg(servers=["ldap://127.0.0.1:1"], timeout=2), "jdoe", "Passw0rd!")
        # the second server answers when the first does not
        self.assertEqual(d.authenticate(self.cfg(servers=["ldap://127.0.0.1:1", self.url]), "jdoe", "Passw0rd!")["role"],
                         "Administrator")
        res = d.test(cfg, "asmith", "Passw0rd!")
        self.assertTrue(res["ok"])
        self.assertEqual([s["step"] for s in res["steps"]], ["Connect", "Service account", "Find user", "Password",
                                                             "Groups", "Role"])

    def test_validation(self):
        from lsxmc.api import directory as d
        for bad in ({"servers": ["http://x"]}, {"user_filter": "(uid=x)"}, {"role_mappings": []},
                    {"user_base_dn": ""}, {"ca_certificate": "nope"}, {"group_filter": "(&"}):
            with self.assertRaises(v.ValidationError, msg=str(bad)):
                self.cfg(**bad)
        cfg = self.cfg()
        kept = d.validate({"bind_password": ""}, cfg)
        self.assertEqual(kept["bind_password"], "Svc-Passw0rd!")
        self.assertNotIn("bind_password", d.public(cfg))

    def test_login_flow(self):
        import json
        from lsxmc.api import auth as am, directory as d
        from lsxmc.common import security
        tmp = tempfile.mkdtemp()
        db = dbmod.Database(Path(tmp) / "t.db")
        try:
            dbmod.create_user(db, "admin", security.hash_password("Local-Passw0rd!"), "Administrator")
            db.set_meta(d.META_KEY, json.dumps(self.cfg()))
            a = am.AuthService(db, {"login_max_failures": 5, "login_lockout_seconds": 60})
            user, _tok, _csrf = a.login("JDoe", "Passw0rd!", "127.0.0.1", "t")
            self.assertEqual((user["username"], user["source"], user["role"]), ("jdoe", "ldap", "Administrator"))
            self.assertEqual(user["external_dn"], "CN=John Doe,OU=People,DC=lab,DC=local")
            # local accounts never ask the directory
            self.assertEqual(a.login("admin", "Local-Passw0rd!", "127.0.0.1", "t")[0]["source"], "local")
            from lsxmc.api.httpd import HTTPError
            with self.assertRaises(HTTPError):
                a.login("jdoe", "wrong", "127.0.0.1", "t")
            db.execute("UPDATE users SET enabled=0 WHERE username='jdoe'")      # disabled in the console
            with self.assertRaises(HTTPError):
                a.login("jdoe", "Passw0rd!", "127.0.0.1", "t")
            db.execute("UPDATE users SET enabled=1 WHERE username='jdoe'")
            db.set_meta(d.META_KEY, json.dumps({**self.cfg(), "enabled": False}))
            with self.assertRaises(HTTPError):                                   # directory off: no login
                a.login("jdoe", "Passw0rd!", "127.0.0.1", "t")
        finally:
            db._conn.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_lockout_ignores_case(self):
        """jdoe, JDoe, JDOE ... share one failure counter: other spellings do not get more password guesses."""
        import json
        from lsxmc.api import auth as am, directory as d
        from lsxmc.api.httpd import HTTPError
        tmp = tempfile.mkdtemp()
        db = dbmod.Database(Path(tmp) / "t.db")
        try:
            db.set_meta(d.META_KEY, json.dumps(self.cfg()))
            a = am.AuthService(db, {"login_max_failures": 5, "login_lockout_seconds": 60})
            statuses = []
            for i, name in enumerate(["jdoe", "Jdoe", "jDoe", "JDOE", "JDoe", "jdoE", "JdoE"]):
                try:
                    a.login(name, "wrong", f"10.0.0.{i}", "t")
                except HTTPError as e:
                    statuses.append(e.status)
            self.assertEqual(statuses, [401] * 5 + [429] * 2)
            with self.assertRaises(HTTPError) as cm:                             # the right password waits too
                a.login("JdOE", "Passw0rd!", "10.0.1.1", "t")
            self.assertEqual(cm.exception.status, 429)
        finally:
            db._conn.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_schema_upgrade(self):
        import sqlite3
        tmp = tempfile.mkdtemp()
        p = Path(tmp) / "old.db"
        try:
            c = sqlite3.connect(str(p))
            c.executescript(dbmod.SCHEMA)
            c.execute("INSERT INTO roles VALUES('Administrator','',?,1)", ('["security.manage"]',))
            c.execute("INSERT INTO users(username,password_hash,role,created,password_changed) VALUES('a','x','Administrator',1,1)")
            c.commit()
            c.close()
            db = dbmod.Database(p)
            self.assertEqual(db.one("SELECT source FROM users WHERE username='a'")["source"], "local")
            self.assertEqual(db.get_meta("schema_version"), str(dbmod.SCHEMA_VERSION))
            db._conn.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class MigrateTest(unittest.TestCase):
    def test_plan_check(self):
        from lsxmc.inventory import migrate as m
        vm = {"name": "web", "snapshots": [], "hostdevs": [], "hardware": {"disks": [{"path": "/x.qcow2"}]}}
        self.assertIsNone(m.plan_check(vm, [{"name": "db"}]))
        self.assertIn("already has", m.plan_check(vm, [{"name": "web"}]))
        self.assertIn("snapshot", m.plan_check({**vm, "snapshots": [{"name": "s"}]}, []))
        self.assertIn("PCI", m.plan_check({**vm, "hostdevs": [{"address": "0000:01:00.0"}]}, []))
        self.assertIn("no virtual disk", m.plan_check({**vm, "hardware": {"disks": [{"path": None}]}}, []))

    def test_throttle_and_networks(self):
        import time as _t
        from lsxmc.inventory import migrate as m
        t0 = _t.monotonic()
        m.Throttle(0)(10 ** 9)
        self.assertLess(_t.monotonic() - t0, 0.5)
        th = m.Throttle(1)
        t0 = _t.monotonic()
        th(1048576 // 4)
        self.assertGreater(_t.monotonic() - t0, 0.15)
        pkg = {"name": "web", "nics": [{"index": 0}, {"index": 1}]}
        self.assertEqual(m._networks(pkg, ["A"]), [{"type": "network", "source": "A"}] * 2)
        self.assertEqual([n["source"] for n in m._networks(pkg, ["A", "B"])], ["A", "B"])
        with self.assertRaises(m.MigrationError):
            m._networks(pkg, ["A", "B", "C"])

    def test_permission(self):
        self.assertIn("vm.migrate", dbmod.PERMISSIONS)
        self.assertIn("vm.migrate", dbmod.BUILTIN_ROLES["Administrator"][1])
        self.assertNotIn("vm.migrate", dbmod.BUILTIN_ROLES["Operator"][1])
        self.assertIn("vm.config", dbmod.BUILTIN_ROLES["Administrator"][1])
        self.assertNotIn("vm.config", dbmod.BUILTIN_ROLES["Operator"][1])

    def test_edit_settings_passthrough(self):
        """Edit Settings reaches only the reads it needs and the VM's own PATCH / autostart / VBIOS upload."""
        from lsxmc.api import routes_inventory as ri
        u = "0b7c8f5e-3a52-4f3e-9b8e-6d1f2c3a4b5c"

        def rule(m, p):
            return next(((perm, act) for mm, rx, perm, act in ri.PASS_RX if mm == m and rx.match(p)), None)
        for p in ("/api/v1/hypervisor", "/api/v1/storage/datastores", "/api/v1/storage/isos", "/api/v1/network/virtual",
                  "/api/v1/network/host", "/api/v1/host-devices", "/api/v1/vbios"):
            self.assertEqual(rule("GET", p), ("inventory.view", ""), p)
        self.assertEqual(rule("PATCH", f"/api/v1/vms/{u}"), ("vm.config", "vm.reconfigure"))
        self.assertEqual(rule("PUT", f"/api/v1/vms/{u}/autostart"), ("vm.config", "vm.autostart"))
        self.assertEqual(rule("POST", "/api/v1/vbios"), ("vm.config", "vm.vbios.upload"))
        self.assertIsNone(rule("PATCH", "/api/v1/host/settings"))
        self.assertIsNone(rule("DELETE", f"/api/v1/vms/{u}"))
        self.assertIsNone(rule("DELETE", "/api/v1/vbios/x.rom"))


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class MigrateFakeHostsTest(unittest.TestCase):
    """migrate.py against two fake LSX-VE hosts (tests/fake_host.py): native cold, live, and the OVA fallback."""

    @classmethod
    def setUpClass(cls):
        cls.procs = []

    @classmethod
    def tearDownClass(cls):
        for p in cls.procs:
            p.kill()
            p.wait()

    def host(self, name, nvms, *extra):
        import json as _j
        import time as _t
        import urllib.request as ur
        port = _free_port()
        p = subprocess.Popen([sys.executable, "-I", str(ROOT / "tests" / "fake_host.py"), str(port), name, str(nvms),
                              *extra], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                ur.urlopen(base + "/api/v1/public/info", timeout=1).read()
                break
            except OSError:
                _t.sleep(0.1)
        req = ur.Request(base + "/api/v1/host/management", _j.dumps({"console_name": "t"}).encode(),
                         {"Content-Type": "application/json", "Cookie": "lsxve_session=fake"}, method="POST")
        token = _j.loads(ur.urlopen(req).read())["token"]
        c = cl.HostClient("127.0.0.1", port, token=token, plain=True, timeout=30)
        c.label = name
        return c

    def vm(self, c, pred):
        for x in c.get("/api/v1/vms"):
            d = c.get(f"/api/v1/vms/{x['uuid']}")
            if pred(d):
                return d
        self.skipTest("no matching VM on the fake host")

    def test_native_cold_live_and_legacy(self):
        from lsxmc.inventory import migrate as m
        a, b = self.host("node01.t", 14), self.host("node02.t", 9)
        steps = []
        prog = lambda pct, msg: steps.append((pct, msg))  # noqa: E731

        # the plan: snapshots and devices block a live move, not a cold one
        db = self.vm(a, lambda d: d["snapshots"])
        pl = m.plan(a, b, db["uuid"])
        self.assertTrue(pl["native"])
        self.assertEqual(pl["snapshots"], 2)
        self.assertFalse(pl["blockers"]["cold"])
        self.assertTrue(any("snapshot" in x for x in pl["blockers"]["live"]))
        self.assertIn("RouterLAN", pl["target"]["networks"])

        # cold, two adapters on different networks, shut down first, ISO copied, same UUID kept
        gl = self.vm(a, lambda d: d.get("iso"))
        nets = ["RouterLAN", "VM Network"][:len(gl["hardware"]["nics"])]
        r = m.migrate(a, b, gl["uuid"], "datastore1", nets, prog, "cold", shutdown=True, power_on=True)
        self.assertEqual(r["mode"], "cold")
        self.assertEqual(r["uuid"], gl["uuid"])
        moved = b.get(f"/api/v1/vms/{gl['uuid']}")
        self.assertEqual([n["source"] for n in moved["hardware"]["nics"]], nets)
        self.assertEqual(moved["state"], "running")
        self.assertIn(gl["iso"], [i["name"] for i in b.get("/api/v1/storage/isos")])
        self.assertFalse(any(x["uuid"] == gl["uuid"] for x in a.get("/api/v1/vms")))

        # PCI device: must be mapped or removed; snapshots move along
        rt = self.vm(a, lambda d: d["hostdevs"])
        if rt["state"] != "shutoff":
            a.call("POST", f"/api/v1/vms/{rt['uuid']}/power/poweroff")
        hd = rt["hostdevs"][0]["id"]
        r = m.migrate(a, b, rt["uuid"], "ds1-zeus", ["VM Network"], prog, "cold",
                      hostdevs={hd: {"type": "pci", "address": "0000:41:00.0"}})
        self.assertEqual(b.get(f"/api/v1/vms/{r['uuid']}")["hostdevs"][0]["address"], "0000:41:00.0")
        if db["state"] != "shutoff":
            a.call("POST", f"/api/v1/vms/{db['uuid']}/power/poweroff")
        r = m.migrate(a, b, db["uuid"], "datastore1", ["VM Network"], prog, "cold", keep_source=True)
        self.assertNotEqual(r["uuid"], db["uuid"])
        self.assertEqual(len(b.get(f"/api/v1/vms/{r['uuid']}")["snapshots"]), 2)
        self.assertTrue(any(x["uuid"] == db["uuid"] for x in a.get("/api/v1/vms")))

        # live: a running VM without snapshots or devices
        lv = self.vm(a, lambda d: d["state"] == "running" and not d["snapshots"] and not d["hostdevs"]
                     and not any(x["name"] == d["name"] for x in b.get("/api/v1/vms")))
        with self.assertRaises(m.MigrationError):
            m.migrate(a, b, db["uuid"], "datastore1", ["VM Network"], prog, "live")
        r = m.migrate(a, b, lv["uuid"], "datastore1", ["VM Network"] * len(lv["hardware"]["nics"]), prog, "live")
        self.assertEqual(r["mode"], "live")
        self.assertEqual(b.get(f"/api/v1/vms/{lv['uuid']}")["state"], "running")
        self.assertFalse(any(x["uuid"] == lv["uuid"] for x in a.get("/api/v1/vms")))

        # an LSX-VE 1.3 target: no live, one network for all adapters, through an OVA
        old = self.host("node03.t", 2, "--legacy")
        self.assertEqual(m.migration_caps(old), {})
        pl = m.plan(b, old, lv["uuid"])
        self.assertFalse(pl["native"])
        self.assertTrue(pl["blockers"]["live"])
        with self.assertRaises(m.MigrationError):
            m.migrate(b, old, lv["uuid"], "datastore1", ["VM Network", "RouterLAN"], prog, "cold", shutdown=True)
        r = m.migrate(b, old, lv["uuid"], "datastore1", ["VM Network"], prog, "cold", shutdown=True)
        self.assertEqual(r["mode"], "ova")
        self.assertTrue(steps)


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


class RpmProgress(unittest.TestCase):
    """The update progress bar reads dnf's own output while the Rocky Linux packages install."""

    DNF = """Rocky Linux 9 - BaseOS                          2.1 MB/s | 2.4 MB     00:01
Dependencies resolved.
Transaction Summary
Upgrade  2 Packages
Total download size: 3.1 M
Downloading Packages:
(1/2): libcurl-7.76.1-44.el9_9.1.x86_64.rpm     1.5 MB/s | 284 kB     00:00
(2/2): kernel-core-5.14.0-741.29.1.el9_9.x86_64  12 MB/s |  20 MB     00:01
Running transaction check
Running transaction
  Preparing        :                                                        1/1
  Upgrading        : libcurl-7.76.1-44.el9_9.1.x86_64                       1/4
  Upgrading        : kernel-core-5.14.0-741.29.1.el9_9.x86_64               2/4
  Running scriptlet: kernel-core-5.14.0-741.29.1.el9_9.x86_64               2/4
  Cleanup          : libcurl-7.76.1-44.el9_9.x86_64                         3/4
  Cleanup          : kernel-core-5.14.0-741.28.1.el9_9.x86_64               4/4
  Verifying        : libcurl-7.76.1-44.el9_9.1.x86_64                       1/4
  Verifying        : kernel-core-5.14.0-741.29.1.el9_9.x86_64               4/4
Complete!"""

    def test_tracker_follows_dnf(self):
        from lsxmc.host import rpms
        t = rpms._Tracker(1)
        seen = []
        for line in self.DNF.splitlines():
            t.line(line)
            seen.append((rpms.progress()["percent"], rpms.progress()["phase"]))
        pcts = [p for p, _ in seen]
        self.assertEqual(pcts, sorted(pcts))                      # never goes back
        self.assertIn((25, "downloading"), seen)                  # 1 of 2 downloaded: 5 + 40/2
        self.assertIn((45, "downloading"), seen)
        self.assertIn((56, "installing"), seen)                   # 1 of 4 transaction steps
        self.assertEqual(seen[-2], (99, "verifying"))             # 100 only when dnf has finished
        p = rpms.progress()
        self.assertEqual((p["done"], p["total"]), (4, 4))

    def test_two_runs_share_the_bar(self):
        from lsxmc.host import rpms
        t = rpms._Tracker(2)                                      # dnf install, then dnf upgrade
        t.line("(2/2): htop-3.3.0-1.el9.x86_64.rpm  1 MB/s | 100 kB  00:00")
        self.assertEqual(rpms.progress()["percent"], 22)          # 45 % of the first half
        t.run += 1
        t.line("  Verifying        : x-1-1.el9.x86_64        3/3")
        self.assertEqual(rpms.progress()["percent"], 99)

    def test_upgrade_uses_streamed_dnf(self):
        from lsxmc.host import rpms
        calls = []

        def fake_stream(argv, on_line, timeout, unbuffered_python):
            calls.append((argv, unbuffered_python))
            for line in self.DNF.splitlines():
                on_line(line)
            return 0
        st = {"pending": [{"name": "libcurl", "arch": "x86_64", "evr": "7.76.1-44.el9_9.1", "installed": "7.76.1-44.el9_9"}],
              "count": 1, "missing": [], "kernel": None, "kernel_state": {"restart_needed": False}}
        done = {**st, "pending": [], "count": 0}
        with unittest.mock.patch.object(rpms.proc, "stream", fake_stream), \
                unittest.mock.patch.object(rpms, "status", side_effect=[st, done]):
            r = rpms.upgrade([], [])
        self.assertEqual(r["upgraded"], 1)
        self.assertEqual(calls[0][0][:3], ["/usr/bin/dnf", "-y", "--refresh"])
        self.assertNotIn("-q", calls[0][0])
        self.assertTrue(calls[0][1])
        p = rpms.progress()
        self.assertEqual((p["running"], p["percent"]), (False, 100))

    def test_stream_lines_and_errors(self):
        from lsxmc.common import proc
        exe = sys.executable
        with unittest.mock.patch.object(proc, "ALLOWED", {exe}):
            got = []
            proc.stream([exe, "-c", "print('a'); print('b')"], got.append, timeout=30)
            self.assertEqual(got, ["a", "b"])
            with self.assertRaises(proc.CommandError) as cm:
                proc.stream([exe, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"], got.append, timeout=30)
            self.assertIn("boom", str(cm.exception))
            with self.assertRaises(proc.CommandError) as cm:
                proc.stream([exe, "-c", "import time; time.sleep(30)"], got.append, timeout=1)
            self.assertIn("killed after", str(cm.exception))
        with self.assertRaises(PermissionError):
            proc.stream(["/bin/sh", "-c", "true"], got.append)


class HttpBodyLeftOnConnection(unittest.TestCase):
    """A request answered without reading its body must close the connection: the body bytes would otherwise
    be read as the next request on it (a desync a cross-site page could use)."""

    def _exchange(self, raw: bytes, max_body: int = 1024):
        import asyncio
        import tempfile as _tf
        from pathlib import Path as _P
        from lsxmc.api import httpd
        seen = []
        router = httpd.Router()

        async def echo(req):
            seen.append(req.path)
            return httpd.json_response({"ok": True})
        router.add("POST", "/api/v1/echo", echo, auth=False, csrf=False, max_body=max_body)
        router.add("GET", "/api/v1/probe", echo, auth=False, csrf=False)

        async def before(req, route):
            return None
        srv_obj = httpd.HTTPServer(router, _P(_tf.mkdtemp()), before)

        async def main():
            srv = await asyncio.start_server(srv_obj.handle_connection, "127.0.0.1", 0)
            port = srv.sockets[0].getsockname()[1]
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(raw)
            await w.drain()
            data = await asyncio.wait_for(r.read(), 10)      # until the server closes the connection
            w.close()
            srv.close()
            await srv.wait_closed()
            return data
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(main()), seen
        finally:
            loop.close()

    def _post(self, path: bytes, body: bytes) -> bytes:
        return (b"POST " + path + b" HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % len(body) + body)

    inner = b"GET /api/v1/probe HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"

    def test_refused_bodies_close_the_connection(self):
        for path, max_body in ((b"/api/v1/nope", 1024), (b"/index.html", 1024), (b"/api/v1/echo", 10)):
            with self.subTest(path=path):
                data, seen = self._exchange(self._post(path, self.inner), max_body)
                self.assertEqual(data.count(b"HTTP/1.1 "), 1, data)
                self.assertIn(b"Connection: close", data)
                self.assertNotIn("/api/v1/probe", seen)

    def test_read_body_keeps_the_connection(self):
        data, seen = self._exchange(self._post(b"/api/v1/echo", b"{}") + self.inner)
        self.assertEqual(data.count(b"HTTP/1.1 200"), 2, data)
        self.assertEqual(seen, ["/api/v1/echo", "/api/v1/probe"])



class UpdateChannel(unittest.TestCase):
    """Release / beta (Manage > Update): which manifest is offered, and what stays on the host."""

    def setUp(self):
        import tempfile
        from unittest import mock
        import urllib.error
        from lsxmc.host import update
        self.u = update
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = {}
        self.web = {update.UPDATE_URL: self.rel("5.0.0", "20261201-1000")}
        self.asked = []

        def fetch(url):
            self.asked.append(url)
            m = self.web.get(url)
            if isinstance(m, Exception):
                raise m
            if m is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
            return m
        for name, new in (("CHANNEL_FILE", Path(tmp.name) / "update-channel.json"), ("CACHE_FILE", Path(tmp.name) / "c.json"),
                          ("INSTALL_FILE", Path(tmp.name) / "install.json"), ("HISTORY_FILE", Path(tmp.name) / "h.json"),
                          ("__version__", "5.0.0"), ("__build__", "20261201-1000"), ("_fetch", fetch)):
            p = mock.patch.object(update, name, new)
            p.start()
            self.addCleanup(p.stop)
        d = update.is_newer.__defaults__                  # bound to the running version when the module was loaded
        update.is_newer.__defaults__ = ("5.0.0", "20261201-1000")
        self.addCleanup(setattr, update.is_newer, "__defaults__", d)
        p = mock.patch.object(update.config, "load", lambda: self.cfg)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def rel(version, build):
        from lsxmc import PRODUCT
        return {"product": PRODUCT, "version": version, "build": build, "changes": [{"version": version, "build": build, "text": "New."}],
                "package": {"url": f"https://x.example/lsx-mc-update-{version}.tar.gz", "sha256": "a" * 64, "size": 10}}

    def test_release_channel_never_asks_for_betas(self):
        self.web[self.u.BETA_URL] = self.rel("5.1.0", "20261210-1000")
        st = self.u.check()
        self.assertEqual((st["channel"], st["available"], self.asked), ("release", False, [self.u.UPDATE_URL]))

    def test_beta_takes_the_newer_one(self):
        self.u.set_channel("beta")
        self.assertEqual(self.u.check()["latest"]["channel"], "release")         # no beta published: 404 is no error
        self.assertIsNone(self.u.status()["error"])
        self.web[self.u.BETA_URL] = self.rel("5.1.0", "20261210-1000")
        st = self.u.check()
        self.assertEqual((st["latest"]["version"], st["latest"]["channel"], st["installable"]), ("5.1.0", "beta", True))
        self.web[self.u.UPDATE_URL] = self.rel("5.1.0", "20261212-1000")         # the final release: later build
        self.assertEqual(self.u.check()["latest"]["channel"], "release")
        self.web[self.u.BETA_URL] = self.rel("4.9.0", "20261220-1000")           # an old beta is never offered
        self.assertEqual(self.u.check()["latest"]["build"], "20261212-1000")
        self.web[self.u.BETA_URL] = OSError("timed out")                         # any other failure is shown
        st = self.u.check()
        self.assertEqual((st["error"], st["available"]), ("timed out", False))

    def test_back_to_release_keeps_the_installed_beta(self):
        self.u.set_channel("beta")
        self.u.INSTALL_FILE.write_text(json.dumps({"version": "5.0.0", "build": "20261201-1000", "channel": "beta", "installed": 1}))
        self.web[self.u.UPDATE_URL] = self.rel("4.8.0", "20261101-1000")
        self.u.set_channel("release")
        st = self.u.check()
        self.assertEqual((st["channel"], st["available"], st["beta_installed"]), ("release", False, True))
        self.web[self.u.UPDATE_URL] = self.rel("5.0.0", "20261203-1000")         # same version, later build
        st = self.u.check()
        self.assertTrue(st["available"])
        self.assertEqual([c["version"] for c in st["changes"]], ["5.0.0"])
        self.web[self.u.UPDATE_URL] = self.rel("5.0.0", "20261201-1000")         # the beta itself was released
        st = self.u.check()
        self.assertEqual((st["available"], st["beta_installed"]), (False, False))

    def test_own_source_has_no_channels(self):
        self.u.set_channel("beta")
        self.cfg["update_url"] = "https://mirror.example/latest.json"
        self.assertEqual((self.u.channel(), self.u.channel_selectable()), ("release", False))
        with self.assertRaises(self.u.UpdateError):
            self.u.set_channel("beta")
        self.cfg.clear()
        with self.assertRaises(self.u.UpdateError):
            self.u.set_channel("nightly")
        self.u.CHANNEL_FILE.write_text("broken")
        self.assertEqual(self.u.channel(), "release")

    def test_build_manifest_is_accepted(self):
        sys.path.insert(0, str(ROOT / "build"))
        import manifest
        m = manifest.manifest()
        self.assertEqual(m["product"], "LSX-VE Management Console")      # the only name consoles up to 1.3.7 accept
        for name in (m["product"], "LSX-MC"):
            self.assertEqual(self.u.parse_manifest(dict(m, product=name))["version"], m["version"])
        with self.assertRaises(self.u.UpdateError):
            self.u.parse_manifest(dict(m, product="LSX-VE"))

    def test_publish_version_numbers(self):
        sys.path.insert(0, str(ROOT / "build"))
        import publish
        publish.check_number("1.7.0", True)
        publish.check_number("1.7.1", False)
        for version, release in (("1.7.1", True), ("1.7.0", False)):
            with self.assertRaises(SystemExit):
                publish.check_number(version, release)

    def test_publish_beta_manifest(self):
        sys.path.insert(0, str(ROOT / "build"))
        import manifest
        import publish
        m = dict(self.rel("5.1.0", "20261210-1000"))
        m["package"] = dict(m["package"], url=f"{manifest.RAW}/lsx-mc-update-5.1.0.tar.gz")
        b = publish.beta_manifest(m)
        self.assertEqual(b["package"]["url"].rsplit("/", 1)[0], self.u.BETA_URL.rsplit("/", 1)[0])
        self.assertEqual(self.u.parse_manifest(b)["package"]["file"], "lsx-mc-update-5.1.0.tar.gz")
        self.assertEqual(m["package"]["url"].rsplit("/", 1)[0], manifest.RAW)      # the release manifest is not touched


if __name__ == "__main__":
    unittest.main(verbosity=1)
