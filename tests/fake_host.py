# SPDX-License-Identifier: GPL-2.0-only
"""A stand-in LSX-VE host for developing the console without a hypervisor (plain HTTP, dev only).

    python tests/fake_host.py 9001 esx-a 21     # port, host name, number of VMs

Start the console with LSXMC_DEV=1 LSXMC_DEV_PLAIN_HOSTS=1 and add the host 127.0.0.1 port 9001,
user admin, password admin. It answers the parts of the LSX-VE API the console uses, with the same shapes.
"""
from __future__ import annotations

import json
import random
import secrets
import sys
import time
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
STATE = {"token": "", "console": None, "maintenance": False, "tasks": []}
VMS = []
for i in range(NVMS):
    o = OSES[i % len(OSES)]
    VMS.append({"uuid": str(uuid.UUID(int=rnd.getrandbits(128))), "name": f"{NAME[:6]}-{WORDS[i % len(WORDS)]}",
                "state": "running" if rnd.random() > 0.2 else "shutoff", "vcpus": rnd.choice([1, 2, 4, 6, 8]),
                "memory_mib": rnd.choice([1024, 2048, 4096, 8192, 16384]), "os_type": o[0], "os_variant": o[1],
                "os_name": o[2], "firmware": "efi", "template": False, "autostart": True, "persistent": True,
                "description": "", "created_by": "admin", "disk_count": 1, "nic_count": 1, "has_snapshots": False,
                "ip": f"192.168.10.{100 + i}"})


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
        if p == "/api/v1/host/maintenance":
            return self.send(200, {"enabled": STATE["maintenance"], "running_vms": [], "running_cts": []})
        if p == "/api/v1/host/update":
            return self.send(200, {"enabled": True, "available": False, "checked": time.time() - 600, "latest": None,
                                   "error": None, "reboot_pending": False, "lsxve_available": False,
                                   "rpm_updates": {"count": 0}})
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
        return self.err(404, f"no route {p}", "not_found")

    def do_PUT(self):
        p = self.path.split("?")[0]
        b = self.body()
        if not self.authed():
            return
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
        return self.err(404, f"no route {p}", "not_found")


if __name__ == "__main__":
    print(f"fake LSX-VE host {NAME} on http://127.0.0.1:{PORT} ({NVMS} VMs)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
