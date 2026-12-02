# SPDX-License-Identifier: GPL-2.0-only
"""Move a virtual machine to another host: vCenter "Migrate > Change both compute resource and storage".

Hosts with LSX-VE 1.4.0 or later move VMs natively (host/api: /api/v1/vms/{uuid}/migration, /api/v1/migration/*):

  cold  the VM is powered off (the console can shut the guest down first). The source host describes the VM
        (definition, disks, network adapters, CD/DVD media, passed-through devices, snapshots, UEFI variables,
        TPM state); the target host checks the plan and names the files; the console copies every disk file
        as it is (qcow2 with its internal snapshots, no conversion); the target host registers the VM with the
        same UUID and MAC addresses (a copy that keeps the original gets new ones), one network per adapter,
        its snapshot tree, firmware state and CD/DVD media (ISO images missing on the target are copied).
  live  the VM keeps running: the target host prepares empty disks and a one-time ticket, the source host runs
        libvirt's live migration with storage copy through a TLS tunnel to the target's HTTPS port (no shared
        storage, no other open port). The guest pauses only for the final switch-over.

Hosts with an older LSX-VE (1.3.x) still move a powered-off VM through an OVA (export, copy, import): new UUID
and MAC addresses, one network for all adapters, no snapshots or passed-through devices.

The console needs no shared storage and no trust between the hosts; a failure before the end leaves the source
VM as it was (powered off if the console shut it down) and removes what was created on the target.
"""
from __future__ import annotations

import time
import urllib.parse
from typing import Callable, Dict, List, Optional

from .client import HostClient, HostError

FILE_TYPES = ("dir", "netfs", "fs")         # datastores the hosts keep files in
TASK_TIMEOUT = 12 * 3600
Progress = Callable[[int, str], None]


class MigrationError(Exception):
    pass


def _q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


def _n(c: HostClient) -> str:
    return getattr(c, "label", "") or c.address


def _wait_task(c: HostClient, task: dict, progress: Progress, lo: int, hi: int, what: str) -> dict:
    tid = (task or {}).get("id")
    if not tid:
        raise MigrationError(f"{what}: the host did not start a task")
    end = time.time() + TASK_TIMEOUT
    last = None
    while time.time() < end:
        t = c.get(f"/api/v1/tasks/{tid}")
        st = t.get("state")
        if st == "success":
            return t
        if st == "error":
            raise MigrationError(f"{what} failed on {_n(c)}: {t.get('message') or 'error'}")
        p = int(t.get("progress") or 0)
        msg = t.get("message") or f"{p}%"
        if (p, msg) != last:
            last = (p, msg)
            progress(lo + (hi - lo) * p // 100, f"{what}: {msg}")
        time.sleep(2)
    raise MigrationError(f"{what} did not finish in {TASK_TIMEOUT // 3600} hours")


def _task_result(t: dict) -> dict:
    r = t.get("result")
    return r if isinstance(r, dict) else {}


def migration_caps(c: HostClient) -> dict:
    """What the host's LSX-VE can do: {"version": 1, "cold": True, "live": True} from 1.4.0, else {}."""
    try:
        info = c.get("/api/v1/hypervisor") or {}
    except HostError:
        return {}
    m = info.get("migration")
    return m if isinstance(m, dict) and m.get("version") == 1 else {}


def _file_datastores(c: HostClient) -> List[dict]:
    return [d for d in c.get("/api/v1/storage/datastores") or []
            if d.get("active") and not d.get("is_iso_library") and d.get("type") in FILE_TYPES]


def _volumes(c: HostClient, ds: str) -> Dict[str, dict]:
    return {x["name"]: x for x in c.get(f"/api/v1/storage/datastores/{_q(ds)}/volumes") or []}


def _delete_volume(c: HostClient, ds: str, name: str) -> None:
    try:
        c.call("DELETE", f"/api/v1/storage/datastores/{_q(ds)}/volumes/{_q(name)}")
    except HostError:
        pass


class Throttle:
    """Limits a copy to bandwidth_mib MiB/s (0 = no limit)."""

    def __init__(self, mib: int):
        self.rate = mib * 1048576
        self.start = time.monotonic()
        self.sent = 0

    def __call__(self, n: int) -> None:
        if not self.rate:
            return
        self.sent += n
        ahead = self.sent / self.rate - (time.monotonic() - self.start)
        if ahead > 0:
            time.sleep(min(ahead, 5))


def _copy(src: HostClient, src_path: str, dst: HostClient, dst_path: str, size: int, progress: Progress, lo: int,
          hi: int, what: str, throttle: Throttle) -> None:
    done = {"n": 0, "t": 0.0}

    def chunks():
        for ch in src.download(src_path):
            done["n"] += len(ch)
            throttle(len(ch))
            if time.time() - done["t"] > 2:
                done["t"] = time.time()
                progress(lo + (hi - lo) * done["n"] // max(1, size),
                         f"{what}: {done['n'] >> 20} of {size >> 20} MiB")
            yield ch
    dst.upload(dst_path, size, chunks())


def shutdown_guest(src: HostClient, uuid: str, name: str, progress: Progress) -> None:
    progress(2, f"Shutting down the guest OS of {name}")
    t = src.call("POST", f"/api/v1/vms/{uuid}/power/shutdown")
    _wait_task(src, t, progress, 2, 4, "Shut down guest OS")
    end = time.time() + 300
    while src.get(f"/api/v1/vms/{uuid}").get("state") != "shutoff":
        if time.time() > end:
            raise MigrationError(f"{name} did not shut down within 5 minutes: power it off and try again")
        time.sleep(3)


# ---------------------------------------------------------------------------------------------------------------
# Plan (the Migrate dialog): what can be moved how, and what the target offers
# ---------------------------------------------------------------------------------------------------------------
def plan(src: HostClient, dst: HostClient, uuid: str) -> dict:
    sc, dc = migration_caps(src), migration_caps(dst)
    native = bool(sc and dc)
    vm = src.get(f"/api/v1/vms/{uuid}")
    target_vms = dst.get("/api/v1/vms") or []
    hw = vm.get("hardware") or {}
    out: dict = {"native": native, "live_supported": bool(native and sc.get("live") and dc.get("live")),
                 "name": vm["name"], "state": vm.get("state"), "blockers": {"cold": [], "live": []}}
    if native:
        pkg = src.get(f"/api/v1/vms/{uuid}/migration?mode=live&state=0")
        out["blockers"] = {k: list(val) for k, val in (pkg.get("blockers") or {}).items()}
        out["nics"] = [{"index": n["index"], "mac": n.get("mac"), "model": n.get("model"), "type": n.get("type"),
                        "source": n.get("source")} for n in pkg.get("nics") or []]
        out["disks"] = [{k: d.get(k) for k in ("target", "bus", "format", "capacity", "allocation", "physical",
                                               "datastore", "volume")}
                        for d in pkg.get("disks") or [] if d.get("datastore")]
        out["cdroms"] = [{k: c.get(k) for k in ("target", "iso", "host_drive", "size")} for c in pkg.get("cdroms") or []]
        out["hostdevs"] = pkg.get("hostdevs") or []
        out["snapshots"] = len(pkg.get("snapshots") or [])
    else:
        why = legacy_check(vm, target_vms)
        out["blockers"] = {"cold": [why] if why else [], "live": ["update both hosts to LSX-VE 1.4.0 or later"]}
        out["nics"] = [{"index": i, "mac": n.get("mac"), "model": n.get("model"), "type": n.get("type"),
                        "source": n.get("source")} for i, n in enumerate(hw.get("nics") or [])]
        out["disks"] = [{"target": d.get("target"), "capacity": d.get("capacity"), "allocation": d.get("allocation"),
                         "datastore": d.get("datastore")} for d in hw.get("disks") or [] if d.get("path")]
        out["cdroms"] = []
        out["hostdevs"] = vm.get("hostdevs") or []
        out["snapshots"] = len(vm.get("snapshots") or [])
    if any(x.get("name") == vm["name"] for x in target_vms):
        msg = f"the target host already has a virtual machine named {vm['name']}"
        out["blockers"]["cold"].append(msg)
        out["blockers"]["live"].append(msg)
    if not out["live_supported"] and not out["blockers"]["live"]:
        out["blockers"]["live"].append("update both hosts to LSX-VE 1.4.0 or later")
    out["target"] = {
        "datastores": [{"name": d["name"], "type": d.get("type"), "available": d.get("available"),
                        "file": d.get("type") in FILE_TYPES}
                       for d in dst.get("/api/v1/storage/datastores") or []
                       if d.get("active") and not d.get("is_iso_library")],
        "networks": [p.get("name") for p in dst.get("/api/v1/network/portgroups") or [] if p.get("name")],
        "isos": [i.get("name") for i in dst.get("/api/v1/storage/isos") or [] if i.get("name")],
    }
    if out["hostdevs"]:
        try:
            devs = dst.get("/api/v1/host-devices") or {}
            out["target"]["host_devices"] = {"pci": devs.get("pci") or [], "usb": devs.get("usb") or []}
        except HostError:
            out["target"]["host_devices"] = {"pci": [], "usb": []}
    return out


def legacy_check(vm: dict, target_vms: List[dict]) -> Optional[str]:
    """Why a VM cannot move by the OVA route of LSX-VE 1.3.x hosts, or None."""
    if vm.get("snapshots"):
        return (f"{vm['name']} has {len(vm['snapshots'])} snapshot(s): with LSX-VE older than 1.4.0 on a host, "
                f"snapshots cannot be moved (update both hosts, or delete the snapshots)")
    if vm.get("hostdevs") or []:
        return f"{vm['name']} uses PCI/USB devices of its host: update both hosts to LSX-VE 1.4.0, or remove them"
    if any(x.get("name") == vm["name"] for x in target_vms):
        return f"the target host already has a virtual machine named {vm['name']}"
    if not [d for d in (vm.get("hardware") or {}).get("disks") or [] if d.get("path")]:
        return f"{vm['name']} has no virtual disk to move"
    return None


plan_check = legacy_check     # 1.1.x name


# ---------------------------------------------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------------------------------------------
def migrate(src: HostClient, dst: HostClient, uuid: str, target_datastore: str, networks: List[str],
            progress: Progress, mode: str = "cold", shutdown: bool = False, power_on: bool = False,
            keep_source: bool = False, hostdevs: Optional[Dict[str, Optional[dict]]] = None,
            copy_isos: bool = True, bandwidth_mib: int = 0) -> dict:
    if isinstance(networks, str):
        networks = [networks]
    sc, dc = migration_caps(src), migration_caps(dst)
    if mode == "live":
        if not (sc.get("live") and dc.get("live")):
            raise MigrationError("live migration needs LSX-VE 1.4.0 or later on both hosts")
        return migrate_live(src, dst, uuid, target_datastore, networks, progress, copy_isos, bandwidth_mib)
    if sc and dc:
        return migrate_cold(src, dst, uuid, target_datastore, networks, progress, shutdown, power_on, keep_source,
                            hostdevs or {}, copy_isos, bandwidth_mib)
    if len(set(networks)) > 1:
        raise MigrationError("putting the network adapters on different networks needs LSX-VE 1.4.0 or later on both "
                             "hosts")
    return migrate_ova(src, dst, uuid, target_datastore, networks[0] if networks else "", progress, shutdown,
                       power_on, keep_source)


def _networks(pkg: dict, networks: List[str]) -> List[dict]:
    nics = pkg.get("nics") or []
    if len(networks) == 1 and len(nics) > 1:
        networks = networks * len(nics)
    if len(networks) != len(nics):
        raise MigrationError(f"{pkg['name']} has {len(nics)} network adapter(s): choose a network for each")
    return [{"type": "network", "source": n} for n in networks]


def _isos(src: HostClient, dst: HostClient, pkg: dict, copy: bool, progress: Progress, lo: int, hi: int,
          throttle: Throttle) -> Dict[str, Optional[str]]:
    """CD/DVD media for the target: the same ISO image from its library, copied there first if missing."""
    out: Dict[str, Optional[str]] = {}
    have = {i.get("name") for i in dst.get("/api/v1/storage/isos") or []}
    for cd in pkg.get("cdroms") or []:
        iso = cd.get("iso")
        if not iso:
            out[cd["target"]] = None
            continue
        if iso not in have and copy and cd.get("size"):
            _copy(src, f"/api/v1/storage/datastores/iso/files/{_q(iso)}", dst, f"/api/v1/storage/isos/{_q(iso)}",
                  int(cd["size"]), progress, lo, hi, f"Copying ISO image {iso}", throttle)
            have.add(iso)
        out[cd["target"]] = iso if iso in have else None
    return out


def _incoming_body(pkg: dict, mode: str, datastore: str, nets: List[dict], cdroms: dict, hostdevs: dict,
                   keep_identity: bool) -> dict:
    p = {k: val for k, val in pkg.items() if k not in ("firmware_state", "blockers")}
    return {"mode": mode, "package": p, "firmware_state": pkg.get("firmware_state") or {}, "datastore": datastore,
            "networks": nets, "cdroms": cdroms, "hostdevs": hostdevs, "keep_identity": keep_identity}


def _abort(dst: HostClient, mid: str) -> None:
    try:
        dst.call("POST", f"/api/v1/migration/incoming/{mid}/abort")
    except HostError:
        pass


def migrate_cold(src: HostClient, dst: HostClient, uuid: str, datastore: str, networks: List[str],
                 progress: Progress, shutdown: bool, power_on: bool, keep_source: bool,
                 hostdevs: Dict[str, Optional[dict]], copy_isos: bool, bandwidth_mib: int) -> dict:
    pkg = src.get(f"/api/v1/vms/{uuid}/migration?mode=cold&state=0")
    name = pkg["name"]
    why = (pkg.get("blockers") or {}).get("cold") or []
    if why:
        raise MigrationError(f"{name} cannot be moved: {'; '.join(why)}")
    nets = _networks(pkg, networks)
    if pkg["state"] != "shutoff":
        if pkg["state"] != "running" or not shutdown:
            raise MigrationError(f"{name} is {pkg['state']}: power it off first, choose to shut the guest down, or "
                                 f"move it while it runs")
        shutdown_guest(src, uuid, name, progress)
    pkg = src.get(f"/api/v1/vms/{uuid}/migration?mode=cold")      # now with UEFI variables and TPM state
    throttle = Throttle(bandwidth_mib)
    cdroms = _isos(src, dst, pkg, copy_isos, progress, 4, 8, throttle)
    progress(8, f"Preparing {_n(dst)}")
    inc = dst.call("POST", "/api/v1/migration/incoming",
                   _incoming_body(pkg, "cold", datastore, nets, cdroms, hostdevs, keep_identity=not keep_source))
    mid = inc["id"]
    try:
        uploads = inc.get("uploads") or []
        disks = {d["target"]: d for d in pkg.get("disks") or [] if d.get("datastore")}
        total = sum(int(u["size"]) for u in uploads) or 1
        base = 0
        for u in uploads:
            d = disks[u["target"]]
            lo = 10 + 80 * base // total
            hi = 10 + 80 * (base + int(u["size"])) // total
            _copy(src, f"/api/v1/storage/datastores/{_q(d['datastore'])}/files/{_q(d['volume'])}",
                  dst, f"/api/v1/storage/datastores/{_q(u['datastore'])}/files/{_q(u['file'])}", int(u["size"]),
                  progress, lo, hi, f"Copying disk {u['target']} to {_n(dst)}", throttle)
            base += int(u["size"])
        t = dst.call("POST", f"/api/v1/migration/incoming/{mid}/finish", {"power_on": bool(power_on)})
        res = _task_result(_wait_task(dst, t, progress, 90, 95, f"Register on {_n(dst)}"))
    except BaseException:
        _abort(dst, mid)
        raise
    new_uuid = res.get("uuid") or uuid
    notes = list(res.get("notes") or [])
    removed = False
    if not keep_source:
        progress(96, f"Deleting {name} on {_n(src)}")
        try:
            t = src.call("DELETE", f"/api/v1/vms/{uuid}?delete_disks=1")
            _wait_task(src, t, progress, 96, 99, "Delete the source VM")
            removed = True
        except (HostError, MigrationError) as e:
            notes.append(f"deleting it on {_n(src)} failed: {getattr(e, 'message', str(e))}; delete it there")
    msg = f"{name} moved to {_n(dst)} (datastore {datastore})"
    if keep_source:
        msg = f"{name} copied to {_n(dst)} with a new UUID and MAC addresses; the original stays on {_n(src)}, powered off"
    if notes:
        msg += "; " + "; ".join(notes)
    return {"uuid": new_uuid, "source_removed": removed, "mode": "cold", "message": msg}


def migrate_live(src: HostClient, dst: HostClient, uuid: str, datastore: str, networks: List[str],
                 progress: Progress, copy_isos: bool, bandwidth_mib: int) -> dict:
    pkg = src.get(f"/api/v1/vms/{uuid}/migration?mode=live")
    name = pkg["name"]
    why = (pkg.get("blockers") or {}).get("live") or []
    if why:
        raise MigrationError(f"{name} cannot be moved while it runs: {'; '.join(why)}")
    nets = _networks(pkg, networks)
    throttle = Throttle(bandwidth_mib)
    cdroms = _isos(src, dst, pkg, copy_isos, progress, 1, 4, throttle)
    progress(4, f"Preparing {_n(dst)}")
    inc = dst.call("POST", "/api/v1/migration/incoming",
                   _incoming_body(pkg, "live", datastore, nets, cdroms, {}, keep_identity=True))
    mid = inc["id"]
    try:
        body = {"target": {"address": dst.address, "port": dst.port, "thumbprint": dst.thumbprint},
                "ticket": inc["ticket"], "mem_port": inc["mem_port"], "nbd_port": inc["nbd_port"],
                "dest_xml": inc["dest_xml"], "persist_xml": inc["persist_xml"], "disks": inc.get("disks") or [],
                "bandwidth_mib": int(bandwidth_mib or 0)}
        t = src.call("POST", f"/api/v1/vms/{uuid}/migrate", body)
        res_src = _task_result(_wait_task(src, t, progress, 5, 96, f"Live migration from {_n(src)}"))
    except BaseException:
        _abort(dst, mid)
        raise
    res = dst.call("POST", f"/api/v1/migration/incoming/{mid}/finish", {})
    msg = f"{name} moved to {_n(dst)} while running (datastore {datastore})"
    if res_src.get("kept_disks"):
        msg += f"; {len(res_src['kept_disks'])} disk(s) stayed on {_n(src)} (shared with another VM)"
    return {"uuid": res.get("uuid") or uuid, "source_removed": True, "mode": "live", "message": msg}


# ---------------------------------------------------------------------------------------------------------------
# LSX-VE 1.3.x hosts: through an OVA
# ---------------------------------------------------------------------------------------------------------------
def migrate_ova(src: HostClient, dst: HostClient, uuid: str, target_datastore: str, network: str,
                progress: Progress, shutdown: bool = False, power_on: bool = False,
                keep_source: bool = False) -> dict:
    vm = src.get(f"/api/v1/vms/{uuid}")
    name = vm["name"]
    why = legacy_check(vm, dst.get("/api/v1/vms") or [])
    if why:
        raise MigrationError(why)
    hw = vm.get("hardware") or {}
    disks = [d for d in hw.get("disks") or [] if d.get("path")]
    need = sum(int(d.get("allocation") or d.get("capacity") or 0) for d in disks)

    # target first: fail before anything is changed on the source
    dst_ds = {d["name"]: d for d in dst.get("/api/v1/storage/datastores") or []}
    if target_datastore not in dst_ds or not dst_ds[target_datastore].get("active"):
        raise MigrationError(f"datastore {target_datastore} is not available on the target host")
    if network not in {p.get("name") for p in dst.get("/api/v1/network/portgroups") or []}:
        raise MigrationError(f"network {network} does not exist on the target host")
    stage_dst = sorted(_file_datastores(dst), key=lambda d: -(d.get("available") or 0))
    if target_datastore in {d["name"] for d in stage_dst}:
        stage_dst.sort(key=lambda d: d["name"] != target_datastore)
    if not stage_dst:
        raise MigrationError("the target host has no file datastore (directory or NFS) for the transfer")
    stage_src = sorted(_file_datastores(src), key=lambda d: -(d.get("available") or 0))
    if not stage_src:
        raise MigrationError("the source host has no file datastore (directory or NFS) to export the VM to")
    if (stage_src[0].get("available") or 0) < need:
        raise MigrationError(f"not enough free space on the source host for the export ({need >> 30} GiB needed)")
    sds, dds = stage_src[0]["name"], stage_dst[0]["name"]

    if vm.get("state") != "shutoff":
        if vm.get("state") != "running" or not shutdown:
            raise MigrationError(f"{name} is {vm.get('state')}: power it off first, or choose to shut the guest down")
        shutdown_guest(src, uuid, name, progress)

    ova = ""
    staged = False
    try:
        before = set(_volumes(src, sds))
        t = src.call("POST", f"/api/v1/vms/{uuid}/export", {"datastore": sds})
        _wait_task(src, t, progress, 5, 35, f"Export on {_n(src)}")
        new = [n for n in set(_volumes(src, sds)) - before if n.lower().endswith(".ova")]
        if len(new) != 1:
            raise MigrationError("the exported OVA was not found on the source datastore")
        ova = new[0]
        size = int(_volumes(src, sds)[ova].get("capacity") or 0)
        if size <= 0:
            raise MigrationError("the exported OVA is empty")
        if (stage_dst[0].get("available") or 0) < size + (need if dds == target_datastore else 0):
            raise MigrationError(f"not enough free space in datastore {dds} on the target host")
        if ova in _volumes(dst, dds):
            raise MigrationError(f"{ova} already exists in datastore {dds} on the target host; delete it first")
        staged = True
        _copy(src, f"/api/v1/storage/datastores/{_q(sds)}/files/{_q(ova)}", dst,
              f"/api/v1/storage/datastores/{_q(dds)}/files/{_q(ova)}", size, progress, 35, 65,
              f"Copying to {_n(dst)}", Throttle(0))
        nics = hw.get("nics") or []
        fw = str(hw.get("firmware") or vm.get("firmware") or "bios").lower()
        body = {"datastore": dds, "file": ova, "target_datastore": target_datastore, "network": network,
                "name": name, "description": vm.get("description") or "", "os_type": vm.get("os_type") or "linux",
                "os_variant": vm.get("os_variant") or "", "vcpus": int(vm.get("vcpus") or 1),
                "memory_mib": int(vm.get("memory_mib") or 1024), "firmware": "uefi" if fw in ("efi", "uefi") else "bios",
                "secure_boot": bool(hw.get("secure_boot")), "tpm": bool(hw.get("tpm")),
                "autostart": bool(vm.get("autostart")), "power_on": bool(power_on), "nic_count": len(nics),
                "nic_model": (nics[0].get("model") if nics else None) or "virtio",
                "disk_bus": disks[0].get("bus") or "sata"}
        t = dst.call("POST", "/api/v1/vms/import", body)
        res = _wait_task(dst, t, progress, 65, 92, f"Import on {_n(dst)}")
        new_uuid = _task_result(res).get("uuid")
        if not new_uuid:
            new_uuid = next((x["uuid"] for x in dst.get("/api/v1/vms") or [] if x.get("name") == name), "")
    finally:
        progress(93, "Removing the transfer files")
        if ova:
            _delete_volume(src, sds, ova)
        if staged:
            _delete_volume(dst, dds, ova)

    removed = False
    if not keep_source:
        progress(95, f"Deleting {name} on {_n(src)}")
        try:
            t = src.call("DELETE", f"/api/v1/vms/{uuid}?delete_disks=1")
            _wait_task(src, t, progress, 95, 99, "Delete the source VM")
            removed = True
        except (HostError, MigrationError) as e:
            return {"uuid": new_uuid, "source_removed": False, "mode": "ova",
                    "message": f"{name} moved to {_n(dst)}, but deleting it on {_n(src)} failed: "
                               f"{getattr(e, 'message', str(e))}. Delete it there."}
    return {"uuid": new_uuid, "source_removed": removed, "mode": "ova",
            "message": f"{name} moved to {_n(dst)} (datastore {target_datastore}, network {network}; through an OVA, "
                       f"as a host runs LSX-VE older than 1.4.0)"
                       + ("" if removed else f"; the original stays on {_n(src)}, powered off")}
