# SPDX-License-Identifier: GPL-2.0-only
"""Move a virtual machine to another host (cold migration, vCenter "Migrate > Change both compute resource and
storage" with the VM powered off).

Everything goes through the LSX-VE API of the two hosts, so it needs no shared storage and no host-to-host
trust; the data flows through the console:

  1. the source host exports the VM to an OVA on one of its datastores (the VM must be off: the console can
     shut the guest down first),
  2. the console streams the OVA from the source host to a datastore of the target host,
  3. the target host imports it (disks converted to qcow2 on the chosen datastore, same name, CPUs, memory,
     firmware, guest OS, network adapters on the chosen network),
  4. the OVA is deleted on both hosts and, unless asked to keep it, the VM is deleted on the source host
     together with its disks.

A failure before step 4 leaves the source VM as it was (powered off if the console shut it down).
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from .client import HostClient, HostError

FILE_TYPES = ("dir", "netfs", "fs")         # datastores the hosts keep files in (OVA staging)
TASK_TIMEOUT = 12 * 3600


class MigrationError(Exception):
    pass


def _wait_task(c: HostClient, task: dict, progress: Callable[[int, str], None], lo: int, hi: int,
               what: str) -> dict:
    tid = (task or {}).get("id")
    if not tid:
        raise MigrationError(f"{what}: the host did not start a task")
    end = time.time() + TASK_TIMEOUT
    last = -1
    while time.time() < end:
        t = c.get(f"/api/v1/tasks/{tid}")
        st = t.get("state")
        if st == "success":
            return t
        if st == "error":
            raise MigrationError(f"{what} failed on {_n(c)}: {t.get('message') or 'error'}")
        p = int(t.get("progress") or 0)
        if p != last:
            last = p
            progress(lo + (hi - lo) * p // 100, f"{what}: {t.get('message') or f'{p}%'}")
        time.sleep(2)
    raise MigrationError(f"{what} did not finish in {TASK_TIMEOUT // 3600} hours")


def _n(c: HostClient) -> str:
    return getattr(c, "label", "") or c.address


def _file_datastores(c: HostClient) -> List[dict]:
    return [d for d in c.get("/api/v1/storage/datastores") or []
            if d.get("active") and not d.get("is_iso_library") and d.get("type") in FILE_TYPES]


def _volumes(c: HostClient, ds: str) -> Dict[str, dict]:
    return {x["name"]: x for x in c.get(f"/api/v1/storage/datastores/{_q(ds)}/volumes") or []}


def _q(s: str) -> str:
    import urllib.parse
    return urllib.parse.quote(s, safe="")


def _delete_volume(c: HostClient, ds: str, name: str) -> None:
    try:
        c.call("DELETE", f"/api/v1/storage/datastores/{_q(ds)}/volumes/{_q(name)}")
    except HostError:
        pass


def plan_check(vm: dict, target_vms: List[dict]) -> Optional[str]:
    """Why the VM cannot be moved, or None."""
    if vm.get("snapshots"):
        return f"{vm['name']} has {len(vm['snapshots'])} snapshot(s): delete them first (snapshots cannot be moved)"
    if (vm.get("hostdevs") or []):
        return f"{vm['name']} uses PCI/USB devices of its host: remove them first"
    if any(x.get("name") == vm["name"] for x in target_vms):
        return f"the target host already has a virtual machine named {vm['name']}"
    if not [d for d in (vm.get("hardware") or {}).get("disks") or [] if d.get("path")]:
        return f"{vm['name']} has no virtual disk to move"
    return None


def migrate(src: HostClient, dst: HostClient, uuid: str, target_datastore: str, network: str,
            progress: Callable[[int, str], None], shutdown: bool = False, power_on: bool = False,
            keep_source: bool = False) -> dict:
    vm = src.get(f"/api/v1/vms/{uuid}")
    name = vm["name"]
    why = plan_check(vm, dst.get("/api/v1/vms") or [])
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

    # 1. power off
    if vm.get("state") != "shutoff":
        if vm.get("state") != "running" or not shutdown:
            raise MigrationError(f"{name} is {vm.get('state')}: power it off first, or choose to shut the guest down")
        progress(2, f"Shutting down the guest OS of {name}")
        t = src.call("POST", f"/api/v1/vms/{uuid}/power/shutdown")
        _wait_task(src, t, progress, 2, 5, "Shut down guest OS")
        end = time.time() + 300
        while src.get(f"/api/v1/vms/{uuid}").get("state") != "shutoff":
            if time.time() > end:
                raise MigrationError(f"{name} did not shut down within 5 minutes: power it off and try again")
            time.sleep(3)

    ova = ""
    staged = False
    try:
        # 2. export on the source host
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

        # 3. copy to the target host
        if ova in _volumes(dst, dds):
            raise MigrationError(f"{ova} already exists in datastore {dds} on the target host; delete it first")
        done = {"n": 0, "t": 0.0}

        def chunks():
            for ch in src.download(f"/api/v1/storage/datastores/{_q(sds)}/files/{_q(ova)}"):
                done["n"] += len(ch)
                if time.time() - done["t"] > 2:
                    done["t"] = time.time()
                    progress(35 + 30 * done["n"] // size,
                             f"Copying to {_n(dst)}: {done['n'] >> 20} of {size >> 20} MiB")
                yield ch
        staged = True
        dst.upload(f"/api/v1/storage/datastores/{_q(dds)}/files/{_q(ova)}", size, chunks())

        # 4. import on the target host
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
        new_uuid = ((res.get("result") or {}) if isinstance(res.get("result"), dict) else {}).get("uuid")
        if not new_uuid:
            new_uuid = next((x["uuid"] for x in dst.get("/api/v1/vms") or [] if x.get("name") == name), "")
    finally:
        progress(93, "Removing the transfer files")
        if ova:
            _delete_volume(src, sds, ova)
        if staged:
            _delete_volume(dst, dds, ova)

    # 5. the source VM
    removed = False
    if not keep_source:
        progress(95, f"Deleting {name} on {_n(src)}")
        try:
            t = src.call("DELETE", f"/api/v1/vms/{uuid}?delete_disks=1")
            _wait_task(src, t, progress, 95, 99, "Delete the source VM")
            removed = True
        except (HostError, MigrationError) as e:
            return {"uuid": new_uuid, "source_removed": False,
                    "message": f"{name} moved to {_n(dst)}, but deleting it on {_n(src)} failed: "
                               f"{getattr(e, 'message', str(e))}. Delete it there."}
    return {"uuid": new_uuid, "source_removed": removed,
            "message": f"{name} moved to {_n(dst)} (datastore {target_datastore}, network {network})"
                       + ("" if removed else f"; the original stays on {_n(src)}, powered off")}
