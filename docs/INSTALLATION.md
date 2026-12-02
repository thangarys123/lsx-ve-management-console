# Installing the LSX-VE Management Console

## Hardware or virtual machine

* x86-64, 2 vCPUs, at least 4 GiB of memory. No hardware virtualization is needed: the console runs
  no virtual machines. A VM on one of your LSX-VE hosts is the usual place for it.
* One disk of at least 27 GiB (32 GiB recommended).
* UEFI firmware (with or without Secure Boot). Started in legacy BIOS (CSM) mode the boot menu shows
  "LSX-MC requires UEFI firmware" and nothing is written to any disk.
* Network access to the management address of every host (TCP 443).

## Disk layout (fixed)

Both installers write the same GPT partition table to the chosen disk. Other disks are not touched.

| Partition | Size | Use |
|---|---|---|
| 1 | 1 GiB | **boot**: `/boot` |
| 2 | 1 GiB | **swap** |
| 3 | 8 GiB | **data**: `/var/lib/lsxmc`, the inventory database (datacenters, hosts and their tokens, users, tasks, audit) |
| 4 | 250 MiB | **oslog**: `/var/log/lsxmc`, `lsxmc.log` of all `lsxmc-*` services, rotated at 10 MiB, emptied every 7 days |
| 5 | 600 MiB | **efi**: EFI system partition `/boot/efi` |
| 6 | rest | **root**: `/` (last, so it can be grown in place after enlarging the disk) |

All file systems are ext4.

## Installing

Boot the ISO and choose **Install LSX-MC** (graphical) or **Install LSX-MC (text mode)**.

1. A text screen asks for the **installation disk**. It lists the disks with size, model and current
   partitions and shows the layout that will be written. **You confirm by typing the device name**
   (for example `sda`); then the disk is erased and partitioned. Press Enter instead to choose again:
   nothing is written before the device name is typed.
2. Graphical installer: set **Network & Host Name**, **Time & Date** and the **Root Password**. The
   web client account is `admin` with this root password (converted to the console's own hash at the
   first login; afterwards the two are independent).
   Text mode: network, host name, time zone, NTP, administrator account, review.
3. The system reboots when the installation finishes.

## First steps

1. The console (tty1) shows the URL, for example `https://192.168.1.60/`. The certificate is
   self-signed; import your own in **Administration > Certificate**.
2. Log in as `admin`. **Actions > New datacenter**.
3. **Actions > Add host**: the host's address, accept its certificate thumbprint (compare it with the
   host's console: F2 > View Support Information), and the user name and password of an
   administrator of that host. The host must run LSX-VE 1.3.0 or later.
4. The host, its virtual machines, containers, datastores and networks appear in the navigator.
   On the host, **Manage > Security & SSH** now shows "Managed by LSX-VE Management Console" and can
   disconnect the console again.

## Local console (DCUI)

The same as on an LSX-VE host: F2 Customize System (management network, host name, restart
management agents, SSH, reset the web administrator password, logs, shut down / restart), F12 shut
down / restart, Alt+F2 login shell, Alt+F11 live system log. The status screen shows the URL and the
number of hosts and datacenters in the inventory.

## Recovering access

* Forgotten web password: F2 > **Reset Web Administrator Password**, or `lsxmc-admin reset-password admin`.
* Logs: `journalctl -u lsxmc-api -u lsxmc-agent -u lsxmc-init`; installer log `/root/lsxmc-install.log`.
* Hosts keep running when the console is unavailable; manage them directly in their host client.
