# SPDX-License-Identifier: GPL-2.0-only
"""End-to-end check of the console API against fake hosts (dev only).

    python tests/fake_host.py 9001 esx-a 12 &  python tests/fake_host.py 9002 esx-b 6 &
    LSXMC_DEV=1 LSXMC_DEV_PLAIN_HOSTS=1 LSXMC_DEV_ADMIN_PASSWORD='Dev-Passw0rd!' python -m lsxmc.api.app &
    python tests/smoke_console.py
"""
import http.client
import json
import sys
import time

H = ("127.0.0.1", 8444)
ORIGIN = "http://127.0.0.1:8444"
hdr = {}
fails = 0


def req(method, path, body=None):
    c = http.client.HTTPConnection(*H, timeout=60)
    h = {"Content-Type": "application/json", "Origin": ORIGIN, "Host": "127.0.0.1:8444", **hdr}
    c.request(method, path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    data = r.read()
    try:
        data = json.loads(data)
    except ValueError:
        pass
    return r.status, data, r.getheader("Set-Cookie")


def check(cond, what, extra=""):
    global fails
    print(("ok   " if cond else "FAIL ") + what + (f"  {extra}" if extra and not cond else ""))
    fails += 0 if cond else 1


st, j, ck = req("POST", "/api/v1/auth/login", {"username": "admin", "password": "Dev-Passw0rd!"})
if st == 401:  # an earlier run already changed the forced first password
    st, j, ck = req("POST", "/api/v1/auth/login", {"username": "admin", "password": "Dev-Passw0rd!2"})
check(st == 200, "login", st)
hdr.update({"Cookie": ck.split(";")[0], "X-CSRF-Token": j["csrf"]})
if j["user"]["must_change_password"]:
    req("POST", "/api/v1/auth/password", {"current_password": "Dev-Passw0rd!", "new_password": "Dev-Passw0rd!2"})
    st, j, ck = req("POST", "/api/v1/auth/login", {"username": "admin", "password": "Dev-Passw0rd!2"})
    hdr.update({"Cookie": ck.split(";")[0], "X-CSRF-Token": j["csrf"]})

st, dcs, _ = req("GET", "/api/v1/datacenters")
dc = next((d for d in dcs if d["name"] == "cer-host-prg"), None)
if not dc:
    st, dc, _ = req("POST", "/api/v1/datacenters", {"name": "cer-host-prg"})
    check(st == 201, "create datacenter", dc)
st, e, _ = req("POST", "/api/v1/datacenters", {"name": "cer-host-prg"})
check(st == 422, "duplicate datacenter refused", e)

for port in (9001, 9002):
    st, hosts, _ = req("GET", "/api/v1/hosts")
    if any(h["port"] == port for h in hosts):
        continue
    st, pr, _ = req("POST", "/api/v1/hosts/probe", {"address": "127.0.0.1", "port": port})
    check(st == 200 and pr["host"]["hostname"], f"probe {port}", pr)
    st, bad, _ = req("POST", "/api/v1/hosts", {"datacenter_id": dc["id"], "address": "127.0.0.1", "port": port,
                                                "username": "admin", "password": "wrong",
                                                "thumbprint": pr["certificate"]["thumbprint"]})
    check(st == 202, "add host task accepted (wrong password)", bad)
    time.sleep(1.5)
    st, t, _ = req("GET", f"/api/v1/tasks/{bad['id']}")
    check(t["state"] == "error" and "refused" in t["message"], "wrong password fails the task", t)
    st, t, _ = req("POST", "/api/v1/hosts", {"datacenter_id": dc["id"], "address": "127.0.0.1", "port": port,
                                              "username": "admin", "password": "admin",
                                              "thumbprint": pr["certificate"]["thumbprint"]})
    time.sleep(1.5)
    st, t, _ = req("GET", f"/api/v1/tasks/{t['id']}")
    check(t["state"] == "success", f"add host {port}", t)

st, hosts, _ = req("GET", "/api/v1/hosts")
for h in hosts:
    if h["status"] != "connected":  # fake hosts forget their token when they restart
        st, r, _ = req("POST", f"/api/v1/hosts/{h['id']}/connect", {"username": "admin", "password": "admin"})
        check(st == 200 and r["status"] == "connected", f"connect {h['name']} again", r)
st, c, _ = req("POST", f"/api/v1/hosts/{hosts[0]['id']}/certificate")
check(st == 200 and c["thumbprint"], "certificate of a host", c)
c = http.client.HTTPConnection(*H, timeout=10)
c.request("GET", "/host/1")
r = c.getresponse()
check(r.status == 200 and b"<div id=" in r.read(), "web console served for client routes")

st, tree, _ = req("GET", "/api/v1/inventory/tree")
hosts = [h for d in tree["datacenters"] for h in d["hosts"]]
check(len(hosts) >= 2 and all(h["status"] == "connected" for h in hosts), "tree: hosts connected", hosts)
check(sum(len(h["vms"]) for h in hosts) >= 18, "tree: VMs listed")
st, summ, _ = req("GET", "/api/v1/inventory/summary")
check(summ["hosts"] >= 2 and summ["capacity"]["cpu_mhz"] > 0, "summary totals", summ)
st, vms, _ = req("GET", "/api/v1/inventory/vms")
vm = vms[0]
st, d, _ = req("GET", f"/api/v1/hosts/{vm['host_id']}/api/v1/vms/{vm['uuid']}")
check(st == 200 and d["hardware"]["disks"], "VM detail through the console", d)
st, r, _ = req("POST", f"/api/v1/hosts/{vm['host_id']}/api/v1/vms/{vm['uuid']}/power/start")
check(st in (200, 202), "VM power through the console", r)
st, r, _ = req("POST", f"/api/v1/hosts/{vm['host_id']}/api/v1/vms/{vm['uuid']}/clone", {})
check(st == 403, "operations outside the allow-list are refused", r)
st, r, _ = req("GET", f"/api/v1/hosts/{vm['host_id']}/api/v1/host/root-password")
check(st == 403, "reads outside the allow-list are refused", r)
st, al, _ = req("GET", "/api/v1/inventory/alarms")
check(st == 200 and isinstance(al, list), "alarms", al)
time.sleep(2)
st, ts, _ = req("GET", "/api/v1/inventory/tasks")
check(st == 200 and any(t.get("host_id") for t in ts), "tasks of hosts and console", ts[:2])
sys.exit(1 if fails else 0)
