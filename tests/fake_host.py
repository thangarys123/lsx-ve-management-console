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
LEGACY = "--legacy" in sys.argv          # behave like LSX-VE 1.3.0: no native migration (OVA route only)
VERSION = "1.3.0" if LEGACY else "1.4.0"
rnd = random.Random(PORT)
STARTED = time.time()
INCOMING = {}                            # incoming migrations (target side)
OSES = [("windows", "win2k16", "Microsoft Windows Server 2016"), ("linux", "rocky9", "Rocky Linux 9"),
        ("linux", "debian12", "Debian 12"), ("windows", "win11", "Microsoft Windows 11"),
        ("linux", "ubuntu24.04", "Ubuntu 24.04")]
WORDS = ["data-collector", "database", "evidence", "ad", "mailserver", "frigate", "gitlab", "grafana",
         "home-assistant", "kamarad", "node-hdd", "web-db", "router", "vcenter", "webhosting", "weby", "windows-ad",
         "customer1", "windows-node", "windows-wks", "backup", "proxy", "dns", "monitoring"]
STATE = {"token": "", "console": None, "maintenance": False, "tasks": [], "checked": None, "history": []}
FILES = {"datastore1": {}, "ds1-zeus": {}, "iso": {}}   # datastore -> {file name: bytes} (disks, OVAs, ISOs)
if PORT % 2:
    FILES["iso"]["rocky-9.6-x86_64-minimal.iso"] = secrets.token_bytes(3 * 1048576)
VMS = []
for i in range(NVMS):
    o = OSES[i % len(OSES)]
    w = WORDS[i % len(WORDS)]
    VMS.append({"uuid": str(uuid.UUID(int=rnd.getrandbits(128))), "name": f"{NAME[:6]}-{w}",
                "state": "running" if rnd.random() > 0.2 else "shutoff", "vcpus": rnd.choice([1, 2, 4, 6, 8]),
                "memory_mib": rnd.choice([1024, 2048, 4096, 8192, 16384]), "os_type": o[0], "os_variant": o[1],
                "os_name": o[2], "firmware": "efi", "template": False, "autostart": True, "persistent": True,
                "description": "", "created_by": "admin", "disk_count": 1, "nic_count": 2 if i % 2 == 0 else 1,
                "has_snapshots": w == "database", "ip": f"192.168.10.{100 + i}",
                "snapshots": [{"name": "before-upgrade", "parent": None, "created": int(time.time()) - 86400 * 9},
                              {"name": "after-upgrade", "parent": "before-upgrade", "created": int(time.time()) - 86400}]
                if w == "database" else [],
                "hostdevs": [{"type": "pci", "address": "0000:03:00.0", "id": "pci:0000:03:00.0",
                              "name": "Intel Corporation I350 Gigabit Network Connection", "ids": "8086:1521",
                              "gpu": False, "present": True}] if w == "router" else [],
                "iso": "rocky-9.6-x86_64-minimal.iso" if w == "gitlab" and PORT % 2 else None,
                "networks": ["VM Network", "RouterLAN"] if i % 2 == 0 else ["VM Network"]})


HV_INFO = {"host_threads": 32, "host_memory_mib": 131072, "host_mhz": 1800,
           "os_types": {"linux": "Linux", "windows": "Microsoft Windows", "other": "Other"},
           "os_catalog": [{"id": o[1], "label": o[2], "family": o[0]} for o in OSES],
           "disk_buses": ["virtio", "scsi", "sata"], "nic_models": ["virtio", "e1000e", "rtl8139"],
           "video_models": ["virtio", "vga", "bochs"]}


def nics_of(vm):
    base = VMS.index(vm) if vm in VMS else 0
    return [{"mac": vm.get("macs", {}).get(j) or "52:54:00:%02x:%02x:%02x" % (PORT % 256, base, j), "model": "virtio",
             "type": "network", "source": net, "network": net, "link": "up"}
            for j, net in enumerate(vm.get("networks") or ["VM Network"])]


def disk_file(vm):
    """The VM's disk in datastore1 (created on demand: a few MiB stand in for the qcow2 file)."""
    name = vm.get("disk_file") or f"{slug(vm['name'])}_0.qcow2"
    vm["disk_file"] = name
    ds = vm.get("datastore") or "datastore1"
    if name not in FILES.setdefault(ds, {}):
        FILES[ds][name] = secrets.token_bytes(5 * 1048576)
    return ds, name


CHANNEL = {"value": "release"}


def update_state():
    # a host on an even port (the second dev host, 9002) has an LSX-VE update and Rocky Linux packages waiting
    avail = PORT % 2 == 0
    repo = "https://github.com/thangarys123/lsx-ve"
    return {"enabled": True, "available": avail, "checked": STATE["checked"] or time.time() - 6 * 3600,
            "next_check": time.time() + 3 * 3600, "schedule": "daily at 17:00", "installable": True,
            "source": "https://raw.githubusercontent.com/thangarys123/lsx-ve/releases/latest.json",
            "version": VERSION, "build": "20261202-2216", "hostname": NAME,
            "latest": {"version": "1.4.1", "build": "20261203-0900", "released": "2026-12-03",
                       "notes": repo + "/blob/main/CHANGELOG.md", "url": repo,
                       "package": {"size": 657408}} if avail else None, "error": None,
            "changes": [{"version": "1.4.1", "text": "Live migration: progress shows the remaining memory; fixes."}]
            if avail else [],
            "current_notes": {"version": VERSION, "text": "VMs move between hosts natively, powered off or live."},
            "reboot_pending": False, "lsxve_available": avail,
            **({} if LEGACY else {"channel": CHANNEL["value"], "channel_selectable": True, "beta_installed": False}),
            "rpm_updates": {"count": 12 if avail else 0, "updates": 12 if avail else 0, "missing": [],
                            "kernel": "5.14.0-741.28.1.el9_9" if avail else None,
                            "pending": [{"name": n} for n in ("kernel", "openssl-libs", "glibc", "systemd", "curl")]
                            if avail else []}}


def vm_stats(vm):
    if vm["state"] != "running":
        return {}
    return {"cpu_pct": round(rnd.random() * 30, 1), "mem_used": vm["memory_mib"] * 1048576 * rnd.uniform(.2, .9),
            "mem_total": vm["memory_mib"] * 1048576}


def summary():
    cur = {"cpu": round(10 + rnd.random() * 40, 1), "mem_used": int(96e9 + rnd.random() * 20e9), "mem_total": int(137e9)}
    return {"hostname": NAME, "product": "LSX-VE", "version": VERSION, "build": "20261202-0800",
            "cpu": {"model": "Intel(R) Xeon(R) CPU E5-2630L v3 @ 1.80GHz", "vendor": "GenuineIntel", "sockets": 2,
                    "cores": 16, "threads": 32, "mhz": 1800, "virtualization": "Intel VT-x"},
            "memory": {"total": int(137e9), "available": int(10e9), "used": int(127e9)},
            "dmi": {"sys_vendor": "Dell Inc.", "product_name": "PowerEdge R630", "bios_version": "2.19.0"},
            "firmware": "uefi", "kernel": "5.14.0-611.el9.x86_64", "os": {"PRETTY_NAME": f"LSX-VE {VERSION}"},
            "uptime": time.time() - STARTED + 21 * 86400, "boot_time": STARTED - 21 * 86400,
            "management": {"interface": "br0", "ipv4": [f"127.0.0.1/24"], "ipv6": [], "gateway": "192.168.1.1"},
            "hypervisor": {"available": True}, "vms": {"running": sum(v["state"] == "running" for v in VMS),
                                                      "stopped": sum(v["state"] != "running" for v in VMS), "paused": 0, "templates": 0},
            "storage": {"capacity": int(16.4e12), "used": int(7.3e12), "free": int(9.1e12), "datastores": 3},
            "health": "normal", "sensors_count": 12, "current": cur}


def vm_detail(vm):
    ds = vm.get("datastore") or "datastore1"
    return {**vm, **vm_stats(vm), "hardware": {
        "disks": [{"target": "sda", "bus": "sata", "path": f"/lsxve/datastores/{ds}/{slug(vm['name'])}_0.qcow2",
                   "format": "qcow2", "capacity": 68 * 1024 ** 3, "allocation": 28 * 1024 ** 3, "datastore": ds}],
        "cdroms": [{"target": "sdc", "iso": vm["iso"], "path": f"/lsxve/iso/{vm['iso']}"}] if vm.get("iso") else [],
        "nics": nics_of(vm),
        "firmware": "efi", "secure_boot": False, "tpm": True, "machine": "pc-q35-rhel9.6.0", "domain_type": "kvm",
        "boot_order": ["hd"], "usb_controllers": [], "serials": []},
        "guest_ips": [{"interface": "eth0", "address": vm["ip"], "prefix": 24, "link_local": False}] if vm["state"] == "running" else [],
        "guest": {"agent": "connected" if vm["state"] == "running" else None, "hostname": vm["name"] + ".lab.local",
                  "os_name": vm["os_name"], "os_version": "", "kernel": None},
        "config": {"vcpus": vm["vcpus"], "memory_mib": vm["memory_mib"], "boot_order": ["disk", "cdrom"]},
        "resources": vm.get("resources") or {"cpu_shares": 1000 * vm["vcpus"], "cpu_hotadd": False, "mem_locked": False,
                                            "mem_hotadd": False, "video": {"model": "virtio", "vram_mib": 16}},
        "autostart_cfg": vm.get("autostart_cfg") or {"enabled": vm["autostart"], "order": 0, "start_delay": -1,
                                                     "stop_delay": -1, "stop_action": "", "wait_heartbeat": False},
        "sound": {"enabled": False},
        "snapshots": vm.get("snapshots") or [], "hostdevs": vm.get("hostdevs") or [], "pending_restart": False,
        "console": {"type": "vnc", "available": vm["state"] == "running"}}


def package(vm, mode, with_state):
    """GET /api/v1/vms/{uuid}/migration (LSX-VE 1.4.0), with the shapes of the real host."""
    ds, fname = disk_file(vm)
    size = len(FILES[ds][fname])
    snaps = [{**s, "xml": f"<domainsnapshot><name>{s['name']}</name></domainsnapshot>", "state": "shutoff",
              "description": "", "current": s is vm["snapshots"][-1]} for s in vm.get("snapshots") or []]
    pkg = {"version": 1, "mode": mode, "uuid": vm["uuid"], "name": vm["name"], "state": vm["state"],
           "xml": f"<domain type='kvm'><name>{vm['name']}</name><uuid>{vm['uuid']}</uuid><devices>"
                  + "<interface type='network'/>" * len(nics_of(vm)) + "</devices></domain>",
           "os_type": vm["os_type"], "firmware": "uefi", "secure_boot": False, "tpm": True, "vcpus": vm["vcpus"],
           "memory_mib": vm["memory_mib"], "template": False,
           "disks": [{"target": "sda", "bus": "sata", "path": f"/lsxve/datastores/{ds}/{fname}", "format": "qcow2",
                      "readonly": False, "shareable": False, "datastore": ds, "volume": fname,
                      "capacity": 68 * 1024 ** 3, "allocation": size, "physical": size, "backing": None, "block": False}],
           "cdroms": [{"target": "sdc", "path": f"/lsxve/iso/{vm['iso']}", "iso": vm["iso"],
                       "size": len(FILES["iso"].get(vm["iso"], b"")), "host_drive": None}] if vm.get("iso") else [],
           "nics": [{"index": j, "mac": n["mac"], "type": "network", "source": n["source"], "model": n["model"]}
                    for j, n in enumerate(nics_of(vm))],
           "hostdevs": vm.get("hostdevs") or [], "snapshots": snaps,
           "nvram_path": f"/var/lib/libvirt/qemu/nvram/{vm['name']}_VARS.fd", "loader": None, "host_cpu": "<cpu/>",
           "host_uuid": f"host-{PORT}", "autostart": vm["autostart"]}
    live = []
    if vm["state"] != "running":
        live.append("the VM is not running")
    if pkg["hostdevs"]:
        live.append("the VM uses PCI or USB devices of its host, which cannot move while it runs")
    if snaps:
        live.append(f"the VM has {len(snaps)} snapshot(s); libvirt cannot move them with a running VM "
                    "(move it powered off, or delete the snapshots)")
    pkg["blockers"] = {"cold": [], "live": live}
    if vm["state"] == "running":
        pkg["live_xml"] = pkg["persist_xml"] = pkg["xml"]
    if with_state and (mode == "live" or vm["state"] == "shutoff"):
        pkg["firmware_state"] = {"nvram": "TlZSQU0=", "tpm": "VFBN" if mode == "cold" else None}
    return pkg


def arrive(pkg, plan, keep, state, ds):
    """Register a VM that came from another (fake) host."""
    vm = {"uuid": pkg["uuid"] if keep else str(uuid.uuid4()), "name": pkg["name"], "state": state,
          "vcpus": pkg["vcpus"], "memory_mib": pkg["memory_mib"], "os_type": pkg["os_type"], "os_variant": "",
          "os_name": pkg["os_type"], "firmware": "efi", "template": False, "autostart": pkg["autostart"],
          "persistent": True, "description": "", "created_by": "lsxmc", "disk_count": len(pkg["disks"]),
          "nic_count": len(plan["networks"]), "has_snapshots": bool(pkg["snapshots"]),
          "ip": f"192.168.10.{200 + len(VMS)}", "datastore": ds,
          "snapshots": [{k: s[k] for k in ("name", "parent", "created")} for s in pkg["snapshots"]],
          "hostdevs": [h for h in plan.get("hostdevs_new") or []], "networks": [n["source"] for n in plan["networks"]],
          "iso": next(iter((plan.get("cdroms") or {}).values()), None),
          "macs": {n["index"]: n["mac"] for n in pkg["nics"]} if keep else {}}
    VMS.append(vm)
    return vm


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

    def incoming(self, b):
        """POST /api/v1/migration/incoming: check the plan, name the files (cold) or prepare disks (live)."""
        pkg, mode, ds = b.get("package") or {}, b.get("mode"), b.get("datastore")
        if pkg.get("version") != 1:
            return self.err(422, "migration package version mismatch: update both hosts", "invalid")
        if ds not in FILES or ds == "iso":
            return self.err(422, f"datastore {ds} does not exist on {NAME}", "invalid")
        if any(v["name"] == pkg.get("name") for v in VMS):
            return self.err(409, f"A virtual machine named '{pkg.get('name')}' already exists", "conflict")
        nets = b.get("networks") or []
        if len(nets) != len(pkg.get("nics") or []):
            return self.err(422, "choose one network for each network adapter", "invalid")
        for n in nets:
            if n.get("source") not in ("VM Network", "RouterLAN"):
                return self.err(422, f"network {n.get('source')} does not exist on {NAME}", "invalid")
        for iso in (b.get("cdroms") or {}).values():
            if iso and iso not in FILES["iso"]:
                return self.err(422, f"ISO image {iso} is not in the library of {NAME}", "invalid")
        if mode == "live" and pkg.get("hostdevs"):
            return self.err(422, "a VM with PCI/USB devices cannot move while it runs", "invalid")
        new_devs = []
        for h in pkg.get("hostdevs") or []:
            t = (b.get("hostdevs") or {}).get(h["id"], "missing")
            if t == "missing":
                return self.err(422, f"choose a device on {NAME} for {h['id']}, or remove it", "invalid")
            if t:
                new_devs.append({**h, "address": t.get("address"), "id": f"pci:{t.get('address')}"})
        mid = secrets.token_hex(8)
        s = {"id": mid, "mode": mode, "pkg": pkg, "datastore": ds, "keep": bool(b.get("keep_identity")),
             "plan": {"networks": nets, "cdroms": b.get("cdroms") or {}, "hostdevs_new": new_devs}}
        out = {"id": mid, "mode": mode}
        if mode == "live":
            s["ticket"] = secrets.token_urlsafe(24)
            out.update(ticket=s["ticket"], mem_port=49152, nbd_port=49153, dest_xml=pkg.get("xml"),
                       persist_xml=pkg.get("xml"),
                       disks=[{"target": d["target"], "path": f"/lsxve/datastores/{ds}/{d['volume']}"}
                              for d in pkg.get("disks") or []])
        else:
            s["uploads"] = []
            for d in pkg.get("disks") or []:
                f = d["volume"]
                k = 1
                while f in FILES[ds]:
                    f = f"{d['volume'].rsplit('.', 1)[0]}-{k}.qcow2"
                    k += 1
                s["uploads"].append({"target": d["target"], "datastore": ds, "file": f, "size": int(d["physical"])})
            out["uploads"] = s["uploads"]
        INCOMING[mid] = s
        return self.send(200, out)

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
            return self.send(200, {"product": "LSX-VE", "version": VERSION, "build": "20261202-0800", "hostname": NAME})
        if not self.authed():
            return
        if p == "/api/v1/host/summary":
            return self.send(200, summary())
        if p == "/api/v1/vms":
            return self.send(200, [{**v, **vm_stats(v)} for v in VMS])
        if p == "/api/v1/hypervisor":
            return self.send(200, {"available": True, **HV_INFO, **({} if LEGACY else
                                                         {"migration": {"version": 1, "cold": True, "live": True}})})
        if p == "/api/v1/network/virtual":
            return self.send(200, [{"name": "VM Network", "active": True}, {"name": "RouterLAN", "active": True}])
        if p == "/api/v1/network/host":
            return self.send(200, {"nics": [{"name": "br0", "kind": "bridge"}]})
        if p == "/api/v1/vbios":
            return self.send(200, [])
        if not LEGACY and p.startswith("/api/v1/vms/") and p.endswith("/migration"):
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            return self.send(200, package(vm, (q.get("mode") or ["cold"])[0], (q.get("state") or ["1"])[0] != "0"))
        if p == "/api/v1/host-devices":
            return self.send(200, {"pci": [
                {"id": "pci:0000:41:00.0", "address": "0000:41:00.0", "vendor": "Intel Corporation",
                 "product": "I350 Gigabit Network Connection", "vendor_id": "8086", "product_id": "1521", "gpu": False,
                 "driver": "igb", "used_by": []},
                {"id": "pci:0000:41:00.1", "address": "0000:41:00.1", "vendor": "Intel Corporation",
                 "product": "I350 Gigabit Network Connection", "vendor_id": "8086", "product_id": "1521", "gpu": False,
                 "driver": "vfio-pci", "used_by": [f"{NAME[:6]}-firewall"]},
                {"id": "pci:0000:65:00.0", "address": "0000:65:00.0", "vendor": "NVIDIA Corporation",
                 "product": "GA102GL [RTX A5000]", "vendor_id": "10de", "product_id": "2231", "gpu": True,
                 "driver": "nvidia", "used_by": []}], "usb": [], "optical": []})
        if p == "/api/v1/storage/isos":
            return self.send(200, [{"name": n, "capacity": len(b), "allocation": len(b)} for n, b in FILES["iso"].items()])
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
        if p == "/api/v1/_fake/arrive":        # the "libvirt" of the source fake host delivers a live VM (ticket auth)
            s = next((x for x in INCOMING.values() if x.get("ticket") == b.get("ticket")), None)
            if not s:
                return self.err(403, "invalid or expired migration ticket", "forbidden")
            arrive(s["pkg"], s["plan"], True, "running", s["datastore"])
            return self.send(200, {"ok": True})
        if not self.authed():
            return
        if p == "/api/v1/auth/logout":
            return self.send(200, {"ok": True})
        if p == "/api/v1/host/management":
            STATE["token"] = secrets.token_urlsafe(32)
            STATE["console"] = {"console_name": b.get("console_name"), "console_url": b.get("console_url")}
            return self.send(200, {"token": STATE["token"], "user": "lsxmc", "version": VERSION})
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
        if not LEGACY and p == "/api/v1/migration/incoming":
            return self.incoming(b)
        m = re.match(r"^/api/v1/migration/incoming/([0-9a-f]{16})/(finish|abort)$", p)
        if m:
            s = INCOMING.get(m.group(1))
            if not s:
                return self.err(404, "no such incoming migration (expired or already finished)", "not_found")
            if m.group(2) == "abort":
                INCOMING.pop(s["id"], None)
                for u in s.get("uploads") or []:
                    FILES[u["datastore"]].pop(u["file"], None)
                return self.send(200, {"message": f"Incoming migration of {s['pkg']['name']} cancelled"})
            if s["mode"] == "live":
                vm = next((v for v in VMS if v["uuid"] == s["pkg"]["uuid"]), None)
                if not vm:
                    return self.err(404, "the VM did not arrive", "not_found")
                INCOMING.pop(s["id"], None)
                return self.send(200, {"uuid": vm["uuid"], "name": vm["name"], "state": vm["state"], "notes": []})

            def work():
                for u in s["uploads"]:
                    if u["file"] not in FILES[u["datastore"]]:
                        raise RuntimeError(f"{u['file']} was not copied")
                vm = arrive(s["pkg"], s["plan"], s["keep"], "running" if b.get("power_on") else "shutoff",
                            s["datastore"])
                vm["disk_file"] = s["uploads"][0]["file"]
                INCOMING.pop(s["id"], None)
                return {"uuid": vm["uuid"], "name": vm["name"], "notes": [], "message": f"{vm['name']} registered"}
            return self.send(202, task("vm.migration.receive", f"Register {s['pkg']['name']} moved from another host",
                                       f"vm:{s['pkg']['name']}", s["pkg"]["name"], work, 2))
        if not LEGACY and p.startswith("/api/v1/vms/") and p.endswith("/migrate/cancel"):
            return self.send(200, {"message": "Migration cancelled"})
        if not LEGACY and p.startswith("/api/v1/vms/") and p.endswith("/migrate"):
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            if vm["state"] != "running":
                return self.err(409, f"{vm['name']} is not running", "conflict")
            tgt = b.get("target") or {}

            def work():
                import http.client as hc
                c = hc.HTTPConnection(tgt["address"], int(tgt["port"]), timeout=10)
                c.request("POST", "/api/v1/_fake/arrive", json.dumps({"ticket": b.get("ticket")}),
                          {"Content-Type": "application/json"})
                r = c.getresponse()
                body = r.read()
                if r.status != 200:
                    raise RuntimeError(f"live migration failed: {json.loads(body)['error']['message']}")
                VMS.remove(vm)
                return {"message": f"{vm['name']} moved while running", "removed_disks": [], "kept_disks": []}
            t = task("vm.migrate", f"Migrate {vm['name']} to {tgt.get('address')} (live)", f"vm:{vm['uuid']}",
                     vm["name"], work, 8)

            def messages():
                while t["state"] == "running":
                    p_ = t["progress"]
                    t["message"] = (f"Copying disks: {p_ * 700 // 100} of 700 MiB" if p_ < 60 else
                                    f"Copying memory: {(p_ - 60) * 100} MiB sent, {max(0, 4096 - (p_ - 60) * 100)} "
                                    f"MiB remaining")
                    time.sleep(0.3)
            threading.Thread(target=messages, daemon=True).start()
            return self.send(202, t)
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
        if p == "/api/v1/host/update/channel" and not LEGACY:
            CHANNEL["value"] = self.body().get("channel")
            STATE["checked"] = time.time()
            return self.send(200, update_state())
        m = (re.match(r"^/api/v1/storage/datastores/([^/]+)/files/(.+)$", p)
             or re.match(r"^/api/v1/storage/(isos)/(.+)$", p))
        if m:
            ds, name = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
            ds = "iso" if ds == "isos" else ds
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
        if p.startswith("/api/v1/vms/") and p.endswith("/autostart"):
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            vm["autostart_cfg"] = b
            vm["autostart"] = bool(b.get("enabled"))
            return self.send(200, b)
        return self.err(404, f"no route {p}", "not_found")

    def do_PATCH(self):
        """PATCH /api/v1/vms/{uuid} (Edit Settings): the fake applies name, notes, vCPUs and memory."""
        p = self.path.split("?")[0]
        if not self.authed():
            return
        b = self.body()
        if p.startswith("/api/v1/vms/") and p.count("/") == 4:
            vm = next((v for v in VMS if v["uuid"] == p.split("/")[4]), None)
            if not vm:
                return self.err(404, "no such VM", "not_found")
            STATE["last_patch"] = b

            def work():
                for k, f in (("name", "name"), ("description", "description"), ("vcpus", "vcpus"),
                             ("memory_mib", "memory_mib")):
                    if k in b:
                        vm[f] = b[k]
                if "cpu_shares" in b or "cpu_hotadd" in b or "mem_hotadd" in b or "mem_lock" in b:
                    r = dict(vm_detail(vm)["resources"])
                    r.update({k2: b[k1] for k1, k2 in (("cpu_shares", "cpu_shares"), ("cpu_hotadd", "cpu_hotadd"),
                                                       ("mem_hotadd", "mem_hotadd"), ("mem_lock", "mem_locked"))
                              if k1 in b})
                    vm["resources"] = r
                return {"message": f"{vm['name']} reconfigured ({', '.join(sorted(b))})"}
            return self.send(202, task("vm.reconfigure", f"Reconfigure virtual machine {vm['name']}",
                                       f"vm:{vm['uuid']}", vm["name"], work, 1))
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
