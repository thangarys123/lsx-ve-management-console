# SPDX-License-Identifier: GPL-2.0-only
"""Directory logins (Active Directory / LDAP), like the identity sources of vCenter Server.

A user who has no local account logs in with the directory: the console binds with its service account,
finds the user, binds as the user to check the password and reads the user's groups. The first role mapping
whose group the user belongs to gives the role; a user in no mapped group cannot log in. The user then gets
a directory account in the console (source "ldap", no password stored), which keeps sessions, the audit log
and "disable" working as for local users. The role is read from the directory at every login.

Local accounts always log in locally, so an administrator can still log in when the directory is down.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from ..common import ldap, log
from ..common import validate as v

LOG = log.setup("lsxmc.directory")
META_KEY = "directory"
RE_LOGIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")

PRESETS = {
    "ad": {"user_filter": "(&(objectCategory=person)(objectClass=user)(sAMAccountName={username}))",
           "group_mode": "search",
           "group_filter": "(&(objectClass=group)(member:1.2.840.113556.1.4.1941:={dn}))",
           "attr_full_name": "displayName"},
    "openldap": {"user_filter": "(&(objectClass=inetOrgPerson)(uid={username}))", "group_mode": "search",
                 "group_filter": "(|(&(objectClass=groupOfNames)(member={dn}))(&(objectClass=groupOfUniqueNames)"
                                 "(uniqueMember={dn}))(&(objectClass=posixGroup)(memberUid={username})))",
                 "attr_full_name": "cn"},
}

DEFAULTS: Dict[str, Any] = {
    "enabled": False, "type": "ad", "servers": [], "starttls": False, "verify_certificate": True,
    "ca_certificate": "", "bind_dn": "", "bind_password": "", "user_base_dn": "", "group_base_dn": "",
    **PRESETS["ad"], "role_mappings": [], "timeout": 10,
}


class AuthFailed(Exception):
    """Wrong password, unknown user or no mapped group: the login is refused like a bad local password."""


class DirectoryDown(Exception):
    """The directory could not be asked (servers unreachable, TLS, bad service account)."""


def load(db) -> dict:
    try:
        stored = json.loads(db.get_meta(META_KEY) or "{}")
    except ValueError:
        stored = {}
    return {**DEFAULTS, **{k: val for k, val in stored.items() if k in DEFAULTS}}


def public(cfg: dict) -> dict:
    out = {k: val for k, val in cfg.items() if k != "bind_password"}
    out["bind_password_set"] = bool(cfg.get("bind_password"))
    out["presets"] = PRESETS
    return out


def _dn(val: Any, field: str, required: bool) -> str:
    s = v.string(val if val is not None else "", field, 0, 500).strip()
    if required and not s:
        raise v.ValidationError(field, "is required")
    if s and "=" not in s:
        raise v.ValidationError(field, "a distinguished name such as DC=example,DC=com")
    return s


def validate(body: dict, current: dict) -> dict:
    """The settings to store; an empty bind_password keeps the stored one."""
    cfg = dict(current)
    cfg["enabled"] = v.boolean(body.get("enabled", cfg["enabled"]), "enabled")
    cfg["type"] = v.choice(body.get("type", cfg["type"]), "type", ("ad", "openldap", "custom"))
    servers = body.get("servers", cfg["servers"])
    if isinstance(servers, str):
        servers = [s for s in re.split(r"[\s,]+", servers) if s]
    servers = v.list_of(servers, "servers", lambda x, f: v.string(x, f, 8, 300).strip(), 4)
    for s in servers:
        try:
            ldap.parse_url(s)
        except ldap.LdapError as e:
            raise v.ValidationError("servers", e.message)
    cfg["servers"] = servers
    cfg["starttls"] = v.boolean(body.get("starttls", cfg["starttls"]), "starttls")
    cfg["verify_certificate"] = v.boolean(body.get("verify_certificate", cfg["verify_certificate"]),
                                          "verify_certificate")
    ca = v.string(body.get("ca_certificate", cfg["ca_certificate"]) or "", "ca_certificate", 0, 64 * 1024).strip()
    if ca and "-----BEGIN CERTIFICATE-----" not in ca:
        raise v.ValidationError("ca_certificate", "PEM certificate(s) (-----BEGIN CERTIFICATE-----)")
    cfg["ca_certificate"] = ca
    cfg["bind_dn"] = _dn(body.get("bind_dn", cfg["bind_dn"]), "bind_dn", False)
    pw = body.get("bind_password")
    if isinstance(pw, str) and pw:
        if len(pw) > 256:
            raise v.ValidationError("bind_password", "at most 256 characters")
        cfg["bind_password"] = pw
    if not cfg["bind_dn"]:
        cfg["bind_password"] = ""
    cfg["user_base_dn"] = _dn(body.get("user_base_dn", cfg["user_base_dn"]), "user_base_dn", False)
    cfg["group_base_dn"] = _dn(body.get("group_base_dn", cfg["group_base_dn"]), "group_base_dn", False)
    for key in ("user_filter", "group_filter"):
        val = v.string(body.get(key, cfg[key]) or "", key, 0, 1000).strip()
        if key == "user_filter" and "{username}" not in val:
            raise v.ValidationError(key, "must contain {username}")
        if val:
            try:
                ldap.parse_filter(val.replace("{username}", "x").replace("{dn}", "cn=x"))
            except ldap.LdapError as e:
                raise v.ValidationError(key, e.message)
        cfg[key] = val
    cfg["group_mode"] = v.choice(body.get("group_mode", cfg["group_mode"]), "group_mode", ("search", "member_of"))
    cfg["attr_full_name"] = v.string(body.get("attr_full_name", cfg["attr_full_name"]) or "", "attr_full_name", 0, 64)
    cfg["timeout"] = v.integer(body.get("timeout", cfg["timeout"]), "timeout", 2, 60)

    def mapping(x, f):
        if not isinstance(x, dict):
            raise v.ValidationError(f, "{group, role}")
        return {"group": _dn(x.get("group"), f + ".group", True), "role": v.string(x.get("role"), f + ".role", 1, 40)}
    cfg["role_mappings"] = v.list_of(body.get("role_mappings", cfg["role_mappings"]), "role_mappings", mapping, 32)
    if cfg["enabled"]:
        if not cfg["servers"]:
            raise v.ValidationError("servers", "at least one server is required")
        if not cfg["user_base_dn"]:
            raise v.ValidationError("user_base_dn", "is required")
        if not cfg["role_mappings"]:
            raise v.ValidationError("role_mappings", "map at least one group to a role")
        if cfg["group_mode"] == "search" and not cfg["group_filter"]:
            raise v.ValidationError("group_filter", "is required")
    return cfg


def _conn(cfg: dict) -> ldap.Connection:
    return ldap.connect(cfg["servers"], timeout=cfg["timeout"], starttls=cfg["starttls"],
                        verify=cfg["verify_certificate"], ca_pem=cfg["ca_certificate"])


def _service_bind(c: ldap.Connection, cfg: dict) -> None:
    try:
        c.bind(cfg["bind_dn"], cfg["bind_password"]) if cfg["bind_dn"] else c.bind("", "")
    except ldap.LdapError as e:
        raise DirectoryDown(f"the service account cannot bind: {e.message}")


def _find_user(c: ldap.Connection, cfg: dict, username: str) -> dict:
    attrs = ["memberOf"] + ([cfg["attr_full_name"]] if cfg["attr_full_name"] else [])
    found = c.search(cfg["user_base_dn"], cfg["user_filter"].replace("{username}", ldap.escape(username)), attrs, limit=2)
    if not found:
        raise AuthFailed(f"no directory user {username}")
    if len(found) > 1:
        raise AuthFailed(f"the user filter matches more than one entry for {username}")
    return found[0]


def _groups(c: ldap.Connection, cfg: dict, entry: dict, username: str) -> List[str]:
    if cfg["group_mode"] == "member_of":
        return list(entry["attrs"].get("memberof") or [])
    flt = cfg["group_filter"].replace("{dn}", ldap.escape(entry["dn"])).replace("{username}", ldap.escape(username))
    return [g["dn"] for g in c.search(cfg["group_base_dn"] or cfg["user_base_dn"], flt, ["cn"], limit=1000)]


def role_for(cfg: dict, groups: List[str]) -> Optional[str]:
    have = {ldap.normalize_dn(g) for g in groups}
    for m in cfg["role_mappings"]:
        if ldap.normalize_dn(m["group"]) in have:
            return m["role"]
    return None


def authenticate(cfg: dict, username: str, password: str) -> dict:
    """{"dn", "full_name", "groups", "role"}; AuthFailed or DirectoryDown otherwise."""
    if not RE_LOGIN.match(username or ""):
        raise AuthFailed("not a directory user name")
    if not password:
        raise AuthFailed("empty password")
    try:
        with _conn(cfg) as c:
            _service_bind(c, cfg)
            entry = _find_user(c, cfg, username)
            try:
                c.bind(entry["dn"], password)
            except ldap.LdapError as e:
                if e.kind == "result" and e.code in (49, 53, 48):
                    raise AuthFailed(f"directory refused the password of {username}")
                raise
            _service_bind(c, cfg)        # read the groups with the service account again
            groups = _groups(c, cfg, entry, username)
    except ldap.LdapError as e:
        raise DirectoryDown(e.message)
    role = role_for(cfg, groups)
    if not role:
        raise AuthFailed(f"{username} is not in a group mapped to a role")
    return {"dn": entry["dn"], "full_name": ldap.first(entry, cfg["attr_full_name"]) if cfg["attr_full_name"] else "",
            "groups": groups, "role": role}


def test(cfg: dict, username: str = "", password: str = "") -> dict:
    """What Administration > Directory "Test" shows: each step and what it found."""
    steps: List[dict] = []
    out: Dict[str, Any] = {"ok": False, "steps": steps}
    try:
        c = _conn(cfg)
    except ldap.LdapError as e:
        steps.append({"step": "Connect", "ok": False, "detail": e.message})
        return out
    with c:
        steps.append({"step": "Connect", "ok": True,
                      "detail": f"{c.host}:{c.port}" + (" (TLS)" if c.tls else " (not encrypted)")})
        try:
            _service_bind(c, cfg)
            steps.append({"step": "Service account", "ok": True, "detail": cfg["bind_dn"] or "anonymous bind"})
        except DirectoryDown as e:
            steps.append({"step": "Service account", "ok": False, "detail": str(e)})
            return out
        if not username:
            out["ok"] = True
            return out
        try:
            entry = _find_user(c, cfg, username)
            steps.append({"step": "Find user", "ok": True, "detail": entry["dn"]})
        except (AuthFailed, ldap.LdapError) as e:
            steps.append({"step": "Find user", "ok": False, "detail": getattr(e, "message", str(e))})
            return out
        if password:
            try:
                c.bind(entry["dn"], password)
                steps.append({"step": "Password", "ok": True, "detail": "accepted"})
                _service_bind(c, cfg)
            except (ldap.LdapError, DirectoryDown) as e:
                steps.append({"step": "Password", "ok": False, "detail": getattr(e, "message", str(e))})
                return out
        try:
            groups = _groups(c, cfg, entry, username)
        except ldap.LdapError as e:
            steps.append({"step": "Groups", "ok": False, "detail": e.message})
            return out
        steps.append({"step": "Groups", "ok": True, "detail": f"{len(groups)} group(s)"})
        role = role_for(cfg, groups)
        steps.append({"step": "Role", "ok": bool(role), "detail": role or "no mapped group: the user cannot log in"})
        out.update(ok=bool(role), user={"dn": entry["dn"], "groups": groups, "role": role,
                                        "full_name": ldap.first(entry, cfg["attr_full_name"]) if cfg["attr_full_name"] else ""})
    return out
