# SPDX-License-Identifier: GPL-2.0-only
"""lsxmc-api: the API and web client of the LSX-VE Management Console."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import signal
import sys
import time

from .. import PRODUCT, __version__
from ..agent.client import AgentClient
from ..common import config, db as dbm, log, security
from ..host.metrics import HostSampler
from ..inventory.manager import Inventory
from . import alarms, routes_admin, routes_host, routes_inventory, routes_security, tls
from .auth import AuthService
from .context import Ctx
from .events import EventBus, TaskManager
from .httpd import HTTPServer, Router, redirect_server

LOG = log.setup("lsxmc.api")

FIRSTBOOT_ADMIN = config.ETC_DIR / "firstboot-admin.json"

def bootstrap_admin(db: dbm.Database) -> None:
    """Import the administrator account created by the installer (one-shot)."""
    if FIRSTBOOT_ADMIN.exists():
        try:
            data = json.loads(FIRSTBOOT_ADMIN.read_text())
            username = data["username"]
            h = data["password_hash"]
            if not (h.startswith("scrypt$") or h.startswith(("$6$", "$5$"))):
                raise ValueError("unsupported password hash format")
            if not db.one("SELECT id FROM users WHERE username=?", (username,)):
                dbm.create_user(db, username, h, "Administrator", data.get("full_name", "Administrator"))
                db.audit("installer", "local", "security.user.create", username, "success", {"role": "Administrator"})
                LOG.info("imported installer administrator account %s", username)
            FIRSTBOOT_ADMIN.unlink()
        except (OSError, ValueError, KeyError) as e:
            LOG.error("cannot import installer administrator: %s", e)
    if not db.one("SELECT id FROM users LIMIT 1"):
        pw = os.environ.get("LSXMC_DEV_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
        dbm.create_user(db, "admin", security.hash_password(pw), "Administrator", "Administrator", must_change=True)
        msg = "No accounts existed: created 'admin' (password must be changed at first login)."
        if config.DEV:
            LOG.warning("%s password=%s", msg, pw)
        else:
            (config.ETC_DIR / "initial-admin-password").write_text(pw + "\n")
            os.chmod(config.ETC_DIR / "initial-admin-password", 0o600)
            LOG.warning("%s Password stored in %s", msg, config.ETC_DIR / "initial-admin-password")


def build_ctx(cfg: dict) -> Ctx:
    db = dbm.Database(config.DB_FILE)
    bus = EventBus(db)
    tasks = TaskManager(db, bus)
    auth = AuthService(db, cfg)
    ctx = Ctx(cfg=cfg, db=db, bus=bus, tasks=tasks, auth=auth, agent=AgentClient(),
              sampler=HostSampler(cfg["metrics_history"]), router=Router())
    ctx.inventory = Inventory(db, bus, cfg)
    return ctx


async def metrics_loop(ctx: Ctx) -> None:
    interval = max(1, ctx.cfg["metrics_interval"])
    while True:
        await asyncio.sleep(interval)
        try:
            s = ctx.sampler.sample()
            ctx.bus.broadcast("metrics", {"host": s})
        except Exception:  # pragma: no cover
            LOG.exception("metrics sampling failed")


async def alarm_loop(ctx: Ctx) -> None:
    await asyncio.sleep(20)
    while True:
        try:
            await ctx.run(ctx.alarms.evaluate)
        except Exception:  # pragma: no cover
            LOG.exception("alarm evaluation failed")
        await asyncio.sleep(30)


async def update_loop(ctx: Ctx) -> None:
    """Look for a newer release every day at 17:00 host time (update.CHECK_HOUR); a host that was off
    then checks a few minutes after it starts. Nothing is installed automatically."""
    from ..host import update
    await asyncio.sleep(120)
    announced = None
    while True:
        try:
            if update.due():
                st = await ctx.run(update.check, None,
                                   lambda r, i=None: ctx.agent.call("host.rpm_status", timeout=120, rpms=r, install=i or []))
                latest = st.get("latest") or {}
                if st.get("available") and (latest["version"], latest["build"]) != announced:
                    announced = (latest["version"], latest["build"])
                    beta = " (beta)" if latest.get("channel") == "beta" else ""
                    LOG.info("LSX-VE Management Console %s (build %s) is available", latest["version"], latest["build"])
                    ctx.bus.event("info", "host", f"LSX-VE Management Console {latest['version']}{beta} is available "
                                                  "(Administration > Update)", "host", "host", "system")
        except Exception:  # pragma: no cover
            LOG.exception("update check failed")
        await asyncio.sleep(60)


async def inventory_loop(ctx: Ctx) -> None:
    """Read every LSX-VE host of the inventory every host_poll_seconds."""
    await asyncio.sleep(1)
    while True:
        try:
            ctx.inventory.poll_all(ctx.run_soon)
        except Exception:  # pragma: no cover
            LOG.exception("inventory polling failed")
        await asyncio.sleep(max(5, int(ctx.cfg.get("host_poll_seconds", 20))))


async def housekeeping(ctx: Ctx) -> None:
    last_prune = 0.0
    while True:
        await asyncio.sleep(60)
        try:
            ctx.auth.purge_expired()
            now = time.time()
            for k in [k for k, t in ctx.console_tickets.items() if t["expires"] < now]:
                ctx.console_tickets.pop(k, None)
            if now - last_prune > 86400:
                ctx.db.prune()
                last_prune = now
        except Exception:  # pragma: no cover
            LOG.exception("housekeeping failed")


async def amain() -> None:
    cfg = config.load()
    config.ensure_dirs()
    if cfg.get("_config_error"):
        LOG.error("configuration error, using defaults: %s", cfg["_config_error"])
    ctx = build_ctx(cfg)
    bootstrap_admin(ctx.db)
    ctx.alarms = alarms.AlarmManager(ctx)
    loop = asyncio.get_running_loop()
    ctx.bus.attach(loop)

    use_tls = not (config.DEV and os.environ.get("LSXMC_DEV_TLS") != "1")
    if use_tls:
        await ctx.run(tls.ensure)
        ctx.ssl_ctx = tls.make_context()
    routes_security.register(ctx, secure_cookie=use_tls)
    routes_host.register(ctx)
    routes_admin.register(ctx)
    routes_inventory.register(ctx)

    server = HTTPServer(ctx.router, config.WEB_ROOT, ctx.auth.middleware)
    server.hsts = use_tls
    srv = await asyncio.start_server(server.handle_connection, cfg["listen_address"], cfg["https_port"],
                                     ssl=ctx.ssl_ctx, limit=64 * 1024, backlog=256)
    servers = [srv]
    if use_tls and cfg["http_redirect_port"]:
        try:
            servers.append(await asyncio.start_server(
                lambda r, w: redirect_server(r, w, cfg["https_port"]), cfg["listen_address"], cfg["http_redirect_port"]))
        except OSError as e:
            LOG.warning("HTTP redirect listener disabled: %s", e)
    scheme = "https" if use_tls else "http"
    LOG.info("%s %s management API listening on %s://%s:%s", PRODUCT, __version__, scheme, cfg["listen_address"],
             cfg["https_port"])
    ctx.bus.event("info", "host", f"{PRODUCT} services started")
    bg = [asyncio.ensure_future(metrics_loop(ctx)), asyncio.ensure_future(housekeeping(ctx)),
          asyncio.ensure_future(inventory_loop(ctx)), asyncio.ensure_future(alarm_loop(ctx)),
          asyncio.ensure_future(update_loop(ctx))]

    stop = asyncio.Event()
    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    finally:
        for t in bg:
            t.cancel()
        for s in servers:
            s.close()
        LOG.info("shutting down")


def main() -> None:
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
