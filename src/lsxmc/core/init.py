# SPDX-License-Identifier: GPL-2.0-only
"""lsxmc-init: appliance initialisation of the LSX-VE Management Console (runs as root once per boot).

* prepares directories, ownership and SELinux labels
* generates the self-signed management certificate on first boot
* writes the console banner (/etc/issue.d) with the management URL
* records a hardware/health snapshot in /run/lsxmc/host.json
"""
from __future__ import annotations

import grp
import json
import os
import pwd
import sys
import time
from pathlib import Path

from .. import PRODUCT, __version__
from ..common import config, log, proc
from ..host import hardware

LOG = log.setup("lsxmc.init")

def _chown(path: Path, user: str, group: str, mode: int) -> None:
    try:
        os.chown(path, pwd.getpwnam(user).pw_uid, grp.getgrnam(group).gr_gid)
        os.chmod(path, mode)
    except (KeyError, OSError) as e:
        LOG.warning("cannot set ownership of %s: %s", path, e)


def prepare_dirs() -> None:
    for d, owner, mode in ((config.STATE_DIR, ("lsxmc", "lsxmc"), 0o750), (config.ETC_DIR, ("lsxmc", "lsxmc"), 0o750),
                           (config.TLS_DIR, ("lsxmc", "lsxmc"), 0o750), (config.LOG_DIR, ("lsxmc", "lsxmc"), 0o750),
                           (config.RUN_DIR, ("root", "lsxmc"), 0o750)):
        d.mkdir(parents=True, exist_ok=True)
        _chown(d, owner[0], owner[1], mode)
    if proc.which("/usr/sbin/restorecon"):
        proc.run(["/usr/sbin/restorecon", "-R", str(config.ETC_DIR), str(config.STATE_DIR),
                  str(config.LOG_DIR)],
                 check=False, timeout=300)


def ensure_certificate() -> None:
    from ..api import tls
    if tls.CERT.exists() and tls.KEY.exists():
        return
    mg = hardware.management_addresses()
    ips = [a.split("/")[0] for a in mg["ipv4"] + mg["ipv6"]]
    LOG.info("generating self-signed TLS certificate for %s %s", hardware.hostname(), ips)
    tls.generate_self_signed(hardware.hostname(), ips)
    for f in (tls.CERT, tls.KEY):
        _chown(f, "lsxmc", "lsxmc", 0o600 if f == tls.KEY else 0o644)


def write_issue() -> None:
    mg = hardware.management_addresses()
    url = f"https://{mg['ipv4'][0].split('/')[0]}/" if mg["ipv4"] else "(no IPv4 address - configure networking)"
    lines = [
        "",
        f"  {PRODUCT} {__version__}",
        f"  Host: \\n    Kernel: \\r",
        f"  Manage this host from a web browser: {url}",
        "  Local console: press Alt+F1. Shell login: this terminal.",
        "",
    ]
    issue_d = Path("/etc/issue.d")
    issue_d.mkdir(exist_ok=True)
    (issue_d / "50-lsxmc.issue").write_text("\n".join(lines) + "\n")


def main() -> None:
    if os.geteuid() != 0:
        print("lsxmc-init must run as root", file=sys.stderr)
        sys.exit(1)
    started = time.time()
    prepare_dirs()
    try:
        ensure_certificate()
    except Exception as e:  # never block boot
        LOG.error("certificate generation failed: %s", e)
    write_issue()
    snap = {"version": __version__, "booted": hardware.boot_time(), "initialised": time.time(),
            "cpu": hardware.cpu_info(), "memory": hardware.memory_info(),
            "firmware": hardware.firmware_mode(), "management": hardware.management_addresses()}
    (config.RUN_DIR / "host.json").write_text(json.dumps(snap, indent=2))
    LOG.info("appliance initialised in %.1fs", time.time() - started)


if __name__ == "__main__":
    main()
