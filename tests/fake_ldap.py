# SPDX-License-Identifier: GPL-2.0-only
"""A stand-in LDAP server (plain ldap://, dev and tests only) with a small Active Directory-like tree.

    python tests/fake_ldap.py 3389

Service account  CN=svc-lsxmc,OU=Service,DC=lab,DC=local   password Svc-Passw0rd!
Users            jdoe (LSX Admins), asmith (LSX Operators, nested in LSX Viewers), nobody (no group)
                 all with the password Passw0rd!
"""
from __future__ import annotations

import socketserver
import sys
import threading
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lsxmc.common.ldap import ber_int, ber_str, children, decode, seq, tlv, _int  # noqa: E402

BASE = "DC=lab,DC=local"
NESTED_RULE = "1.2.840.113556.1.4.1941"


def _entries() -> Dict[str, dict]:
    def user(cn, sam, display, groups):
        return {"objectClass": ["top", "person", "user"], "objectCategory": ["person"], "cn": [cn],
                "sAMAccountName": [sam], "displayName": [display], "memberOf": groups, "_password": "Passw0rd!"}
    admins = f"CN=LSX Admins,OU=Groups,{BASE}"
    ops = f"CN=LSX Operators,OU=Groups,{BASE}"
    viewers = f"CN=LSX Viewers,OU=Groups,{BASE}"
    e = {
        f"CN=svc-lsxmc,OU=Service,{BASE}": {"objectClass": ["user"], "cn": ["svc-lsxmc"], "_password": "Svc-Passw0rd!"},
        f"CN=John Doe,OU=People,{BASE}": user("John Doe", "jdoe", "John Doe", [admins]),
        f"CN=Alice Smith,OU=People,{BASE}": user("Alice Smith", "asmith", "Alice Smith", [ops]),
        f"CN=No Body,OU=People,{BASE}": user("No Body", "nobody", "No Body", []),
        admins: {"objectClass": ["group"], "cn": ["LSX Admins"], "member": [f"CN=John Doe,OU=People,{BASE}"]},
        ops: {"objectClass": ["group"], "cn": ["LSX Operators"], "member": [f"CN=Alice Smith,OU=People,{BASE}"]},
        viewers: {"objectClass": ["group"], "cn": ["LSX Viewers"], "member": [ops]},
    }
    return e


ENTRIES = _entries()


def _get(entry: dict, attr: str) -> List[str]:
    for k, v in entry.items():
        if k.lower() == attr.lower() and not k.startswith("_"):
            return v
    return []


def _nested_members(group_dn: str, seen=None) -> List[str]:
    seen = seen or set()
    out = []
    for m in _get(ENTRIES.get(group_dn, {}), "member"):
        if m.lower() in seen:
            continue
        seen.add(m.lower())
        out.append(m)
        out += _nested_members(m, seen)
    return out


def match(f_tag: int, f: bytes, dn: str, entry: dict) -> bool:
    if f_tag == 0xA0:
        return all(match(t, c, dn, entry) for t, c in children(f))
    if f_tag == 0xA1:
        return any(match(t, c, dn, entry) for t, c in children(f))
    if f_tag == 0xA2:
        t, c = children(f)[0]
        return not match(t, c, dn, entry)
    if f_tag == 0x87:
        return bool(_get(entry, f.decode()))
    if f_tag == 0xA3:
        (_, a), (_, val) = children(f)
        return val.decode().lower() in [x.lower() for x in _get(entry, a.decode())]
    if f_tag == 0xA9:
        parts = {t: c for t, c in children(f)}
        attr, rule, val = parts.get(0x82, b"").decode(), parts.get(0x81, b"").decode(), parts.get(0x83, b"").decode()
        if rule == NESTED_RULE and attr.lower() == "member":
            return val.lower() in [m.lower() for m in _nested_members(dn)]
        return val.lower() in [x.lower() for x in _get(entry, attr)]
    return False


class Handler(socketserver.BaseRequestHandler):
    def read_msg(self, buf: bytearray):
        while True:
            try:
                tag, content, end = decode(bytes(buf), 0)
                del buf[:end]
                return content
            except Exception:  # noqa: BLE001 - need more bytes
                chunk = self.request.recv(65536)
                if not chunk:
                    return None
                buf += chunk

    def send(self, mid: int, op: bytes) -> None:
        self.request.sendall(seq(ber_int(mid), op))

    def result(self, mid: int, tag: int, code: int, msg: str = "") -> None:
        self.send(mid, seq(ber_int(code, 0x0A), ber_str(""), ber_str(msg), tag=tag))

    def handle(self):
        buf = bytearray()
        bound = None
        while True:
            content = self.read_msg(buf)
            if content is None:
                return
            parts = children(content)
            mid, (tag, op) = _int(parts[0][1]), parts[1]
            if tag == 0x42:            # unbind
                return
            if tag == 0x60:            # bind
                p = children(op)
                dn, pw = p[1][1].decode(), p[2][1].decode()
                e = next((v for k, v in ENTRIES.items() if k.lower() == dn.lower()), None)
                if dn == "" and pw == "":
                    bound = ""
                    self.result(mid, 0x61, 0)
                elif e and e.get("_password") == pw:
                    bound = dn
                    self.result(mid, 0x61, 0)
                else:
                    self.result(mid, 0x61, 49, "80090308: LdapErr: DSID-0C09044E, data 52e")
            elif tag == 0x63:          # search
                if not bound:
                    self.result(mid, 0x65, 1, "000004DC: a successful bind must be completed")
                    continue
                p = children(op)
                base = p[0][1].decode().lower()
                ftag, fc = p[6]
                want = [a.decode() for _t, a in children(p[7][1])]
                for dn, e in ENTRIES.items():
                    if not dn.lower().endswith(base) or not match(ftag, fc, dn, e):
                        continue
                    attrs = b"".join(seq(ber_str(a), tlv(0x31, b"".join(ber_str(x) for x in _get(e, a))))
                                     for a in want if _get(e, a))
                    self.send(mid, seq(ber_str(dn), seq(attrs), tag=0x64))
                self.result(mid, 0x65, 0)
            elif tag == 0x77:          # extended (StartTLS): not offered
                self.send(mid, seq(ber_int(2, 0x0A), ber_str(""), ber_str("StartTLS not supported"), tag=0x78))
            else:
                self.result(mid, 0x65, 53)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start(port: int = 0) -> Server:
    srv = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    s = Server(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 3389), Handler)
    print(f"fake LDAP server on ldap://127.0.0.1:{s.server_address[1]} (base {BASE})", flush=True)
    s.serve_forever()
