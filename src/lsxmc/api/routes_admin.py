# SPDX-License-Identifier: GPL-2.0-only
"""Appliance administration: alarms, alarm e-mail, remote syslog, SNMP, power policy, lockdown mode, account
lockout policy and support bundles."""
from __future__ import annotations

import json
import os
import re
import time

from ..common import config, validate as v
from ..host import hardware
from .context import Ctx, handler
from .httpd import HTTPError, Request, Response, json_response

RE_BUNDLE = re.compile(r"^lsxmc-support-[A-Za-z0-9._-]{1,120}\.tar\.gz$")


def _write_json(path, data: dict, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def register(ctx: Ctx) -> None:
    r = ctx.router
    host = hardware.hostname

    def event(req: Request, msg: str, sev: str = "info") -> None:
        ctx.bus.event(sev, "host", msg, "host", host(), req.username)

    # -- alarms ------------------------------------------------------------
    @handler
    async def alarms_get(req: Request) -> Response:
        return json_response({"alarms": ctx.alarms.list(), "settings": ctx.alarms.settings()})

    @handler
    async def alarm_ack(req: Request) -> Response:
        key = v.string(req.params["id"], "id", 3, 200)
        try:
            a = ctx.alarms.acknowledge(key, req.username)
        except KeyError:
            raise HTTPError(404, "alarm not found or already cleared", "not_found")
        ctx.audit(req, "alarm.acknowledge", key)
        return json_response(a)

    @handler
    async def alarm_settings(req: Request) -> Response:
        s = ctx.alarms.save_settings(req.json())
        ctx.audit(req, "alarm.settings", host())
        await ctx.run(ctx.alarms.evaluate)
        return json_response({"alarms": ctx.alarms.list(), "settings": s})

    @handler
    async def alarm_email_get(req: Request) -> Response:
        return json_response(ctx.alarms.email_settings())

    @handler
    async def alarm_email_put(req: Request) -> Response:
        res = ctx.alarms.save_email(req.json())
        ctx.audit(req, "alarm.email", host(), enabled=res["enabled"], recipients=res["recipients"])
        event(req, "Alarm e-mail notification settings changed")
        return json_response(res)

    @handler
    async def alarm_email_test(req: Request) -> Response:
        try:
            await ctx.run(ctx.alarms.send_test)
        except v.ValidationError:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPError(502, f"The test message could not be sent: {e}", "smtp_failed")
        ctx.audit(req, "alarm.email.test", host())
        return json_response({"message": "Test message sent"})

    # -- agent-backed host settings ----------------------------------------
    def agent_get(op: str):
        @handler
        async def h(req: Request) -> Response:
            return json_response(await ctx.run(ctx.agent.call, op, timeout=60))
        return h

    def agent_set(op: str, action: str, message: str, build, timeout: int = 180):
        @handler
        async def h(req: Request) -> Response:
            args = build(req.json())
            safe = {k: val for k, val in args.items() if k not in ("community", "users", "traps", "ca_pem")}
            try:
                res = await ctx.run(ctx.agent.call, op, timeout=timeout, **args)
            except Exception:
                ctx.audit(req, action, host(), "failure", **safe)
                raise
            ctx.audit(req, action, host(), **safe)
            event(req, message.format(**args), "warning" if action == "host.lockdown" else "info")
            return json_response(res)
        return h

    def syslog_args(b):
        t = b.get("targets", [])
        if not isinstance(t, list):
            raise v.ValidationError("targets", "must be a list")
        return {"targets": t, "severity": b.get("severity") or "debug", "ca_pem": b.get("ca_pem")}

    def snmp_args(b):
        return {"enabled": v.boolean(v.require(b, "enabled"), "enabled"), "community": b.get("community") or None,
                "sources": b.get("sources") or [], "location": b.get("location") or "",
                "contact": b.get("contact") or "", "users": b.get("users"), "traps": b.get("traps")}

    # -- account lockout (local web UI accounts) ---------------------------
    @handler
    async def policy_get(req: Request) -> Response:
        return json_response({k: ctx.cfg[k] for k in ("login_max_failures", "login_lockout_seconds",
                                                      "session_idle_minutes") if k in ctx.cfg})

    @handler
    async def policy_put(req: Request) -> Response:
        b = req.json()
        new = {}
        if "login_max_failures" in b:
            new["login_max_failures"] = v.integer(b["login_max_failures"], "login_max_failures", 0, 100)
        if "login_lockout_seconds" in b:
            new["login_lockout_seconds"] = v.integer(b["login_lockout_seconds"], "login_lockout_seconds", 0, 86400)
        if not new:
            raise v.ValidationError("body", "nothing to change")

        def save():
            try:
                with open(config.CONFIG_FILE, encoding="utf-8") as fh:
                    data = json.load(fh)
                if not isinstance(data, dict):
                    data = {}
            except FileNotFoundError:
                data = {}
            data.update(new)
            _write_json(config.CONFIG_FILE, data, 0o640)
        await ctx.run(save)
        ctx.cfg.update(new)       # AuthService shares this dict: applies without a restart
        ctx.audit(req, "security.policy", host(), **new)
        event(req, "Account lockout policy changed")
        return await policy_get(req)

    # -- support bundle -------------------------------------------------------
    def bundles():
        d = config.SUPPORT_DIR
        if not d.is_dir():
            return []
        out = []
        for p in d.iterdir():
            if RE_BUNDLE.match(p.name):
                st = p.stat()
                out.append({"name": p.name, "size": st.st_size, "created": st.st_mtime})
        return sorted(out, key=lambda x: -x["created"])

    @handler
    async def bundle_list(req: Request) -> Response:
        return json_response(await ctx.run(bundles))

    @handler
    async def bundle_create(req: Request) -> Response:
        ctx.audit(req, "host.support_bundle", host())

        def run(tc):
            tc.progress(10, "Collecting logs and configuration")
            res = ctx.agent.call("host.support_bundle", timeout=900)
            return {"message": f"Support bundle {res['name']} created", **res}
        t = ctx.tasks.submit("host.support_bundle", "Generate support bundle", run, req.username, "host:bundle",
                             host(), "host")
        return json_response(t, 202)

    @handler
    async def bundle_download(req: Request) -> Response:
        name = v.string(req.params["name"], "name", 1, 160, RE_BUNDLE)
        p = config.SUPPORT_DIR / name
        if not p.is_file():
            raise HTTPError(404, "support bundle not found", "not_found")
        ctx.audit(req, "host.support_bundle.download", name)
        return Response(200, b"", {"Content-Type": "application/gzip",
                                   "Content-Disposition": f'attachment; filename="{name}"',
                                   "Cache-Control": "no-store"}, file_path=p)

    r.add("GET", "/api/v1/alarms", alarms_get, "host.view")
    r.add("POST", "/api/v1/alarms/{id}/ack", alarm_ack, "host.config")
    r.add("PUT", "/api/v1/alarms/settings", alarm_settings, "host.config")
    r.add("GET", "/api/v1/alarms/email", alarm_email_get, "host.config")
    r.add("PUT", "/api/v1/alarms/email", alarm_email_put, "host.config")
    r.add("POST", "/api/v1/alarms/email/test", alarm_email_test, "host.config")
    r.add("GET", "/api/v1/host/syslog", agent_get("host.get_syslog"), "host.view")
    r.add("PUT", "/api/v1/host/syslog", agent_set("host.set_syslog", "host.syslog", "Remote syslog configuration changed",
                                                  syslog_args), "host.config")
    r.add("GET", "/api/v1/host/snmp", agent_get("host.get_snmp"), "host.view")
    r.add("PUT", "/api/v1/host/snmp", agent_set("host.set_snmp", "host.snmp", "SNMP agent configuration changed",
                                                snmp_args), "host.config")
    r.add("GET", "/api/v1/host/power-policy", agent_get("host.get_power_policy"), "host.view")
    r.add("PUT", "/api/v1/host/power-policy", agent_set("host.set_power_policy", "host.power_policy",
                                                        "Power policy set to {policy}",
                                                        lambda b: {"policy": v.string(v.require(b, "policy"), "policy",
                                                                                      1, 40)}), "host.config")
    r.add("GET", "/api/v1/host/lockdown", agent_get("host.get_lockdown"), "host.view")
    r.add("PUT", "/api/v1/host/lockdown", agent_set("host.set_lockdown", "host.lockdown", "Lockdown mode set to {mode}",
                                                    lambda b: {"mode": v.choice(v.require(b, "mode"), "mode",
                                                                                ("disabled", "normal", "strict"))}),
          "security.manage")
    r.add("GET", "/api/v1/host/security-policy", policy_get, "host.view")
    r.add("PUT", "/api/v1/host/security-policy", policy_put, "security.manage")
    r.add("GET", "/api/v1/host/support-info", agent_get("host.support_info"), "host.view")
    r.add("GET", "/api/v1/host/support-bundles", bundle_list, "host.config")
    r.add("POST", "/api/v1/host/support-bundles", bundle_create, "host.config")
    r.add("GET", "/api/v1/host/support-bundles/{name}", bundle_download, "host.config")
