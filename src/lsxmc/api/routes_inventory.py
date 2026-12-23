# SPDX-License-Identifier: GPL-2.0-only
"""Inventory API: datacenters, hosts, VMs, containers, datastores, networks, tasks and alarms of every host,
and a narrow pass-through for the host operations the console offers (an allow-list, never the whole host API)."""
from __future__ import annotations

import re
import urllib.parse

from ..common import validate as v
from ..inventory.client import HostError
from .context import Ctx, handler
from .httpd import HTTPError, Request, Response, json_response

# operations on a host the console passes through: (method, path regex, console permission, audit action)
# GETs only read; every other entry is a real operation of the LSX-VE host API.
_U = r"[0-9a-fA-F-]{36}"
_N = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
PASS = [
    ("GET", rf"/api/v1/vms/{_U}", "inventory.view", ""),
    ("GET", rf"/api/v1/vms/{_U}/snapshots", "inventory.view", ""),
    ("GET", rf"/api/v1/vms/{_U}/metrics", "inventory.view", ""),
    ("GET", rf"/api/v1/containers/{_N}", "inventory.view", ""),
    ("GET", r"/api/v1/host/hardware", "inventory.view", ""),
    ("GET", r"/api/v1/host/metrics", "inventory.view", ""),
    ("GET", r"/api/v1/host/update/history", "inventory.view", ""),
    ("GET", r"/api/v1/host/update", "inventory.view", ""),
    ("GET", r"/api/v1/tasks", "inventory.view", ""),
    ("GET", r"/api/v1/network/vswitches", "inventory.view", ""),
    ("GET", r"/api/v1/events", "inventory.view", ""),
    ("GET", r"/api/v1/tasks/[0-9a-f]{16}", "inventory.view", ""),
    ("POST", rf"/api/v1/vms/{_U}/power/(start|shutdown|reboot|reset|poweroff|suspend|resume)", "vm.power", "vm.power"),
    ("POST", rf"/api/v1/vms/{_U}/snapshots", "vm.snapshot", "vm.snapshot.create"),
    ("POST", rf"/api/v1/vms/{_U}/snapshots/{_N}/revert", "vm.snapshot", "vm.snapshot.revert"),
    ("DELETE", rf"/api/v1/vms/{_U}/snapshots/{_N}", "vm.snapshot", "vm.snapshot.delete"),
    ("POST", rf"/api/v1/containers/{_N}/power/(start|stop|shutdown|restart|freeze|unfreeze)", "vm.power", "ct.power"),
    ("PUT", r"/api/v1/host/maintenance", "hosts.maintenance", "host.maintenance"),
    ("POST", r"/api/v1/host/update/check", "hosts.update", "host.update.check"),
    ("POST", r"/api/v1/host/update/install", "hosts.update", "host.update.install"),
    ("PUT", r"/api/v1/host/update/channel", "hosts.update", "host.update.channel"),
    ("POST", r"/api/v1/host/power", "hosts.power", "host.power"),
    # Edit Settings of a VM (the same dialog as in the host client): what it reads, and the changes
    ("GET", r"/api/v1/hypervisor", "inventory.view", ""),
    ("GET", r"/api/v1/storage/datastores", "inventory.view", ""),
    ("GET", r"/api/v1/storage/isos", "inventory.view", ""),
    ("GET", r"/api/v1/network/virtual", "inventory.view", ""),
    ("GET", r"/api/v1/network/host", "inventory.view", ""),
    ("GET", r"/api/v1/host-devices", "inventory.view", ""),
    ("GET", r"/api/v1/vbios", "inventory.view", ""),
    ("PATCH", rf"/api/v1/vms/{_U}", "vm.config", "vm.reconfigure"),
    ("PUT", rf"/api/v1/vms/{_U}/autostart", "vm.config", "vm.autostart"),
    ("POST", r"/api/v1/vbios", "vm.config", "vm.vbios.upload"),
]
PASS_RX = [(m, re.compile("^" + p + "$"), perm, act) for m, p, perm, act in PASS]
MAX_PASS_BODY = 64 * 1024
MAX_PASS_BODY_OF = {"vm.vbios.upload": 3 * 1024 * 1024}     # a video BIOS of up to 2 MiB, base64 in JSON


def _host_error(e: HostError) -> HTTPError:
    if e.kind == "http":
        return HTTPError(e.status if 400 <= e.status < 500 else 502, e.message, e.code or "host_error")
    if e.kind == "auth":
        return HTTPError(502, f"the host refused the console: {e.message}", "host_auth")
    if e.kind == "thumbprint":
        return HTTPError(502, e.message, "host_thumbprint")
    return HTTPError(504 if "timed out" in e.message else 502, e.message, "host_unreachable")


def register(ctx: Ctx) -> None:
    r = ctx.router
    inv = ctx.inventory

    def hid_of(req: Request, key: str = "hid") -> int:
        return v.integer(req.params[key], key, 1, 10 ** 9)

    async def call(fn, *a, **kw):
        try:
            return await ctx.run(fn, *a, **kw)
        except HostError as e:
            raise _host_error(e)
        except LookupError as e:
            raise HTTPError(404, str(e).strip("'\""), "not_found")
        except ValueError as e:
            if isinstance(e, v.ValidationError):
                raise
            raise HTTPError(409, str(e), "conflict")

    # -- tree and summaries ----------------------------------------------------------------------
    @handler
    async def tree(req: Request) -> Response:
        return json_response(await call(inv.tree))

    @handler
    async def summary(req: Request) -> Response:
        dc = req.q("datacenter")
        return json_response(await call(inv.totals, v.integer(dc, "datacenter", 1, 10 ** 9) if dc else None))

    # -- datacenters -------------------------------------------------------------------------------
    @handler
    async def dc_list(req: Request) -> Response:
        return json_response(await call(inv.datacenters))

    @handler
    async def dc_create(req: Request) -> Response:
        dc = await call(inv.add_datacenter, req.json().get("name"))
        ctx.audit(req, "inventory.datacenter.create", dc["name"])
        ctx.bus.event("info", "inventory", f"Datacenter {dc['name']} created", f"dc:{dc['id']}", dc["name"], req.username)
        ctx.bus.broadcast("inventory", {"datacenter": dc["id"]})
        return json_response(dc, 201)

    @handler
    async def dc_update(req: Request) -> Response:
        dc = await call(inv.rename_datacenter, hid_of(req, "dc"), req.json().get("name"))
        ctx.audit(req, "inventory.datacenter.rename", dc["name"])
        ctx.bus.broadcast("inventory", {"datacenter": dc["id"]})
        return json_response(dc)

    @handler
    async def dc_delete(req: Request) -> Response:
        dc = await call(inv.remove_datacenter, hid_of(req, "dc"))
        ctx.audit(req, "inventory.datacenter.delete", dc["name"])
        ctx.bus.event("info", "inventory", f"Datacenter {dc['name']} removed", f"dc:{dc['id']}", dc["name"], req.username)
        ctx.bus.broadcast("inventory", {"datacenter": dc["id"]})
        return json_response({"ok": True})

    # -- hosts -------------------------------------------------------------------------------------
    @handler
    async def host_list(req: Request) -> Response:
        dc = req.q("datacenter")
        rows = await call(lambda: [inv.host_view(h["id"]) for h in inv.hosts()])
        if dc:
            rows = [h for h in rows if h["datacenter_id"] == v.integer(dc, "datacenter", 1, 10 ** 9)]
        return json_response(rows)

    @handler
    async def host_probe(req: Request) -> Response:
        b = req.json()
        return json_response(await call(inv.probe, b.get("address"), b.get("port", 443)))

    @handler
    async def host_add(req: Request) -> Response:
        b = req.json()
        dc = v.integer(v.require(b, "datacenter_id"), "datacenter_id", 1, 10 ** 9)

        def work(t):
            t.progress(10, f"Connecting to {b.get('address')}")
            h = inv.add_host(dc, b.get("address"), b.get("port", 443), b.get("username"), b.get("password"),
                             b.get("thumbprint"), req.username)
            ctx.bus.event("info", "inventory", f"Host {h['name']} added to the inventory", f"host:{h['id']}", h["name"],
                          req.username)
            return {"host": h["id"], "name": h["name"]}

        address = str(b.get("address", ""))[:253]
        ctx.audit(req, "inventory.host.add", address)
        return json_response(ctx.tasks.submit("inventory.host.add", f"Add host {address}", work, req.username,
                                              f"host-add:{address}", address, "inventory"), 202)

    @handler
    async def host_get(req: Request) -> Response:
        return json_response(await call(inv.host_view, hid_of(req), True))

    @handler
    async def host_update(req: Request) -> Response:
        b = req.json()
        hid = hid_of(req)
        if "datacenter_id" in b:
            h = await call(inv.move_host, hid, v.integer(b["datacenter_id"], "datacenter_id", 1, 10 ** 9))
            ctx.audit(req, "inventory.host.move", h["name"])
        return json_response(await call(inv.host_view, hid, True))

    @handler
    async def host_connect(req: Request) -> Response:
        b = req.json()
        hid = hid_of(req)
        h = await call(inv.reconnect, hid, b.get("username"), b.get("password"), b.get("thumbprint"), req.username)
        ctx.audit(req, "inventory.host.connect", h["name"], rejoined=bool(b.get("username")))
        return json_response(h)

    @handler
    async def host_certificate(req: Request) -> Response:
        return json_response(await call(inv.certificate, hid_of(req)))

    @handler
    async def host_disconnect(req: Request) -> Response:
        h = await call(inv.disconnect, hid_of(req))
        ctx.audit(req, "inventory.host.disconnect", h["name"])
        ctx.bus.event("info", "inventory", f"Host {h['name']} disconnected", f"host:{h['id']}", h["name"], req.username)
        return json_response(h)

    @handler
    async def host_remove(req: Request) -> Response:
        res = await call(inv.remove_host, hid_of(req))
        ctx.audit(req, "inventory.host.remove", res["host"], released=res["released"])
        ctx.bus.event("info" if res["released"] else "warning", "inventory",
                      f"Host {res['host']} removed from the inventory"
                      + ("" if res["released"] else " (it did not answer: disconnect it on the host itself, "
                                                    "Manage > Security & users)"), "", res["host"], req.username)
        return json_response(res)

    @handler
    async def host_refresh(req: Request) -> Response:
        hid = hid_of(req)
        await call(inv.poll, hid)
        return json_response(await call(inv.host_view, hid, True))

    # -- objects of all hosts ------------------------------------------------------------------------
    def lister(fn):
        @handler
        async def h(req: Request) -> Response:
            host = req.q("host")
            dc = req.q("datacenter")
            rows = await call(fn, v.integer(host, "host", 1, 10 ** 9) if host else None)
            if dc:
                d = v.integer(dc, "datacenter", 1, 10 ** 9)
                rows = [x for x in rows if x.get("datacenter_id") == d]
            return json_response(rows)
        return h

    @handler
    async def tasks(req: Request) -> Response:
        own = ctx.tasks.list(50, None)
        hosts = await call(inv.tasks, 50)
        rows = [{**t, "host_id": None, "host_name": ""} for t in own] + hosts
        rows.sort(key=lambda t: t.get("created") or 0, reverse=True)
        return json_response(rows[:v.integer(req.q("limit", "60"), "limit", 1, 500)])

    @handler
    async def alarms(req: Request) -> Response:
        own = [{**a, "host_id": None, "host_name": "", "source": "console"} for a in ctx.alarms.list()
               if not a.get("acknowledged")]
        return json_response(own + await call(inv.alarms))

    # -- pass-through of the allowed host operations ----------------------------------------------------
    @handler
    async def passthrough(req: Request) -> Response:
        hid = hid_of(req)
        path = "/" + req.params["rest"]
        if ".." in path or "//" in path:
            raise HTTPError(400, "bad path", "bad_path")
        rule = next(((perm, act) for m, rx, perm, act in PASS_RX if m == req.method and rx.match(path)), None)
        if not rule:
            raise HTTPError(403, "This host operation is not available through the console", "not_allowed")
        perm, act = rule
        if perm not in req.permissions:
            raise HTTPError(403, f"Permission '{perm}' required", "forbidden")
        h = await call(inv.host, hid)
        q = {k: req.q(k) for k in ("since", "limit", "category", "severity", "state") if req.q(k) is not None}
        full = path + ("?" + urllib.parse.urlencode(q) if q else "")
        body = None
        if req.method != "GET":
            if len(req.body or b"") > MAX_PASS_BODY_OF.get(act, MAX_PASS_BODY):
                raise HTTPError(413, "request too large", "too_large")
            body = req.json()
        res = await call(lambda: inv.client(h, 120 if act in ("host.update.check", "host.update.channel") else 60).call(req.method, full, body))
        if act in ("host.update.check", "host.update.channel") and isinstance(res, dict):
            inv.set_update(hid, res)            # the Updates tab shows the new result right away
        if act:
            ctx.audit(req, act, f"{h['name'] or h['address']}:{path}")
            ctx.run_soon(inv.poll, hid)
        return json_response(res if res is not None else {"ok": True})

    # -- updates of all hosts ---------------------------------------------------------------------------
    @handler
    async def updates(req: Request) -> Response:
        return json_response(await call(inv.updates))

    @handler
    async def updates_check(req: Request) -> Response:
        b = req.json() if req.body else {}
        dc = b.get("datacenter_id")
        rows = await call(inv.check_updates, v.integer(dc, "datacenter_id", 1, 10 ** 9) if dc else None)
        ctx.audit(req, "host.update.check", "all hosts", hosts=len(rows))
        return json_response(rows)

    # -- migration ---------------------------------------------------------------------------------------
    RE_VMUUID = re.compile(r"^[0-9a-fA-F-]{36}$")
    RE_DEVID = re.compile(r"^(pci:[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]|usb:[0-9a-f]{4}:[0-9a-f]{4})$")
    RE_PCI = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$")
    RE_USBID = re.compile(r"^[0-9a-f]{4}$")

    async def _two_hosts(hid: int, dst_id: int):
        if dst_id == hid:
            raise v.ValidationError("target_host_id", "choose another host")
        src, dst = await call(inv.host, hid), await call(inv.host, dst_id)
        for h in (src, dst):
            if inv.host_view(h["id"])["status"] != "connected":
                raise HTTPError(409, f"host {h['name'] or h['address']} is not connected", "host_not_connected")
        return src, dst

    @handler
    async def vm_migrate_plan(req: Request) -> Response:
        """What the Migrate dialog offers for one target host: modes, blockers, networks per adapter, devices."""
        from ..inventory import migrate as mig
        hid = hid_of(req)
        uuid = v.string(req.params["uuid"], "uuid", 36, 36, RE_VMUUID)
        dst_id = v.integer((req.query.get("target") or [""])[0], "target", 1, 10 ** 9)
        src, dst = await _two_hosts(hid, dst_id)

        def work():
            sc, dc_ = inv.client(src, 60), inv.client(dst, 60)
            sc.label, dc_.label = src["name"] or src["address"], dst["name"] or dst["address"]
            return mig.plan(sc, dc_, uuid)
        try:
            return json_response(await call(work))
        except mig.MigrationError as e:
            raise HTTPError(409, str(e), "conflict")

    def _hostdev_target(x, field):
        if x is None or x == "":
            return None
        if not isinstance(x, dict):
            raise v.ValidationError(field, "must be an object or null")
        t = v.choice(x.get("type"), field + ".type", ("pci", "usb"))
        if t == "pci":
            return {"type": "pci", "address": v.string(str(x.get("address", "")).lower(), field + ".address", 12, 12,
                                                       RE_PCI)}
        return {"type": "usb", "vendor": v.string(str(x.get("vendor", "")).lower(), field + ".vendor", 4, 4, RE_USBID),
                "product": v.string(str(x.get("product", "")).lower(), field + ".product", 4, 4, RE_USBID)}

    @handler
    async def vm_migrate(req: Request) -> Response:
        from ..inventory import migrate as mig
        hid = hid_of(req)
        uuid = v.string(req.params["uuid"], "uuid", 36, 36, RE_VMUUID)
        b = req.json()
        dst_id = v.integer(v.require(b, "target_host_id"), "target_host_id", 1, 10 ** 9)
        mode = v.choice(b.get("mode", "cold"), "mode", ("cold", "live"))
        ds = v.string(v.require(b, "target_datastore"), "target_datastore", 1, 64)
        if b.get("networks") is not None:
            nets = v.list_of(b["networks"], "networks", lambda x, f: v.string(x, f, 1, 64), 16)
        else:
            nets = [v.string(v.require(b, "network"), "network", 1, 64)]
        if not nets:
            raise v.ValidationError("networks", "choose a network")
        shutdown = v.boolean(b.get("shutdown", False), "shutdown")
        power_on = v.boolean(b.get("power_on", False), "power_on")
        keep = v.boolean(b.get("keep_source", False), "keep_source")
        copy_isos = v.boolean(b.get("copy_isos", True), "copy_isos")
        bw = v.integer(b.get("bandwidth_mib") or 0, "bandwidth_mib", 0, 100000)
        hd_in = b.get("hostdevs") or {}
        if not isinstance(hd_in, dict) or len(hd_in) > 16:
            raise v.ValidationError("hostdevs", "must be an object")
        hostdevs = {}
        for k, val in hd_in.items():
            if not RE_DEVID.match(str(k)):
                raise v.ValidationError("hostdevs", f"bad device id {k!r}")
            hostdevs[k] = _hostdev_target(val, f"hostdevs[{k}]")
        if mode == "live" and keep:
            raise v.ValidationError("keep_source", "a running VM moves; it cannot also stay on the source host")
        src, dst = await _two_hosts(hid, dst_id)
        vm = next((x for x in inv.vms(hid) if x.get("uuid") == uuid), None)
        if vm is None:
            raise HTTPError(404, "no such virtual machine on this host", "not_found")
        name, state = vm.get("name") or uuid, vm.get("state")
        # refuse at once what the task would only find out later
        if mode == "cold" and state not in ("shutoff", None) and not (state == "running" and shutdown):
            raise HTTPError(409, f"{name} is {state}: power it off, choose to shut the guest down first, or move it "
                                 f"while it runs (live)", "vm_running")
        if mode == "live" and state != "running":
            raise HTTPError(409, f"{name} is {state}: only a running VM can be moved live", "vm_not_running")
        sname, dname = src["name"] or src["address"], dst["name"] or dst["address"]

        def work(t):
            sc, dc_ = inv.client(src, 120), inv.client(dst, 120)
            sc.label, dc_.label = sname, dname
            try:
                res = mig.migrate(sc, dc_, uuid, ds, nets, t.progress, mode, shutdown, power_on, keep, hostdevs,
                                  copy_isos, bw)
            except mig.MigrationError as e:
                raise RuntimeError(str(e))
            except HostError as e:
                raise RuntimeError(e.message)
            finally:
                ctx.run_soon(inv.poll, hid)
                ctx.run_soon(inv.poll, dst_id)
            ctx.bus.event("info", "vm", f"{name} moved from {sname} to {dname}"
                          + (" while running" if res.get("mode") == "live" else ""),
                          f"vm:{res.get('uuid') or uuid}", name, req.username)
            return {**res, "host_id": dst_id}

        ctx.audit(req, "vm.migrate", f"{sname}:{name}", target_host=dname, datastore=ds, networks=nets, mode=mode,
                  keep_source=keep)
        what = "live" if mode == "live" else "powered off"
        return json_response(ctx.tasks.submit("vm.migrate", f"Migrate {name} to {dname} ({what})", work,
                                              req.username, f"vm:{uuid}", name, "vm"), 202)

    r.add("GET", "/api/v1/inventory/updates", updates, "inventory.view")
    r.add("POST", "/api/v1/inventory/updates/check", updates_check, "hosts.update")
    r.add("POST", "/api/v1/hosts/{hid}/vms/{uuid}/migrate", vm_migrate, "vm.migrate")
    r.add("GET", "/api/v1/hosts/{hid}/vms/{uuid}/migrate/plan", vm_migrate_plan, "vm.migrate")
    r.add("GET", "/api/v1/inventory/tree", tree, "inventory.view")
    r.add("GET", "/api/v1/inventory/summary", summary, "inventory.view")
    r.add("GET", "/api/v1/datacenters", dc_list, "inventory.view")
    r.add("POST", "/api/v1/datacenters", dc_create, "inventory.manage")
    r.add("PATCH", "/api/v1/datacenters/{dc}", dc_update, "inventory.manage")
    r.add("DELETE", "/api/v1/datacenters/{dc}", dc_delete, "inventory.manage")
    r.add("GET", "/api/v1/hosts", host_list, "inventory.view")
    r.add("POST", "/api/v1/hosts/probe", host_probe, "inventory.manage")
    r.add("POST", "/api/v1/hosts", host_add, "inventory.manage")
    r.add("GET", "/api/v1/hosts/{hid}", host_get, "inventory.view")
    r.add("PATCH", "/api/v1/hosts/{hid}", host_update, "inventory.manage")
    r.add("POST", "/api/v1/hosts/{hid}/connect", host_connect, "inventory.manage")
    r.add("POST", "/api/v1/hosts/{hid}/certificate", host_certificate, "inventory.manage")
    r.add("POST", "/api/v1/hosts/{hid}/disconnect", host_disconnect, "inventory.manage")
    r.add("POST", "/api/v1/hosts/{hid}/refresh", host_refresh, "inventory.view")
    r.add("DELETE", "/api/v1/hosts/{hid}", host_remove, "inventory.manage")
    r.add("GET", "/api/v1/inventory/vms", lister(inv.vms), "inventory.view")
    r.add("GET", "/api/v1/inventory/containers", lister(inv.containers), "inventory.view")
    r.add("GET", "/api/v1/inventory/datastores", lister(inv.datastores), "inventory.view")
    r.add("GET", "/api/v1/inventory/networks", lister(inv.networks), "inventory.view")
    r.add("GET", "/api/v1/inventory/tasks", tasks, "inventory.view")
    r.add("GET", "/api/v1/inventory/alarms", alarms, "inventory.view")
    for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        r.add(m, "/api/v1/hosts/{hid}/(?P<rest>api/v1/.+)", passthrough, "inventory.view", max_body=4 * 1024 * 1024)
