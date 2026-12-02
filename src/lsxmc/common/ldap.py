# SPDX-License-Identifier: GPL-2.0-only
"""A small LDAPv3 client (RFC 4511) for directory logins: simple bind, search and StartTLS.

Stdlib only (the appliance ships no python-ldap). It speaks just what a login needs: bind as the service
account, find the user, bind as the user to check the password, read the user's groups. Filters follow
RFC 4515, including extensible matches such as Active Directory's nested-group rule
``(member:1.2.840.113556.1.4.1941:=...)``.
"""
from __future__ import annotations

import socket
import ssl
import urllib.parse
from typing import Dict, List, Optional, Tuple

STARTTLS_OID = "1.3.6.1.4.1.1466.20037"
RESULT_TEXT = {0: "success", 1: "operations error", 2: "protocol error", 3: "time limit exceeded",
               4: "size limit exceeded", 7: "authentication method not supported", 8: "stronger authentication required",
               10: "referral", 32: "no such object", 34: "invalid DN syntax", 48: "inappropriate authentication",
               49: "invalid credentials", 50: "insufficient access rights", 51: "busy", 52: "unavailable",
               53: "unwilling to perform", 80: "other"}


class LdapError(Exception):
    """``kind``: network (server not reachable), tls, protocol, result (an LDAP result code), filter."""

    def __init__(self, message: str, kind: str = "protocol", code: int = -1):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.code = code


# -- BER -----------------------------------------------------------------------------------------------
def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _len(len(content)) + content


def ber_int(n: int, tag: int = 0x02) -> bytes:
    return tlv(tag, n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big", signed=True))


def ber_str(s, tag: int = 0x04) -> bytes:
    return tlv(tag, s.encode("utf-8") if isinstance(s, str) else bytes(s))


def ber_bool(b: bool) -> bytes:
    return tlv(0x01, b"\xff" if b else b"\x00")


def seq(*parts: bytes, tag: int = 0x30) -> bytes:
    return tlv(tag, b"".join(parts))


def decode(data: bytes, pos: int = 0) -> Tuple[int, bytes, int]:
    """One element at ``pos``: (tag, content, position after it)."""
    if pos + 2 > len(data):
        raise LdapError("truncated LDAP message")
    tag = data[pos]
    n = data[pos + 1]
    pos += 2
    if n & 0x80:
        k = n & 0x7F
        if k == 0 or k > 4 or pos + k > len(data):
            raise LdapError("bad BER length")
        n = int.from_bytes(data[pos:pos + k], "big")
        pos += k
    if pos + n > len(data):
        raise LdapError("truncated LDAP message")
    return tag, data[pos:pos + n], pos + n


def children(content: bytes) -> List[Tuple[int, bytes]]:
    out, pos = [], 0
    while pos < len(content):
        tag, c, pos = decode(content, pos)
        out.append((tag, c))
    return out


def _int(c: bytes) -> int:
    return int.from_bytes(c, "big", signed=True) if c else 0


# -- filters (RFC 4515) --------------------------------------------------------------------------------
def escape(value: str) -> str:
    """A value for use inside a filter: \\ * ( ) and NUL escaped as \\XX."""
    out = []
    for ch in value:
        if ch in "\\*()\x00":
            out.append("\\%02x" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


def _unescape(s: str) -> bytes:
    raw = s.encode("utf-8")
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i:i + 1] == b"\\":
            hx = raw[i + 1:i + 3]
            try:
                out.append(int(hx, 16))
            except ValueError:
                raise LdapError(f"bad escape in filter value {s!r}", "filter")
            i += 3
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


def parse_filter(text: str) -> bytes:
    text = text.strip()
    if not text.startswith("("):
        text = f"({text})"
    enc, pos = _filter(text, 0)
    if pos != len(text):
        raise LdapError(f"unexpected text after the filter: {text[pos:]!r}", "filter")
    return enc


def _filter(t: str, pos: int) -> Tuple[bytes, int]:
    if pos >= len(t) or t[pos] != "(":
        raise LdapError(f"'(' expected at position {pos} of the filter", "filter")
    pos += 1
    if pos >= len(t):
        raise LdapError("unterminated filter", "filter")
    op = t[pos]
    if op in "&|":
        pos += 1
        parts = []
        while pos < len(t) and t[pos] == "(":
            p, pos = _filter(t, pos)
            parts.append(p)
        if not parts:
            raise LdapError("empty & or | filter", "filter")
        enc = tlv(0xA0 if op == "&" else 0xA1, b"".join(parts))
    elif op == "!":
        p, pos = _filter(t, pos + 1)
        enc = tlv(0xA2, p)
    else:
        end = pos
        depth = 0
        while end < len(t) and not (t[end] == ")" and depth == 0):
            end += 1
        if end >= len(t):
            raise LdapError("unterminated filter item", "filter")
        enc = _item(t[pos:end])
        pos = end
    if pos >= len(t) or t[pos] != ")":
        raise LdapError("')' expected in the filter", "filter")
    return enc, pos + 1


def _item(s: str) -> bytes:
    for opstr, tag in ((":=", None), ("~=", 0xA8), (">=", 0xA5), ("<=", 0xA6)):
        if opstr in s:
            attr, value = s.split(opstr, 1)
            if tag is None:      # extensible: attr[:dn][:rule]:=value
                bits = attr.split(":")
                a, dn, rule = bits[0], False, ""
                for b in bits[1:]:
                    if b.lower() == "dn":
                        dn = True
                    elif b:
                        rule = b
                body = (ber_str(rule, 0x81) if rule else b"") + (ber_str(a, 0x82) if a else b"") + \
                    tlv(0x83, _unescape(value)) + (tlv(0x84, b"\xff") if dn else b"")
                return tlv(0xA9, body)
            return tlv(tag, ber_str(attr) + tlv(0x04, _unescape(value)))
    if "=" not in s:
        raise LdapError(f"bad filter item {s!r}", "filter")
    attr, value = s.split("=", 1)
    if not attr:
        raise LdapError(f"bad filter item {s!r}", "filter")
    if value == "*":
        return ber_str(attr, 0x87)
    if "*" in value:
        parts = value.split("*")
        subs = b""
        if parts[0]:
            subs += tlv(0x80, _unescape(parts[0]))
        for mid in parts[1:-1]:
            if mid:
                subs += tlv(0x81, _unescape(mid))
        if parts[-1]:
            subs += tlv(0x82, _unescape(parts[-1]))
        return tlv(0xA4, ber_str(attr) + seq(subs))
    return tlv(0xA3, ber_str(attr) + tlv(0x04, _unescape(value)))


def normalize_dn(dn: str) -> str:
    """For comparing DNs: case and spaces around , = + ignored."""
    out = []
    for rdn in _split_dn(dn):
        k, _, val = rdn.partition("=")
        out.append(f"{k.strip().lower()}={val.strip().lower()}")
    return ",".join(out)


def _split_dn(dn: str) -> List[str]:
    parts, cur, esc = [], [], False
    for ch in dn:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            cur.append(ch)
            esc = True
        elif ch == ",":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur or parts:
        parts.append("".join(cur))
    return [p for p in parts if p.strip()]


# -- connection ----------------------------------------------------------------------------------------
def parse_url(url: str) -> Tuple[str, str, int]:
    u = urllib.parse.urlsplit(url.strip())
    if u.scheme not in ("ldap", "ldaps") or not u.hostname:
        raise LdapError(f"{url!r}: use ldap://host[:port] or ldaps://host[:port]", "protocol")
    return u.scheme, u.hostname, u.port or (636 if u.scheme == "ldaps" else 389)


class Connection:
    def __init__(self, url: str, timeout: float = 10, starttls: bool = False, verify: bool = True,
                 ca_pem: str = ""):
        self.scheme, self.host, self.port = parse_url(url)
        self.timeout = timeout
        self.verify = verify
        self.ca_pem = ca_pem
        self.msgid = 0
        self.tls = False
        self._buf = b""
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout)
        except OSError as e:
            raise LdapError(f"cannot connect to {self.host}:{self.port}: {e.strerror or e}", "network")
        try:
            if self.scheme == "ldaps":
                self._wrap()
            elif starttls:
                self.starttls()
        except Exception:
            self.close()
            raise

    def _context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if self.ca_pem.strip():
            ctx.load_verify_locations(cadata=self.ca_pem)
        if not self.verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _wrap(self) -> None:
        try:
            self.sock = self._context().wrap_socket(self.sock, server_hostname=self.host)
        except ssl.SSLCertVerificationError as e:
            raise LdapError(f"the certificate of {self.host} is not trusted: {e.verify_message}. Add the CA "
                            "certificate, or turn off certificate verification for a test", "tls")
        except (ssl.SSLError, OSError) as e:
            raise LdapError(f"TLS with {self.host} failed: {e}", "tls")
        self.tls = True

    # -- framing
    def _send(self, op: bytes) -> int:
        self.msgid += 1
        try:
            self.sock.sendall(seq(ber_int(self.msgid), op))
        except OSError as e:
            raise LdapError(f"{self.host} closed the connection: {e}", "network")
        return self.msgid

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise LdapError(f"{self.host} did not answer in {self.timeout:g} s", "network")
            except OSError as e:
                raise LdapError(f"{self.host} closed the connection: {e}", "network")
            if not chunk:
                raise LdapError(f"{self.host} closed the connection", "network")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _recv(self) -> Tuple[int, int, bytes]:
        """(message id, protocol op tag, op content)."""
        head = self._recv_exact(2)
        if head[0] != 0x30:
            raise LdapError("not an LDAP server (unexpected answer)")
        n = head[1]
        extra = b""
        if n & 0x80:
            k = n & 0x7F
            if k == 0 or k > 4:
                raise LdapError("bad BER length")
            extra = self._recv_exact(k)
            n = int.from_bytes(extra, "big")
        if n > 16 * 1024 * 1024:
            raise LdapError("LDAP message too large")
        body = self._recv_exact(n)
        parts = children(body)
        if len(parts) < 2 or parts[0][0] != 0x02:
            raise LdapError("malformed LDAP message")
        return _int(parts[0][1]), parts[1][0], parts[1][1]

    def _wait(self, mid: int) -> Tuple[int, bytes]:
        while True:
            got, tag, c = self._recv()
            if got == 0 and tag == 0x78:          # notice of disconnection
                raise LdapError(f"{self.host} ended the session", "network")
            if got == mid:
                return tag, c

    @staticmethod
    def _result(c: bytes) -> Tuple[int, str]:
        parts = children(c)
        if len(parts) < 3:
            raise LdapError("malformed LDAP result")
        return _int(parts[0][1]), parts[2][1].decode("utf-8", "replace")

    def _check(self, c: bytes, what: str) -> None:
        code, msg = self._result(c)
        if code != 0:
            text = RESULT_TEXT.get(code, f"result {code}")
            raise LdapError(f"{what}: {text}" + (f" ({msg})" if msg else ""), "result", code)

    # -- operations
    def starttls(self) -> None:
        mid = self._send(seq(ber_str(STARTTLS_OID, 0x80), tag=0x77))
        tag, c = self._wait(mid)
        if tag != 0x78:
            raise LdapError("StartTLS: unexpected answer")
        self._check(c, "StartTLS")
        self._wrap()

    def bind(self, dn: str, password: str) -> None:
        if dn and not password:
            # an empty password makes an "unauthenticated bind" that many servers accept (RFC 4513 5.1.2)
            raise LdapError("bind: empty password", "result", 49)
        mid = self._send(seq(ber_int(3), ber_str(dn), ber_str(password, 0x80), tag=0x60))
        tag, c = self._wait(mid)
        if tag != 0x61:
            raise LdapError("bind: unexpected answer")
        self._check(c, "bind")

    def search(self, base: str, flt: str, attrs: List[str], scope: int = 2, limit: int = 0) -> List[dict]:
        """[{"dn": ..., "attrs": {lowercase name: [values]}}]"""
        req = seq(ber_str(base), ber_int(scope, 0x0A), ber_int(0, 0x0A), ber_int(limit), ber_int(int(self.timeout)),
                  ber_bool(False), parse_filter(flt), seq(*[ber_str(a) for a in attrs]), tag=0x63)
        mid = self._send(req)
        out: List[dict] = []
        while True:
            tag, c = self._wait(mid)
            if tag == 0x64:
                parts = children(c)
                dn = parts[0][1].decode("utf-8", "replace")
                attrs_out: Dict[str, List[str]] = {}
                for _t, a in children(parts[1][1]) if len(parts) > 1 else []:
                    ap = children(a)
                    name = ap[0][1].decode("utf-8", "replace").lower()
                    vals = [x.decode("utf-8", "replace") for _tt, x in children(ap[1][1])] if len(ap) > 1 else []
                    attrs_out[name] = vals
                out.append({"dn": dn, "attrs": attrs_out})
            elif tag == 0x73:          # search result reference (AD referrals): not followed
                continue
            elif tag == 0x65:
                code, msg = self._result(c)
                if code not in (0, 4, 10):   # size limit / referral still return what was found
                    raise LdapError(f"search in {base}: {RESULT_TEXT.get(code, f'result {code}')}"
                                    + (f" ({msg})" if msg else ""), "result", code)
                return out
            else:
                raise LdapError("search: unexpected answer")

    def close(self) -> None:
        try:
            self.sock.sendall(seq(ber_int(self.msgid + 1), tlv(0x42, b"")))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


def connect(urls: List[str], **kw) -> Connection:
    """The first server of the list that answers."""
    errors = []
    for u in urls:
        try:
            return Connection(u, **kw)
        except LdapError as e:
            if e.kind not in ("network",):
                raise
            errors.append(e.message)
    raise LdapError("no directory server answered: " + "; ".join(errors), "network")


def first(entry: Optional[dict], attr: str) -> str:
    if not entry:
        return ""
    vals = entry["attrs"].get(attr.lower()) or []
    return vals[0] if vals else ""
