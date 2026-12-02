# Changelog

All notable changes to the LSX-VE Management Console (LSX-MC). The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.1.1] - 2026-12-02

Update **1.1.1** (build 20261202-1536): the console is marked as a Public Development Test Build.

### Changed
- The web client marks the product as a **Public Development Test Build**, like LSX-VE: a label in the top bar
  and an Edition line on the console summary.

## [1.1.0] - 2026-12-02

Update **1.1.0** (build 20261202-1526): directory logins (Active Directory / LDAP), moving VMs between hosts, and one update check for all hosts.

### Added
- Directory logins (Administration > Directory): users of Active Directory or another LDAP directory (OpenLDAP,
  389 Directory Server, FreeIPA) log in with their directory account. Several servers tried in order, ldaps:// or
  StartTLS with certificate verification (optional own CA), a service account, user filter and group search with
  presets (Active Directory nested groups included), group → role mappings in order of priority, and a Test that
  shows every step and the role a user would get. Directory users appear in Users with the source "Directory";
  their role is read from the groups at every login, their password stays in the directory. Local accounts always
  log in locally, also when the directory is down, and only local administrators count as the last administrator.
- Migrate (VM > Actions > Migrate): moves a virtual machine to another host and datastore while it is powered
  off. The source host exports it to an OVA, the console streams the file to the target host, which imports it;
  then the transfer files and the original VM are deleted (or the original is kept, powered off). Optionally shuts
  the guest down first and powers the VM on afterwards. No shared storage needed. New permission `vm.migrate`
  (Administrator role).
- Updates tab of the console and of each datacenter: the update state of every host (installed release,
  available LSX-VE and Rocky Linux updates, last check) and "Check all hosts for updates".

### Fixed
- Check for updates on a host's Updates tab showed the old result until the next poll of the host; it now shows
  the new result at once.

## [1.0.1] - 2026-12-02

Update **1.0.1** (build 20261202-1406): the certificate thumbprint on a host's Summary shows as text again.

### Fixed
- Host Summary, Add host and Reconnect showed the certificate thumbprint as a large black box (the style of the
  console preview was applied to it); it is shown as wrapped monospace text again.

## [1.0.0] - 2026-12-02

Update **1.0.0** (build 20261202-0800): first release of the LSX-VE Management Console.

The first release: the vCenter Server of LSX-VE, an appliance of its own (ISO from Rocky Linux 9.9 Minimal).

### Added
- Inventory in the style of the vSphere Client: navigator with Hosts and Clusters, VMs and Templates, Storage and
  Networking; console, datacenter, host, VM, container, datastore and network pages with Summary, Monitor, VMs,
  Datastores, Networks and Updates tabs and capacity bars; Recent Tasks and Alarms of the console and every host
  at the bottom.
- Datacenters (create, rename, delete when empty). Add host wizard: address, certificate thumbprint to trust, a
  host administrator's credentials (used once; the host issues a token for its account `lsxmc`). Connect,
  Disconnect, Move, Remove from inventory, Refresh; status Connected / Not responding / Disconnected / certificate
  changed, read every 20 seconds.
- Host operations through an allow-list: maintenance mode, restart / shut down, LSX-VE update check and install
  with history; VM power, snapshots (take, revert, delete); container power. Web console and host client open on
  the host.
- The console's own Updates tab, Administration (system, alarms, syslog / SNMP, services, security, firewall,
  certificate, support, users, roles), DCUI, installer with a typed disk confirmation and a fixed layout
  (data partition for the inventory database), updates from the `releases` branch of this repository.

### Verified
- Unit tests, the console smoke test against two fake LSX-VE hosts, the web client in a browser (dev mode), and
  the ISO structure check (`tests/verify_iso.py`, 0 failures). Not yet installed on real hardware or a VM, and not
  yet tested against a real LSX-VE 1.3.0 host.
