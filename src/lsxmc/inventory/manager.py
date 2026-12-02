# SPDX-License-Identifier: GPL-2.0-only
"""The inventory of the console: datacenters and the LSX-VE hosts in them, and what the console last read
from every host (summary, VMs, containers, datastores, networks, alarms, recent tasks, update state).

Hosts are read every ``host_poll_seconds`` (config). A host that does not answer is shown as
"Not responding" with what was read last, like vCenter; a revoked token or a changed certificate stops the
polling of that host until the administrator reconnects it.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import uuid as uuidlib
from typing import Any, Callable, Dict, List, Optional

from .. import PRODUCT, __build__, __version__
from ..common import config, log
from ..common import validate as v
from .client import HostClient, HostError, valid_address

LOG = log.setup("lsxmc.inventory")

# what is read from each host: key -> (path, required). A failed optional read keeps the host connected.
READS = {
    "summary": ("/api/v1/host/summary", True),
    "vms": ("/api/v1/vms", False),
    "containers": ("/api/v1/containers", False),
    "datastores": ("/api/v1/storage/datastores", False),
    "portgroups": ("/api/v1/network/portgroups", False),
    "alarms": ("/api/v1/alarms", False),
    "tasks": ("/api/v1/tasks?limit=30", False),
    "maintenance": ("/api/v1/host/maintenance", False),
    "update": ("/api/v1/host/update", False),
}
STATUS_TEXT = {"connected": "Connected", "not_responding": "Not responding", "disconnected": "Disconnected",
               "auth_failed": "Disconnected (the host no longer accepts the console)",
               "thumbprint": "Disconnected (the host's certificate changed)", "connecting": "Connecting"}


def console_identity() -> dict:
    """The id, name and address a host shows as "Managed by"."""
    try:
        cid = config.CONSOLE_ID_FILE.read_text().strip()
    except OSError:
        cid = ""
    if not cid:
        cid = str(uuidlib.uuid4())
        try:
            config.CONSOLE_ID_FILE.parent.mkdir(parents=True, exist_ok=True)
            config.CONSOLE_ID_FILE.write_text(cid + "\n")
        except OSError:
            pass
    from ..host import hardware
    name = hardware.hostname() or socket.gethostname()
    mg = hardware.management_addresses()
    ip = mg["ipv4"][0].split("/")[0] if mg.get("ipv4") else ""
    return {"id": cid, "name": name, "url": f"https://{ip or name}/"}


class Inventory:
    def __init__(self, db, bus, cfg: dict):
        self.db = db
        self.bus = bus
        self.cfg = cfg
        self.state: Dict[int, dict] = {}
        self._lock = threading.RLock()
        self._polling: set = set()
        self.plain = config.DEV and os.environ.get("LSXMC_DEV_PLAIN_HOSTS") == "1"

    # -- datacenters ---------------------------------------------------------------------------------
    def datacenters(self) -> List[dict]:
        return self.db.all("SELECT * FROM datacenters ORDER BY name COLLATE NOCASE")

    def datacenter(self, dc_id: int) -> dict:
        dc = self.db.one("SELECT * FROM datacenters WHERE id=?", (dc_id,))
        if not dc:
            raise LookupError(f"datacenter {dc_id} does not exist")
        return dc

    def _dc_name(self, name: Any) -> str:
        name = v.string(name, "name", 1, 80).strip()
        if not name or any(c in name for c in "/\\%<>\"'"):
            raise v.ValidationError("name", "1-80 characters without / \\ % < > quotes")
        return name

    def add_datacenter(self, name: Any) -> dict:
        name = self._dc_name(name)
        if self.db.one("SELECT id FROM datacenters WHERE name=? COLLATE NOCASE", (name,)):
            raise v.ValidationError("name", f"a datacenter named {name} already exists")
        cur = self.db.execute("INSERT INTO datacenters(name, created) VALUES(?,?)", (name, time.time()))
        return self.datacenter(int(cur.lastrowid))

    def rename_datacenter(self, dc_id: int, name: Any) -> dict:
        self.datacenter(dc_id)
        name = self._dc_name(name)
        other = self.db.one("SELECT id FROM datacenters WHERE name=? COLLATE NOCASE", (name,))
        if other and other["id"] != dc_id:
            raise v.ValidationError("name", f"a datacenter named {name} already exists")
        self.db.execute("UPDATE datacenters SET name=? WHERE id=?", (name, dc_id))
        return self.datacenter(dc_id)

    def remove_datacenter(self, dc_id: int) -> dict:
        dc = self.datacenter(dc_id)
        n = self.db.one("SELECT COUNT(*) AS n FROM hosts WHERE datacenter_id=?", (dc_id,))["n"]
        if n:
            raise ValueError(f"datacenter {dc['name']} still contains {n} host(s): remove or move them first")
        self.db.execute("DELETE FROM datacenters WHERE id=?", (dc_id,))
        return dc

    # -- hosts ---------------------------------------------------------------------------------------
    def hosts(self) -> List[dict]:
        return self.db.all("SELECT * FROM hosts ORDER BY address")

    def host(self, hid: int) -> dict:
        h = self.db.one("SELECT * FROM hosts WHERE id=?", (hid,))
        if not h:
            raise LookupError(f"host {hid} is not in the inventory")
        return h

    def client(self, h: dict, timeout: Optional[float] = None) -> HostClient:
        return HostClient(h["address"], h["port"], h["thumbprint"], h["token"],
                          timeout or self.cfg.get("host_timeout_seconds", 15), self.plain)

    @staticmethod
    def _target(address: Any, port: Any) -> tuple:
        address = v.string(address, "address", 1, 253).strip().lower()
        if not valid_address(address):
            raise v.ValidationError("address", "a host name or an IP address")
        port = v.integer(port if port not in (None, "") else 443, "port", 1, 65535)
        return address, port

    def probe(self, address: Any, port: Any = 443) -> dict:
        """Step 1 of "Add host": the certificate to accept and what the host says it is."""
        address, port = self._target(address, port)
        dup = self.db.one("SELECT h.id, d.name AS dc FROM hosts h JOIN datacenters d ON d.id=h.datacenter_id "
                          "WHERE address=? AND port=?", (address, port))
        if dup:
            raise ValueError(f"{address} is already in the inventory (datacenter {dup['dc']})")
        c = HostClient(address, port, "", "", self.cfg.get("host_timeout_seconds", 15), self.plain)
        cert = c.certificate()
        c.thumbprint = cert["thumbprint"]
        info = c.public_info()
        return {"address": address, "port": port, "certificate": cert, "host": info}

    def certificate(self, hid: int) -> dict:
        """The certificate a host presents now (for "Connect" after the host's certificate was replaced)."""
        h = self.host(hid)
        c = HostClient(h["address"], h["port"], "", "", self.cfg.get("host_timeout_seconds", 15), self.plain)
        return c.certificate()

    def add_host(self, dc_id: int, address: Any, port: Any, username: Any, password: Any, thumbprint: Any,
                 user: str) -> dict:
        """Step 2: join the host with an administrator account; only the token is kept."""
        self.datacenter(dc_id)
        address, port = self._target(address, port)
        if self.db.one("SELECT id FROM hosts WHERE address=? AND port=?", (address, port)):
            raise ValueError(f"{address} is already in the inventory")
        username = v.string(username, "username", 1, 64)
        if not isinstance(password, str) or not password or len(password) > 256:
            raise v.ValidationError("password", "required")
        thumbprint = v.string(thumbprint, "thumbprint", 10, 100)
        c = HostClient(address, port, thumbprint, "", self.cfg.get("host_timeout_seconds", 15), self.plain)
        info = c.public_info()      # also checks the accepted thumbprint
        me = console_identity()
        res = c.join(username, password, me["id"], me["name"], me["url"])
        cur = self.db.execute(
            "INSERT INTO hosts(datacenter_id, address, port, thumbprint, token, name, added, added_by)"
            " VALUES(?,?,?,?,?,?,?,?)", (dc_id, address, port, thumbprint, res["token"], info.get("hostname", ""),
                                         time.time(), user))
        hid = int(cur.lastrowid)
        self.poll(hid)
        return self.host_view(hid)

    def reconnect(self, hid: int, username: Any = None, password: Any = None, thumbprint: Any = None,
                  user: str = "") -> dict:
        """vCenter "Connect": poll again; with credentials (and a newly accepted thumbprint) join again."""
        h = self.host(hid)
        if thumbprint:
            h["thumbprint"] = v.string(thumbprint, "thumbprint", 10, 100)
        if username:
            if not isinstance(password, str) or not password:
                raise v.ValidationError("password", "required")
            c = HostClient(h["address"], h["port"], h["thumbprint"], "", self.cfg.get("host_timeout_seconds", 15),
                           self.plain)
            c.public_info()
            me = console_identity()
            res = c.join(v.string(username, "username", 1, 64), password, me["id"], me["name"], me["url"])
            h["token"] = res["token"]
        self.db.execute("UPDATE hosts SET thumbprint=?, token=?, disconnected=0 WHERE id=?",
                        (h["thumbprint"], h["token"], hid))
        self.poll(hid)
        return self.host_view(hid)

    def disconnect(self, hid: int) -> dict:
        """vCenter "Disconnect": stop reading the host; it stays in the inventory with its token."""
        self.host(hid)
        self.db.execute("UPDATE hosts SET disconnected=1 WHERE id=?", (hid,))
        with self._lock:
            st = self.state.setdefault(hid, {})
            st.update(status="disconnected", error="")
        self._changed(hid)
        return self.host_view(hid)

    def move_host(self, hid: int, dc_id: int) -> dict:
        self.host(hid)
        self.datacenter(dc_id)
        self.db.execute("UPDATE hosts SET datacenter_id=? WHERE id=?", (dc_id, hid))
        self._changed(hid)
        return self.host_view(hid)

    def remove_host(self, hid: int) -> dict:
        """Remove from the inventory; the host is told to revoke the console's token (if it answers)."""
        h = self.host(hid)
        left = False
        try:
            self.client(h, 10).call("DELETE", "/api/v1/host/management")
            left = True
        except HostError as e:
            LOG.warning("host %s did not revoke the console token: %s", h["address"], e.message)
        self.db.execute("DELETE FROM hosts WHERE id=?", (hid,))
        with self._lock:
            self.state.pop(hid, None)
        self.bus.broadcast("inventory", {"host": hid, "removed": True})
        return {"host": h["name"] or h["address"], "released": left}

    # -- polling -------------------------------------------------------------------------------------
    def poll(self, hid: int) -> dict:
        h = self.host(hid)
        with self._lock:
            if hid in self._polling:
                return self.state.get(hid, {})
            self._polling.add(hid)
        try:
            return self._poll(h)
        finally:
            with self._lock:
                self._polling.discard(hid)

    def _poll(self, h: dict) -> dict:
        hid = h["id"]
        prev = dict(self.state.get(hid) or {})
        if h["disconnected"]:
            new = {**prev, "status": "disconnected", "error": ""}
        else:
            c = self.client(h)
            data: Dict[str, Any] = {}
            errors: Dict[str, str] = {}
            status, error = "connected", ""
            try:
                for key, (path, required) in READS.items():
                    try:
                        data[key] = c.get(path)
                    except HostError as e:
                        if required or e.kind in ("network", "thumbprint", "auth"):
                            raise
                        errors[key] = e.message
            except HostError as e:
                status = {"thumbprint": "thumbprint", "auth": "auth_failed"}.get(e.kind, "not_responding")
                error = e.message
            if status == "connected":
                new = {**data, "errors": errors, "status": status, "error": "", "last_ok": time.time()}
                name = (data.get("summary") or {}).get("hostname") or ""
                if name and name != h["name"]:
                    self.db.execute("UPDATE hosts SET name=? WHERE id=?", (name, hid))
            else:
                new = {**prev, "status": status, "error": error}
        new["polled"] = time.time()
        with self._lock:
            self.state[hid] = new
        if prev.get("status") != new["status"]:
            self._transition(h, prev.get("status"), new)
        self._changed(hid)
        return new

    def _transition(self, h: dict, before: Optional[str], new: dict) -> None:
        name = h["name"] or h["address"]
        st = new["status"]
        if st == "connected" and before in (None, "connecting"):
            return
        if st == "connected":
            self.bus.event("info", "inventory", f"Host {name} is connected again", f"host:{h['id']}", name)
        elif st == "not_responding":
            self.bus.event("warning", "inventory", f"Host {name} is not responding: {new['error']}", f"host:{h['id']}", name)
        elif st in ("auth_failed", "thumbprint"):
            self.bus.event("error", "inventory", f"Host {name}: {STATUS_TEXT[st]}. {new['error']}", f"host:{h['id']}", name)

    def _changed(self, hid: int) -> None:
        self.bus.broadcast("inventory", {"host": hid})

    def poll_all(self, run: Callable) -> None:
        """One round: every host in parallel (run = executor submit)."""
        for h in self.hosts():
            run(self.poll, h["id"])

    # -- views ---------------------------------------------------------------------------------------
    def _st(self, hid: int) -> dict:
        with self._lock:
            return dict(self.state.get(hid) or {"status": "connecting"})

    def host_view(self, hid: int, detail: bool = False) -> dict:
        h = self.host(hid)
        st = self._st(hid)
        s = st.get("summary") or {}
        maint = bool((st.get("maintenance") or {}).get("enabled"))
        alarms = [a for a in ((st.get("alarms") or {}).get("alarms") or []) if not a.get("acknowledged")]
        out = {
            "id": hid, "datacenter_id": h["datacenter_id"], "address": h["address"], "port": h["port"],
            "name": h["name"] or h["address"], "status": st.get("status", "connecting"),
            "status_text": STATUS_TEXT.get(st.get("status", "connecting"), st.get("status")),
            "error": st.get("error", ""), "last_ok": st.get("last_ok"), "polled": st.get("polled"),
            "maintenance": maint, "thumbprint": h["thumbprint"], "added": h["added"], "added_by": h["added_by"],
            "version": s.get("version"), "build": s.get("build"),
            "alarms": {"critical": sum(1 for a in alarms if a.get("severity") == "critical"),
                       "warning": sum(1 for a in alarms if a.get("severity") == "warning")},
            "capacity": host_capacity(s),
        }
        if detail:
            upd = st.get("update") or {}
            out.update(summary=s, errors=st.get("errors") or {},
                       update={k: upd.get(k) for k in ("available", "latest", "checked", "error", "reboot_pending",
                                                        "lsxve_available", "rpm_updates", "enabled")})
        return out

    def vms(self, hid: Optional[int] = None) -> List[dict]:
        out = []
        for h in self.hosts():
            if hid is not None and h["id"] != hid:
                continue
            st = self._st(h["id"])
            for vm in st.get("vms") or []:
                if isinstance(vm, dict):
                    out.append({**vm, "host_id": h["id"], "host_name": h["name"] or h["address"],
                                "datacenter_id": h["datacenter_id"], "host_status": st.get("status")})
        return out

    def containers(self, hid: Optional[int] = None) -> List[dict]:
        out = []
        for h in self.hosts():
            if hid is not None and h["id"] != hid:
                continue
            st = self._st(h["id"])
            for ct in st.get("containers") or []:
                if isinstance(ct, dict):
                    out.append({**ct, "host_id": h["id"], "host_name": h["name"] or h["address"],
                                "datacenter_id": h["datacenter_id"]})
        return out

    def datastores(self, hid: Optional[int] = None) -> List[dict]:
        out = []
        for h in self.hosts():
            if hid is not None and h["id"] != hid:
                continue
            for p in self._st(h["id"]).get("datastores") or []:
                if isinstance(p, dict) and not p.get("is_iso_library"):
                    out.append({**p, "host_id": h["id"], "host_name": h["name"] or h["address"],
                                "datacenter_id": h["datacenter_id"]})
        return out

    def networks(self, hid: Optional[int] = None) -> List[dict]:
        out = []
        for h in self.hosts():
            if hid is not None and h["id"] != hid:
                continue
            for p in self._st(h["id"]).get("portgroups") or []:
                if isinstance(p, dict):
                    out.append({**p, "host_id": h["id"], "host_name": h["name"] or h["address"],
                                "datacenter_id": h["datacenter_id"]})
        return out

    def tasks(self, limit: int = 50) -> List[dict]:
        out = []
        for h in self.hosts():
            for t in self._st(h["id"]).get("tasks") or []:
                if isinstance(t, dict):
                    out.append({**t, "host_id": h["id"], "host_name": h["name"] or h["address"]})
        out.sort(key=lambda t: t.get("created") or 0, reverse=True)
        return out[:limit]

    def alarms(self) -> List[dict]:
        out = []
        for h in self.hosts():
            st = self._st(h["id"])
            name = h["name"] or h["address"]
            for a in (st.get("alarms") or {}).get("alarms") or []:
                if isinstance(a, dict) and not a.get("acknowledged"):
                    out.append({**a, "host_id": h["id"], "host_name": name, "source": "host"})
        return out

    # -- updates of the hosts ------------------------------------------------------------------------
    def set_update(self, hid: int, st: dict) -> None:
        """Keep the result of an update check made through the console (shown before the next poll)."""
        with self._lock:
            if hid in self.state:
                self.state[hid]["update"] = st
        self._changed(hid)

    def updates(self) -> List[dict]:
        out = []
        dcs = {d["id"]: d["name"] for d in self.datacenters()}
        for h in self.hosts():
            st = self._st(h["id"])
            u = st.get("update") or {}
            out.append({"id": h["id"], "name": h["name"] or h["address"], "datacenter_id": h["datacenter_id"],
                        "datacenter": dcs.get(h["datacenter_id"], ""), "status": st.get("status", "connecting"),
                        "version": (st.get("summary") or {}).get("version"),
                        "build": (st.get("summary") or {}).get("build"),
                        "maintenance": bool((st.get("maintenance") or {}).get("enabled")),
                        **{k: u.get(k) for k in ("available", "latest", "checked", "error", "reboot_pending",
                                                  "lsxve_available", "rpm_updates", "enabled")}})
        return out

    def check_updates(self, dc_id: Optional[int] = None) -> List[dict]:
        """"Check for updates" on every connected host (of one datacenter), in parallel."""
        import concurrent.futures
        hosts = [h for h in self.hosts() if (dc_id is None or h["datacenter_id"] == dc_id)
                 and self._st(h["id"]).get("status") == "connected"]

        def one(h):
            try:
                self.set_update(h["id"], self.client(h, 120).call("POST", "/api/v1/host/update/check"))
            except HostError as e:
                with self._lock:
                    st = self.state.setdefault(h["id"], {})
                    st["update"] = {**(st.get("update") or {}), "error": e.message, "checked": time.time()}
                self._changed(h["id"])
        if hosts:
            with concurrent.futures.ThreadPoolExecutor(min(8, len(hosts))) as ex:
                list(ex.map(one, hosts))
        return self.updates()

    def tree(self) -> dict:
        dcs = []
        hosts = self.hosts()
        for dc in self.datacenters():
            hs = []
            for h in hosts:
                if h["datacenter_id"] != dc["id"]:
                    continue
                st = self._st(h["id"])
                hs.append({"id": h["id"], "name": h["name"] or h["address"], "address": h["address"],
                           "status": st.get("status", "connecting"),
                           "maintenance": bool((st.get("maintenance") or {}).get("enabled")),
                           "vms": [{"uuid": x["uuid"], "name": x["name"], "state": x.get("state"),
                                    "template": bool(x.get("template"))}
                                   for x in (st.get("vms") or []) if isinstance(x, dict)],
                           "containers": [{"name": x["name"], "state": x.get("state")}
                                          for x in (st.get("containers") or []) if isinstance(x, dict)]})
            dcs.append({"id": dc["id"], "name": dc["name"], "hosts": hs})
        me = console_identity()
        return {"console": {"name": me["name"], "id": me["id"], "product": PRODUCT, "version": __version__,
                            "build": __build__}, "datacenters": dcs}

    def totals(self, dc_id: Optional[int] = None) -> dict:
        hosts = [h for h in self.hosts() if dc_id is None or h["datacenter_id"] == dc_id]
        cap = {"cpu_mhz": 0, "cpu_used_mhz": 0, "mem": 0, "mem_used": 0, "storage": 0, "storage_used": 0}
        for h in hosts:
            st = self._st(h["id"])
            if st.get("status") != "connected":
                continue
            c = host_capacity(st.get("summary") or {})
            for k in ("cpu_mhz", "cpu_used_mhz", "mem", "mem_used"):
                cap[k] += c.get(k) or 0
        dss = [d for d in self.datastores() if dc_id is None or d["datacenter_id"] == dc_id]
        seen = set()
        for d in dss:   # a shared datastore (same NFS/iSCSI target) counts once
            key = (d.get("type"), d.get("source_host"), d.get("source_path")) if d.get("source_host") else ("local", d["host_id"], d["name"])
            if key in seen or not d.get("active"):
                continue
            seen.add(key)
            cap["storage"] += d.get("capacity") or 0
            cap["storage_used"] += d.get("allocation") or 0
        vms = len([x for x in self.vms() if (dc_id is None or x["datacenter_id"] == dc_id) and not x.get("template")])
        return {"hosts": len(hosts), "vms": vms,
                "templates": len([x for x in self.vms() if (dc_id is None or x["datacenter_id"] == dc_id) and x.get("template")]),
                "containers": len([x for x in self.containers() if dc_id is None or x["datacenter_id"] == dc_id]),
                "datastores": len(seen), "networks": len({n.get("name") for n in self.networks()
                                                          if dc_id is None or n["datacenter_id"] == dc_id}),
                "capacity": cap}


def host_capacity(s: dict) -> dict:
    """CPU (MHz), memory and storage capacity and use of a host from its summary."""
    if not s:
        return {}
    cpu = s.get("cpu") or {}
    cur = s.get("current") or {}
    mem = s.get("memory") or {}
    sto = s.get("storage") or {}
    mhz = int(cpu.get("mhz") or 0) * int(cpu.get("threads") or 0)
    return {"cpu_mhz": mhz, "cpu_used_mhz": int(mhz * float(cur.get("cpu") or 0) / 100),
            "cpu_pct": cur.get("cpu"), "mem": mem.get("total") or 0,
            "mem_used": cur.get("mem_used") if cur.get("mem_used") is not None else mem.get("used") or 0,
            "storage": sto.get("capacity") or 0, "storage_used": sto.get("used") or 0}
