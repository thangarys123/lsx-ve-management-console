# SPDX-License-Identifier: GPL-2.0-only
"""A stand-in LSX-VE host for developing the console without a hypervisor (plain HTTP, dev only).

    python tests/fake_host.py 9001 esx-a 21     # port, host name, number of VMs

Start the console with LSXMC_DEV=1 LSXMC_DEV_PLAIN_HOSTS=1 and add the host 127.0.0.1 port 9001,
user admin, password admin. It answers the parts of the LSX-VE API the console uses, with the same shapes.
"""
from __future__ import annotations

import json
import random
import re
import secrets
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9001
NAME = sys.argv[2] if len(sys.argv) > 2 else "esx-dev"
NVMS = int(sys.argv[3]) if len(sys.argv) > 3 else 8
rnd = random.Random(PORT)
STARTED = time.time()
OSES = [("windows", "win2k16", "Microsoft Windows Server 2016"), ("linux", "rocky9", "Rocky Linux 9"),
        ("linux", "debian12", "Debian 12"), ("windows", "win11", "Microsoft Windows 11"),
        ("linux", "ubuntu24.04", "Ubuntu 24.04")]
WORDS = ["data-collector", "database", "evidence", "ad", "mailserver", "frigate", "gitlab", "grafana",
         "home-assistant", "kamarad", "node-hdd", "web-db", "router", "vcenter", "webhosting", "weby", "windows-ad",
         "customer1", "windows-node", "windows-wks", "backup", "proxy", "dns", "monitoring"]
STATE = {"token": "", "console": None, "maintenance": False, "tasks": [], "checked": None, "history": []}
FILES = {"datastore1": {}, "ds1-zeus": {}}      # datastore -> {file name: bytes} (OVAs of migrations)
VMS = []
for i in range(NVMS):
    o = OSES[i % len(OSES)]
    VMS.append({"uuid": str(uuid.UUID(int=rnd.getrandbits(128))), "name": f"{NAME[:6]}-{WORDS[i % len(WORDS)]}",
                "state": "running" if rnd.random() > 0.2 else "shutoff", "vcpus": rnd.choice([1, 2, 4, 6, 8]),
                "memory_mib": rnd.choice([1024, 2048, 4096, 8192, 16384]), "os_type": o[0], "os_variant": o[1],
                "os_name": o[2], "firmware": "efi", "template": False, "autostart": True, "persistent": True,
                "description": "", "created_by": "admin", "disk_count": 1, "nic_count": 1, "has_snapshots": False,
                "ip": f"192.168.10.{100 + i}"})


def update_state():
    # a host on an even port (the second dev host, 9002) has an LSX-VE update and Rocky Linux packages waiting
    avail = PORT % 2 == 0
    return {"enabled": True, "available": avail, "checked": STATE["checked"] or time.time() - 6 * 3600,
            "latest": {"version": "1.3.1", "build": "20261203-0900"} if avail else None, "error": None,
            "reboot_pending": False, "lsxve_available": avail,
            "rpm_updates": {"count": 12 if avail else 0, "kernel": "5.14.0-741.28.1.el9_9" if avail else None}}


def vm_stats(vm):
    if vm["state"] != "running":
        return {}
    return {"cpu_pct": round(rnd.random() * 30, 1), "mem_used": vm["memory_mib"] * 1048576 * rnd.uniform(.2, .9),
            "mem_total": vm["memory_mib"] * 1048576}


def summary():
    cur = {"cpu": round(10 + rnd.random() * 40, 1), "mem_used": int(96e9 + rnd.random() * 20e9), "mem_total": int(137e9)}
    return {"hostname": NAME, "product": "LSX-VE", "version": "1.3.0", "build": "20261202-0800",
            "cpu": {"model": "Intel(R) Xeon(R) CPU E5-2630L v3 @ 1.80GHz", "vendor": "GenuineIntel", "sockets": 2,
                    "cores": 16, "threads": 32, "mhz": 1800, "virtualization": "Intel VT-x"},
            "memory": {"total": int(137e9), "available": int(10e9), "used": int(127e9)},
            "dmi": {"sys_vendor": "Dell Inc.", "product_name": "PowerEdge R630", "bios_version": "2.19.0"},
            "firmware": "uefi", "kernel": "5.14.0-611.el9.x86_64", "os": {"PRETTY_NAME": "LSX-VE 1.3.0"},
            "uptime": time.time() - STARTED + 21 * 86400, "boot_time": STARTED - 21 * 86400,
            "management": {"interface": "br0", "ipv4": [f"127.0.0.1/24"], "ipv6": [], "gateway": "192.168.1.1"},
            "hypervisor": {"available": True}, "vms": {"running": sum(v["state"] == "running" for v in VMS),
                                                      "stopped": sum(v["state"] != "running" for v in VMS), "paused": 0, "templates": 0},
            "storage": {"capacity": int(16.4e12), "used": int(7.3e12), "free": int(9.1e12), "datastores": 3},
            "health": "normal", "sensors_count": 12, "current": cur}


def vm_detail(vm):
    return {**vm, **vm_stats(vm), "hardware": {
        "disks": [{"target": "sda", "bus": "sata", "path": f"/lsxve/datastores/datastore1/{vm['name']}/{vm['name']}.qcow2",
                   "format": "qcow2", "capacity": 68 * 1024 ** 3, "allocation": 28 * 1024 ** 3, "datastore": "datastore1"}],
        "cdroms": [], "nics": [{"mac": "52:54:00:12:34:%02x" % (VMS.index(vm)), "model": "virtio", "network": "VM Network",
                                "link": "up"}],
        "firmware": "efi", "secure_boot": False, "tpm": False, "machine": "pc-q35-rhel9.6.0", "domain_type": "kvm",
        "boot_order": ["hd"], "usb_controllers": [], "serials": []},
        "guest_ips": [{"interface": "eth0", "address": vm["ip"], "prefix": 24, "link_local": False}] if vm["state"] == "running" else [],
        "guest": {"agent": "connected" if vm["state"] == "running" else None, "hostname": vm["name"] + ".lab.local",
                  "os_name": vm["os_name"], "os_version": "", "kernel": None},
        "snapshots": [], "pending_restart": False, "console": {"type": "vnc", "available": vm["state"] == "running"}}


def task(kind, desc, target, name, work=None, seconds=3.0):
    """A host task that runs for ``seconds`` with progress; work() runs at the end, its dict is the result."""
    t = {"id": secrets.token_hex(8), "kind": kind, "description": desc, "target": target, "target_name": name,
         "username": "lsxmc", "state": "running", "progress": 0, "message": "", "created": time.time(),
         "started": time.time(), "finished": None, "result": None}
    STATE["tasks"].append(t)

    def run():
        steps = max(1, int(seconds * 2))
        for i in range(steps):
            time.sleep(seconds / steps)
            t["progress"] = int(100 * (i + 1) / (steps + 1))
        try:
            t["result"] = work() if work else None
            t.update(state="success", progress=100, message=(t["result"] or {}).get("message", "Completed"))
        except Exception as e:  # noqa: BLE001
            t.update(state="error", message=str(e))
        t["finished"] = time.time()
    threading.Thread(target=run, daemon=True).start()
    return t


def slug(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")[:63] or "vm"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def err(self, code, msg, c="error"):
        self.send(code, {"error": {"code": c, "message": msg}})

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def authed(self):
        a = self.headers.get("Authorization", "")
        if a.startswith("Bearer ") and STATE["token"] and a[7:] == STATE["token"]:
            return True
        if "lsxve_session=fake" in (self.headers.get("Cookie") or ""):
            return True
        self.err(401, "Authentication required", "unauthenticated")
        return False

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/api/v1/public/info":
            return self.send(200, {"product": "LSX-VE", "version": "1.3.0", "build": "20261202-0800", "hostname": NAME})
        if not self.authed():
            return
        if p == "/api/v1/host/summary":
            return self.send(200, summary())
        if p == "/api/v1/vms":
            return self.send(200, [{**v, **vm_stats(v)} for v in VMS])
        if p.startswith("/api/v1/vms/"):
            u = p.split("/")[4]
            vm = next((v for v in VMS if v["uuid"] == u), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            if p.endswith("/snapshots"):
                return self.send(200, [])
            return self.send(200, vm_detail(vm))
        if p == "/api/v1/containers":
            return self.send(200, [{"name": f"{NAME}-ct1", "state": "running", "ips": ["192.168.10.250"], "memory_mib": 512}])
        if p == "/api/v1/storage/datastores":
            return self.send(200, [
                {"name": "datastore1", "type": "dir", "active": True, "capacity": int(7.9e12), "allocation": int(3.1e12),
                 "available": int(4.8e12), "volumes": 14, "is_iso_library": False},
                {"name": "ds1-zeus", "type": "netfs", "active": True, "capacity": int(8.5e12), "allocation": int(4.2e12),
                 "available": int(4.3e12), "volumes": 9, "is_iso_library": False, "source_host": "10.0.0.20",
                 "source_path": "/export/zeus"},
                {"name": "iso", "type": "dir", "active": True, "capacity": 1, "allocation": 0, "available": 1,
                 "is_iso_library": True}])
        if p == "/api/v1/network/portgroups":
            return self.send(200, [{"name": "VM Network", "vswitch": "vSwitch0", "vlan": 0},
                                   {"name": "RouterLAN", "vswitch": "vSwitch1", "vlan": 20}])
        if p == "/api/v1/alarms":
            return self.send(200, {"alarms": [] if PORT % 2 else [
                {"id": "host_memory:host", "name": "Host memory usage", "severity": "warning", "object": "host",
                 "message": "Host memory usage 92%", "since": time.time() - 3600, "acknowledged": False}],
                "settings": {}})
        if p == "/api/v1/tasks":
            return self.send(200, STATE["tasks"][-30:][::-1])
        if p.startswith("/api/v1/tasks/"):
            t = next((x for x in STATE["tasks"] if x["id"] == p.split("/")[4]), None)
            return self.send(200, t) if t else self.err(404, "no such task", "not_found")
        m = re.match(r"^/api/v1/storage/datastores/([^/]+)/(volumes|files/(.+))$", p)
        if m:
            ds = urllib.parse.unquote(m.group(1))
            if ds not in FILES:
                return self.err(404, f"no datastore {ds}", "not_found")
            if m.group(2) == "volumes":
                return self.send(200, [{"name": n, "capacity": len(b), "allocation": len(b), "format": "raw",
                                        "path": f"/lsxve/datastores/{ds}/{n}", "used_by": []}
                                       for n, b in sorted(FILES[ds].items())])
            name = urllib.parse.unquote(m.group(3))
            data = FILES[ds].get(name)
            if data is None:
                return self.err(404, f"File {name} not found in datastore {ds}", "not_found")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            for i in range(0, len(data), 1 << 20):
                self.wfile.write(data[i:i + (1 << 20)])
                time.sleep(0.05)
            return None
        if p == "/api/v1/host/update/history":
            return self.send(200, STATE["history"])
        if p == "/api/v1/host/maintenance":
            return self.send(200, {"enabled": STATE["maintenance"], "running_vms": [], "running_cts": []})
        if p == "/api/v1/host/update":
            return self.send(200, update_state())
        if p == "/api/v1/host/management":
            return self.send(200, {"managed": bool(STATE["console"]), **(STATE["console"] or {})})
        return self.err(404, f"no route {p}", "not_found")

    def do_POST(self):
        p = self.path.split("?")[0]
        b = self.body()
        if p == "/api/v1/auth/login":
            if b.get("username") == "admin" and b.get("password") == "admin":
                return self.send(200, {"user": {"username": "admin", "permissions": ["security.manage", "host.view"]},
                                       "csrf": "x"}, {"Set-Cookie": "lsxve_session=fake; Path=/; HttpOnly"})
            return self.err(401, "Invalid user name or password", "invalid_credentials")
        if not self.authed():
            return
        if p == "/api/v1/auth/logout":
            return self.send(200, {"ok": True})
        if p == "/api/v1/host/management":
            STATE["token"] = secrets.token_urlsafe(32)
            STATE["console"] = {"console_name": b.get("console_name"), "console_url": b.get("console_url")}
            return self.send(200, {"token": STATE["token"], "user": "lsxmc", "version": "1.3.0"})
        if p.startswith("/api/v1/vms/") and "/power/" in p:
            u, action = p.split("/")[4], p.split("/")[6]
            vm = next((v for v in VMS if v["uuid"] == u), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            vm["state"] = {"start": "running", "resume": "running", "reboot": "running", "reset": "running",
                           "suspend": "paused"}.get(action, "shutoff")
            t = {"id": secrets.token_hex(8), "kind": "vm.power", "description": f"{action} {vm['name']}",
                 "target": u, "target_name": vm["name"], "username": "lsxmc", "state": "success", "progress": 100,
                 "message": "", "created": time.time(), "started": time.time(), "finished": time.time()}
            STATE["tasks"].append(t)
            return self.send(202, t)
        if p == "/api/v1/host/update/check":
            time.sleep(1.5)
            STATE["checked"] = time.time()
            return self.send(200, update_state())
        if p.startswith("/api/v1/vms/") and p.endswith("/export"):
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            if vm["state"] != "shutoff":
                return self.err(409, "Power off the virtual machine before exporting it", "conflict")
            ds = b.get("datastore")
            ova = slug(vm["name"]) + ".ova"
            if ova in FILES.get(ds, {}):
                return self.err(409, f"{ova} already exists in {ds}; delete it first", "conflict")

            def work():
                FILES[ds][ova] = secrets.token_bytes(6 * 1048576)      # 6 MiB stands in for the OVA
                return {"message": f"Exported to [{ds}] {ova}"}
            return self.send(202, task("vm.export", f"Export {vm['name']} to OVA", f"vm:{vm['uuid']}", vm["name"], work, 4))
        if p == "/api/v1/vms/import":
            ds, src = b.get("datastore"), b.get("file")
            if src not in FILES.get(ds, {}):
                return self.err(404, f"{src} not found in {ds}", "not_found")
            if any(v["name"] == b.get("name") for v in VMS):
                return self.err(409, f"A virtual machine named '{b.get('name')}' already exists", "conflict")

            def work():
                vm = {"uuid": str(uuid.uuid4()), "name": b["name"], "state": "running" if b.get("power_on") else "shutoff",
                      "vcpus": b["vcpus"], "memory_mib": b["memory_mib"], "os_type": b.get("os_type", "linux"),
                      "os_variant": b.get("os_variant", ""), "os_name": b.get("os_variant") or b.get("os_type", ""),
                      "firmware": "efi" if b.get("firmware") == "uefi" else "bios", "template": False,
                      "autostart": bool(b.get("autostart")), "persistent": True, "description": b.get("description", ""),
                      "created_by": "lsxmc", "disk_count": 1, "nic_count": b.get("nic_count", 1), "has_snapshots": False,
                      "ip": f"192.168.10.{200 + len(VMS)}", "datastore": b.get("target_datastore"), "network": b.get("network")}
                VMS.append(vm)
                return {"uuid": vm["uuid"], "message": f"Imported {src} as {b['name']} (1 disk(s))"}
            return self.send(202, task("vm.import", f"Import {src} as virtual machine {b.get('name')}",
                                       f"vm:{b.get('name')}", b.get("name"), work, 5))
        return self.err(404, f"no route {p}", "not_found")

    def do_PUT(self):
        p = self.path.split("?")[0]
        if not self.authed():
            return
        m = re.match(r"^/api/v1/storage/datastores/([^/]+)/files/(.+)$", p)
        if m:
            ds, name = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
            n = int(self.headers.get("Content-Length") or 0)
            if ds not in FILES:
                return self.err(404, f"no datastore {ds}", "not_found")
            if name in FILES[ds]:
                return self.err(409, f"A file named {name} already exists in {ds}", "conflict")
            data = bytearray()
            while len(data) < n:
                chunk = self.rfile.read(min(1 << 20, n - len(data)))
                if not chunk:
                    return self.err(400, "Upload failed: client disconnected", "upload_failed")
                data += chunk
            FILES[ds][name] = bytes(data)
            return self.send(201, {"name": name, "size": n, "task": secrets.token_hex(8)})
        b = self.body()
        if p == "/api/v1/host/maintenance":
            STATE["maintenance"] = bool(b.get("enabled"))
            return self.send(200, {"enabled": STATE["maintenance"]})
        return self.err(404, f"no route {p}", "not_found")

    def do_DELETE(self):
        p = self.path.split("?")[0]
        if not self.authed():
            return
        if p == "/api/v1/host/management":
            STATE["token"], STATE["console"] = "", None
            return self.send(200, {"managed": False})
        m = re.match(r"^/api/v1/storage/datastores/([^/]+)/volumes/(.+)$", p)
        if m:
            ds, name = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
            if FILES.get(ds, {}).pop(name, None) is None:
                return self.err(404, f"no volume {name}", "not_found")
            return self.send(200, {"message": f"Volume {name} deleted"})
        if p.startswith("/api/v1/vms/"):
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            return self.send(202, task("vm.delete", f"Delete virtual machine {vm['name']}", f"vm:{vm['uuid']}", vm["name"],
                                       lambda: VMS.remove(vm) or {"message": f"{vm['name']} deleted"}, 2))
        return self.err(404, f"no route {p}", "not_found")


if __name__ == "__main__":
    print(f"fake LSX-VE host {NAME} on http://127.0.0.1:{PORT} ({NVMS} VMs)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
