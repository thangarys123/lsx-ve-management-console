#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Install the LSX-MC payload onto a Rocky Linux 9 system.
# Used by the LSX-MC installer (%post, chroot) and for manual installs:
#     ./install-lsxmc.sh [payload-dir]
# payload-dir must contain python/lsxmc, web/, packaging/ (default: script dir).
set -euo pipefail
P="${1:-$(cd "$(dirname "$0")" && pwd)}"
PK="$P/packaging"
VERSION="$(cat "$P/VERSION" 2>/dev/null || echo 1.0.0)"
log() { echo "[lsxmc-install] $*"; }

[ -d "$P/python/lsxmc" ] || { echo "payload not found in $P" >&2; exit 1; }

log "installing LSX-MC $VERSION from $P"
install -d -m 0755 /usr/lib/lsxmc/python /usr/libexec/lsxmc /usr/share/lsxmc
rm -rf /usr/lib/lsxmc/python/lsxmc /usr/share/lsxmc/web
cp -r "$P/python/lsxmc" /usr/lib/lsxmc/python/
find /usr/lib/lsxmc/python -name '__pycache__' -prune -exec rm -rf {} +
cp -r "$P/web" /usr/share/lsxmc/web
chmod -R u=rwX,go=rX /usr/lib/lsxmc /usr/share/lsxmc
python3 -m compileall -q /usr/lib/lsxmc/python >/dev/null || true
echo "$VERSION" > /usr/share/lsxmc/VERSION

for b in api agent init dcui; do install -m 0755 "$PK/bin/lsxmc-$b" /usr/libexec/lsxmc/lsxmc-$b; done
install -m 0755 "$PK/bin/lsxmc-admin" /usr/sbin/lsxmc-admin

install -m 0644 "$PK"/systemd/*.service "$PK"/systemd/*.timer /usr/lib/systemd/system/
install -m 0644 "$PK/etc/lsxmc.sysusers" /usr/lib/sysusers.d/lsxmc.conf
install -m 0644 "$PK/etc/lsxmc.tmpfiles" /usr/lib/tmpfiles.d/lsxmc.conf
install -m 0644 "$PK/etc/lsxmc-firewalld.xml" /usr/lib/firewalld/services/lsxmc.xml
install -m 0644 "$PK/etc/90-lsxmc.sysctl" /usr/lib/sysctl.d/90-lsxmc.conf
# no Bluetooth on the appliance (laptops: missing firmware, error messages at every boot)
install -d -m 0755 /etc/modprobe.d
install -m 0644 "$PK/etc/lsxmc-modprobe-bluetooth.conf" /etc/modprobe.d/lsxmc-bluetooth.conf
# no nouveau: an NVIDIA card next to integrated graphics took over the console
install -m 0644 "$PK/etc/lsxmc-modprobe-nouveau.conf" /etc/modprobe.d/lsxmc-nouveau.conf
# never suspend (laptop lid, sleep keys, idle): the console keeps watching its hosts
install -d -m 0755 /etc/systemd/logind.conf.d /etc/systemd/sleep.conf.d
install -m 0644 "$PK/etc/lsxmc-logind.conf" /etc/systemd/logind.conf.d/90-lsxmc.conf
install -m 0644 "$PK/etc/lsxmc-sleep.conf" /etc/systemd/sleep.conf.d/90-lsxmc.conf
# LSX-MC logs: /var/log/lsxmc (own "oslog" partition on installed hosts), rotated by size
install -d -m 0755 /etc/rsyslog.d /etc/logrotate.d
install -m 0644 "$PK/etc/lsxmc-rsyslog.conf" /etc/rsyslog.d/40-lsxmc-local.conf
install -m 0644 "$PK/etc/lsxmc-logrotate" /etc/logrotate.d/lsxmc
# check sizes every hour (the stock timer is daily): a busy day must not fill the 250 MiB partition
install -d -m 0755 /etc/systemd/system/logrotate.timer.d
install -m 0644 "$PK/etc/lsxmc-logrotate-timer.conf" /etc/systemd/system/logrotate.timer.d/90-lsxmc.conf

# service account and directories
systemd-sysusers /usr/lib/sysusers.d/lsxmc.conf
usermod -a -G systemd-journal lsxmc
systemd-tmpfiles --create /usr/lib/tmpfiles.d/lsxmc.conf
[ -f /etc/lsxmc/lsxmc.conf ] || install -m 0640 -o lsxmc -g lsxmc "$PK/etc/lsxmc.conf" /etc/lsxmc/lsxmc.conf

# SELinux labels
if command -v semanage >/dev/null 2>&1; then
    restorecon -R /usr/lib/lsxmc /usr/libexec/lsxmc /usr/share/lsxmc /etc/lsxmc 2>/dev/null || true
    # the log partition's root is not owned by any package; label it var_log_t so rsyslog may write
    install -d -m 0750 /var/log/lsxmc
    restorecon -R /var/log/lsxmc 2>/dev/null || true
fi

# product identity
sed -e "s/@VERSION@/$VERSION/" "$PK/etc/os-release.lsxmc" > /etc/lsxmc-release
cat > /etc/motd <<MOTD

  LSX-VE Management Console $VERSION
  Manage your LSX-VE hosts with a web browser: https://<management-ip>/
  Local administration: lsxmc-admin, journalctl -u lsxmc-api

MOTD

# boot menu: the installer's look, always shown (5 s), with a memtest86+ entry
if [ -d "$P/boot" ] && [ -d /etc/grub.d ]; then
    install -d -m 0755 /boot/lsxmc
    install -m 0644 "$P/boot/memtest64.efi" "$P/boot/memtest64.bin" /boot/lsxmc/
    install -m 0755 "$PK/grub/05_lsxmc_theme" "$PK/grub/39_lsxmc_memtest" /etc/grub.d/
    if [ -f /etc/default/grub ]; then
        sed -i -e '/^GRUB_TIMEOUT_STYLE=/d' /etc/default/grub
        echo 'GRUB_TIMEOUT_STYLE=menu' >> /etc/default/grub
    fi
    grub2-editenv - unset menu_auto_hide 2>/dev/null || true
    if [ -f /boot/grub2/grub.cfg ] || [ -n "${LSXMC_OFFLINE:-}" ]; then
        grub2-mkconfig -o /boot/grub2/grub.cfg >/dev/null 2>&1 || log "warning: grub2-mkconfig failed (boot menu unchanged)"
    fi
fi

# no generic management panels on an LSX-MC host
for u in cockpit.socket cockpit.service; do systemctl disable --now "$u" 2>/dev/null || true; done
rm -f /etc/issue.d/cockpit.issue /etc/motd.d/cockpit 2>/dev/null || true

systemctl enable lsxmc-init.service lsxmc-agent.service lsxmc-api.service lsxmc-dcui.service lsxmc-syslog-console.service lsxmc-log-purge.timer

systemctl mask getty@tty1.service
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
systemctl set-default multi-user.target

if [ -n "${LSXMC_UPDATE:-}" ]; then
    # update of a running host (lsxmc-agent): reload the service definition instead of offline edits
    if systemctl is-active firewalld >/dev/null 2>&1; then firewall-cmd --reload >/dev/null || true; fi
elif systemctl is-enabled firewalld >/dev/null 2>&1 || [ -n "${LSXMC_OFFLINE:-}" ]; then
    firewall-offline-cmd --add-service=lsxmc >/dev/null
    firewall-offline-cmd --remove-service=cockpit >/dev/null 2>&1 || true
fi
command -v tuned-adm >/dev/null 2>&1 && systemctl enable tuned 2>/dev/null && \
    { mkdir -p /etc/tuned; echo virtual-guest > /etc/tuned/active_profile; echo manual > /etc/tuned/profile_mode; } || true

log "LSX-MC installed"
