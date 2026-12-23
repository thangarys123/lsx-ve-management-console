# Changelog

All notable changes to the LSX-VE Management Console (LSX-MC). The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.4.0] - 2026-12-23

Update **1.4.0** (build 20261223-0237): update channel Release or Beta on Administration > Update; the console accepts its own updates again.

### Added
- **Update channel** on *Administration > Update*: **Release** (default) or **Beta**. With Beta the console also gets the versions
  published for testing, and every release; betas are marked **Beta**. Going back to Release does not downgrade: an
  installed beta stays until a newer release comes out. A console with its own `update_url` has no channels.
- The same selector on the Updates tab of a host (permission `hosts.update`), for hosts whose LSX-VE version has update
  channels. The update overview marks an available beta.
- API: `PUT /api/v1/host/update/channel`.

### Fixed
- The console refused every published update ("the manifest is not an LSX-MC release manifest"): the manifest named the
  product `LSX-MC`, the console expected `LSX-VE Management Console`. The manifest now has the name that all installed
  versions accept, and the console accepts both.

### Changed
- `build/publish.py` publishes to the beta channel (branch `beta`); `--release` publishes a release. A release raises
  the second number of the version, a beta the third.

### Verified
- Unit tests, the API smoke test, and the web UI in dev mode with a stand-in for GitHub: switching to Beta offers the
  beta, switching back does not. **Not verified** on a real appliance, nor with a beta really published.

## [1.3.7] - 2026-12-04

Update **1.3.7** (build 20261204-1403): the lockout after failed logins counts a user name in any spelling of upper and lower case.

### Security
- The failed logins before a lockout were counted for the user name as typed. The directory (Active Directory /
  LDAP) matches user names regardless of case, so `jdoe`, `JDoe`, `JDOE` ... each got their own five failures, and
  an attacker using several addresses could try many more passwords of a directory user. The counter now
  ignores case.

### Verified
- Unit test against the test LDAP server: seven spellings of one name, five refused passwords, then locked (also
  for the right password); 29 unit tests. Reproduced before the fix (25 passwords tried instead of 5).
  **Not verified** on the appliance or against a real Active Directory.

## [1.3.6] - 2026-12-04

Update **1.3.6** (build 20261204-1357): the web server closes the connection after a request whose body it did not read.

### Security
- The API web server answered some requests without reading their body (an unknown API address, 404 / 405; a
  body larger than allowed or sent to a web page, 413) and kept the connection open, so the body was read as the
  next request on it. A page on another site could use this to give the next request of a logged-in browser an
  answer of its choosing (client-side desync). The connection is now closed whenever a body was left unread.

### Verified
- Unit tests: a refused body is not read as a request and the connection closes; a read body keeps the connection
  for the next request (28 unit tests). Checked against the dev API before the fix (the inner request ran).
  **Not verified** on a appliance.

## [1.3.5] - 2026-12-03

Update **1.3.5** (build 20261203-2132): the login page shows a honeycomb pattern.

### Changed
- The right-hand panel of the login page is a honeycomb of translucent hexagons in blue and teal, brightest
  along a diagonal, with a few large outlined hexagons on top, instead of crossing bands.

### Verified
- Dev console: the login page; type check, web build. **Not verified** on the appliance.

## [1.3.4] - 2026-12-03

Update **1.3.4** (build 20261203-1617): the narrow-window layout of the Edit Settings dialog is complete again.

### Fixed
- The last block of the web console's stylesheet (Edit Settings on a narrow window, since 1.3.0) was not closed
  and missed the rule that moves the device value and its buttons under the device name, as in the host
  client. The web build warned `Expected "}" to go with "{"`.

### Verified
- Web build without warnings; type check. Not checked on a narrow window against a real host.

## [1.3.3] - 2026-12-03

Update **1.3.3** (build 20261203-1613): the update progress bar of the console moves while the Rocky Linux packages install.

An update is installed by the release that is already on the console, so the new progress shows from the
update after 1.3.3 on. Host > Updates shows it for hosts on LSX-VE 1.4.2 or later.

### Fixed
- Administration > Update stood still at *Installing - 8%* for the whole Rocky Linux part of an update (dnf)
  and then jumped. As in LSX-VE 1.4.2, dnf runs without `-q`, the agent reads its download, transaction and
  verify lines as it goes, and the API moves the task between 40 and 75 % from the new agent call
  `host.rpm_progress`, with what dnf is doing (*downloading packages 12 / 52*).

### Verified
- Unit tests with real dnf output lines and the streamed command runner; 26 unit tests. **Not verified** on
  the appliance.

## [1.3.2] - 2026-12-03

Update **1.3.2** (build 20261203-1604): the user name field of the login page no longer suggests user@domain.

### Fixed
- The login page of 1.3.1 hinted `user name or user@domain`, but directory users log in with their plain directory
  user name (`sAMAccountName` in Active Directory, `uid` in OpenLDAP); the field now says just *User name*.

### Verified
- Dev console: the login page; type check.

## [1.3.1] - 2026-12-03

Update **1.3.1** (build 20261203-1555): a new login page for the console.

### Changed
- The login page is split in two: a panel on the left with the logo, "LSX-VE Management Console", the user name
  (a hint that directory users sign in as `user@domain`) and password fields, a wide Log in button, the host name
  and the edition; on the right, a woven pattern of crossing bands. A footer bar links to the console
  documentation. On a narrow screen only the panel is shown.

### Verified
- Dev console: the page, a failed login message; type check. **Not verified** on the appliance.

## [1.3.0] - 2026-12-03

Update **1.3.0** (build 20261203-1054): Edit Settings of a virtual machine, the same dialog as in the host client.

### Added
- VM > Actions > **Edit settings** (and the pencil in the quick buttons): the Edit Settings dialog of the LSX-VE host
  client, unchanged. Virtual Hardware: CPU (hot add, shares, limit), memory (hot add, reservation), hard disks
  (extend, IOPS / MB/s limit, add, remove), network adapters (network, type, connected, add, remove), CD/DVD (ISO
  library or a drive of the host), video card, sound card, USB controller, GPU / PCI / USB passthrough with VBIOS,
  serial ports. VM Options: name, guest OS, notes, boot order, autostart, hiding the hypervisor for GPU drivers.
  The changes go to the host as one reconfigure task, shown in Recent Tasks.
- Permission **`vm.config`** (Administrator role; Operator and ReadOnly do not get it). New pass-through entries:
  the reads of the dialog (hypervisor, datastores, ISO library, virtual networks, host networks, host devices,
  VBIOS files), `PATCH /api/v1/vms/{uuid}`, `PUT /api/v1/vms/{uuid}/autostart`, `POST /api/v1/vbios`.

### Verified
- Dev console with fake hosts: the dialog on a running VM, CPU changed and autostart turned off, both applied on
  the host and recorded in the audit log; type check, 22 unit tests (pass-through rules of the dialog included).
- **Not verified** against a real LSX-VE host (the fake host applies only name, notes, CPU, memory and autostart).

## [1.2.1] - 2026-12-03

Update **1.2.1** (build 20261203-0903): the Updates tab of a host looks and works like Manage > Update on the host itself.

### Changed
- Host > Updates is the same page as Manage > Update in the host client (and Administration > Update of the
  console): state with the update glyph, available LSX-VE release with "What's new", release notes and size,
  Rocky Linux packages and kernel, Download and install with download / install progress, Restart now when a
  restart is pending, installed release, update source and the update history grouped by kind. It reads the host
  through the console (new pass-through reads: `GET /api/v1/host/update`, `GET /api/v1/tasks?state=`).

### Verified
- Dev console with fake hosts: the Updates tab of a host with updates waiting; type check, 21 unit tests.

## [1.2.0] - 2026-12-02

Update **1.2.0** (build 20261202-2218): live migration of running VMs, and powered-off migration that keeps the VM as it is (UUID, MAC addresses, snapshots, UEFI/TPM state, a network per adapter, device mapping), with hosts on LSX-VE 1.4.0.

### Added
- Migrate > **Live**: a running VM moves to another host and datastore while it keeps running. The target host
  prepares empty disks and a one-time ticket; the source host copies disks and memory through a TLS tunnel to the
  target's HTTPS port (libvirt live migration with storage copy). The guest pauses only for the switch-over; if
  anything fails, it keeps running on the source host. Needs LSX-VE 1.4.0 on both hosts.
- Migrate > **Powered off** with LSX-VE 1.4.0 on both hosts: the disk files are copied as they are (no OVA, no
  conversion), and the VM keeps its UUID, MAC addresses, snapshot tree, UEFI variables and vTPM state.
- A network for each network adapter; PCI/USB devices mapped to devices of the target host or removed; missing
  ISO images copied to the target's library (optional); a bandwidth limit (MiB/s).
- The Migrate dialog asks the console which moves are possible for the chosen target
  (`GET /api/v1/hosts/{id}/vms/{uuid}/migrate/plan?target=`) and shows why live or powered-off is not.

### Changed
- A running VM sent for a powered-off move without "Shut down the guest OS first" is refused at once (409)
  instead of failing in the task.
- Hosts with LSX-VE older than 1.4.0 still move powered-off VMs through an OVA (new UUID and MAC addresses, one
  network for all adapters, no snapshots or devices).

### Verified
- Unit tests (21): the migration code against two fake LSX-VE 1.4.0 hosts and one 1.3.0 host: powered off with
  two networks, ISO copy and identity kept; with a PCI device mapped; a kept original with snapshots; live; the
  OVA fallback and its one-network rule.
- Dev console end to end through its API and web client (fake hosts): the Migrate dialog for a running VM and a
  VM with a PCI device, a live move, a powered-off move with device mapping, the 409 and 422 refusals.
- **Not verified:** migrations between real LSX-VE hosts (the fake hosts do not run libvirt).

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
