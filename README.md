# LSX-VE Management Console (LSX-MC)

The central management server for [LSX-VE](https://github.com/thangarys123/lsx-ve) hosts. LSX-VE
corresponds to VMware ESXi; the Management Console corresponds to vCenter Server: one web client for
many hosts, organised into datacenters.

It is an appliance of its own, installed from its own ISO (built from Rocky Linux 9.9 Minimal), with
the same text console (DCUI), administration pages and update mechanism as an LSX-VE host. It runs no
virtual machines itself and needs no hardware virtualization; it is usually installed as a VM on one
of the hosts.

## What it does

* **Inventory.** Console → datacenters → hosts → virtual machines and containers, in the navigator on
  the left (Hosts and Clusters, VMs and Templates, Storage, Networking), with Summary, Monitor, VMs,
  Datastores, Networks and Updates tabs on the objects and capacity bars for CPU, memory and storage.
* **Add host.** Host name or IP → the certificate's SHA-256 thumbprint to accept → the user name and
  password of a host administrator. They are used once: the host creates the account `lsxmc` (like
  `vpxuser` on ESXi) and gives the console a token of its own. The console keeps the token and the
  pinned thumbprint, never the password.
* **Host state.** Every host is read every 20 seconds: Connected, Not responding, Disconnected (by an
  administrator, or the host revoked the token), certificate changed. Connect, Disconnect, Move to
  datacenter, Remove from inventory (the host revokes the token), Enter / Exit maintenance mode,
  Restart / Shut down host.
* **Virtual machines.** Summary (guest OS, IP addresses, hardware, related objects), power operations,
  snapshots; the web console and "Open in the host client" open on the host itself.
* **Migrate.** A VM moves to another host and datastore, with no shared storage (`inventory/migrate.py`).
  With LSX-VE 1.4.0 on both hosts: **live** (the VM keeps running; the source host copies disks and memory
  through a TLS tunnel to the target's HTTPS port) or **powered off** (disk files copied as they are; same UUID
  and MAC addresses, snapshots, UEFI/TPM state, CD/DVD media with the ISO copied if missing, a network per
  adapter, PCI/USB devices mapped to the target's or removed). Optional bandwidth limit. Older hosts fall back
  to an OVA (powered off, new identity, one network). Live migration has not yet been run between real hosts.
* **Recent Tasks / Alarms** at the bottom: the tasks and triggered alarms of the console and of every
  host, merged.
* **Updates.** The console updates itself the way an LSX-VE host does (Updates tab of the console:
  check, download, verify, install, Rocky Linux packages with dnf, restart only when you choose). The
  Updates tab of the console and of each datacenter lists the update state of every host and checks
  them all at once; the Updates tab of a host checks and installs that host's updates.
* **Directory logins.** Users of Active Directory or another LDAP directory log in with their
  directory account; group → role mappings give the role (Administration > Directory). Local
  accounts keep working when the directory is down.
* **Administration** (user menu): system, alarms, syslog / SNMP, services, security & SSH, firewall,
  certificate, update, support bundle, users, roles and directory of the console.

The console shows no control without a working backend behind it.

## Requirements

* LSX-VE **1.3.0** or later on every host (the host side of "Add host": `POST /api/v1/host/management`).
* 2 vCPUs, 4 GiB of memory, a 32 GiB disk, UEFI firmware.

## Repository layout

```
src/lsxmc/        backend (Python 3.9 standard library only)
  api/            HTTPS API, sessions, RBAC, tasks, alarms; routes_inventory.py = the inventory API
  inventory/      client.py (HTTPS to a host, pinned thumbprint), manager.py (datacenters, hosts, polling),
                  migrate.py (moving a VM between hosts)
  common/ldap.py  LDAPv3 client for directory logins (api/directory.py)
  agent/          privileged agent (fixed operation table) for the appliance's own configuration
  dcui/           local text console (F2 menu)
  host/           appliance configuration, updates (update.py, updater.py, rpms.py)
web/              React web client (Vite)
installer/        Anaconda kickstarts and the text installer (lsxmc-setup.py)
packaging/        systemd units, firewalld service, install-lsxmc.sh
build/            ISO and update builder (build.py, publish.py)
tests/            test_units.py, fake_host.py, fake_ldap.py, smoke_console.py, verify_iso.py
```

## Development

```
cd web && npm ci && npm run build && cd ..
python tests/fake_host.py 9001 esx-a 12        # stand-in LSX-VE hosts (plain HTTP, dev only)
python tests/fake_host.py 9002 esx-b 6
python tests/fake_ldap.py 10389                # stand-in LDAP directory (Administration > Directory)
cd src && LSXMC_DEV=1 LSXMC_DEV_PLAIN_HOSTS=1 LSXMC_DEV_ADMIN_PASSWORD='Dev-Passw0rd!' python -m lsxmc.api.app
python tests/smoke_console.py                  # http://127.0.0.1:8444; hosts 127.0.0.1:9001 / 9002, admin / admin
```

`tests/dev_console.ps1` starts all three on Windows. See [docs/BUILDING.md](docs/BUILDING.md) for the ISO,
[docs/INSTALLATION.md](docs/INSTALLATION.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[docs/SECURITY.md](docs/SECURITY.md).

## License

GPL-2.0-only, see [LICENSE](LICENSE).
