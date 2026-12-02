# SPDX-License-Identifier: GPL-2.0-only
"""HTTPS client of one LSX-VE host.

The console trusts a host by the SHA-256 thumbprint of its certificate, which the administrator accepts when
the host is added (vCenter: "Security Alert ... Thumbprint"). Every connection checks it: a changed
certificate stops all traffic to that host until the new thumbprint is accepted.

After it is added, the console works with the bearer token the host gave it (account ``lsxmc`` on the host,
like vpxuser on ESXi). The administrator's password is used once, to join, and is never stored.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import tempfile
import os
from typing import Any, Optional, Tuple

RE_HOSTNAME = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
MAX_RESPONSE = 32 * 1024 * 1024


class HostError(Exception):
    """A host could not be reached or refused a request. ``kind``: network, thumbprint, auth, http, protocol."""

    def __init__(self, message: str, kind: str = "network", status: int = 0, code: str = ""):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.status = status
        self.code = code


def valid_address(address: str) -> bool:
    if not isinstance(address, str) or not address or len(address) > 253:
        return False
    try:
        ipaddress.ip_address(address)
        return True
    except ValueError:
        return bool(RE_HOSTNAME.match(address))


def thumbprint_of(der: bytes) -> str:
    """SHA-256 of the DER certificate as vCenter shows it: upper-case hex pairs joined by ':'."""
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def host_header(address: str, port: int) -> str:
    a = f"[{address}]" if ":" in address else address
    return a if port == 443 else f"{a}:{port}"


def _cert_details(der: bytes) -> dict:
    """Subject, issuer and validity of a certificate the console has not verified (CPython's decoder)."""
    out = {"subject": "", "issuer": "", "not_before": "", "not_after": "", "san": []}
    path = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as fh:
            fh.write(ssl.DER_cert_to_PEM_cert(der))
            path = fh.name
        d = ssl._ssl._test_decode_cert(path)   # type: ignore[attr-defined]  # noqa: SLF001

        def name(rdns) -> str:
            return ", ".join(f"{k}={v}" for rdn in rdns or () for k, v in rdn)
        out.update(subject=name(d.get("subject")), issuer=name(d.get("issuer")),
                   not_before=d.get("notBefore", ""), not_after=d.get("notAfter", ""),
                   san=[v for _k, v in d.get("subjectAltName", ())])
    except Exception:  # noqa: BLE001 - the thumbprint alone is enough to decide
        pass
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    return out


def _context() -> ssl.SSLContext:
    # the certificate is pinned by its thumbprint (checked after the handshake), not by a CA
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


class HostClient:
    def __init__(self, address: str, port: int = 443, thumbprint: str = "", token: str = "", timeout: float = 15,
                 plain: bool = False):
        self.address = address
        self.port = int(port)
        self.thumbprint = thumbprint
        self.token = token
        self.timeout = timeout
        self.plain = plain          # development only (LSXMC_DEV_PLAIN_HOSTS=1): an LSX-VE dev API without TLS

    # -- connection ----------------------------------------------------------------------------------
    def _connect(self) -> http.client.HTTPConnection:
        try:
            if self.plain:
                c = http.client.HTTPConnection(self.address, self.port, timeout=self.timeout)
                c.connect()
                return c
            c = http.client.HTTPSConnection(self.address, self.port, timeout=self.timeout, context=_context())
            c.connect()
        except (OSError, ssl.SSLError) as e:
            raise HostError(f"cannot connect to {host_header(self.address, self.port)}: {_reason(e)}") from e
        der = c.sock.getpeercert(binary_form=True) or b""
        if self.thumbprint and thumbprint_of(der) != self.thumbprint:
            c.close()
            raise HostError(f"the certificate of {self.address} changed (thumbprint {thumbprint_of(der)}); "
                            "accept the new certificate to connect again", "thumbprint")
        return c

    def certificate(self) -> dict:
        """The host's certificate as presented, for the administrator to accept."""
        if self.plain:
            return {"thumbprint": "PLAIN-HTTP-DEV", "subject": "", "issuer": "", "not_before": "", "not_after": "",
                    "san": []}
        saved, self.thumbprint = self.thumbprint, ""
        try:
            c = self._connect()
        finally:
            self.thumbprint = saved
        try:
            der = c.sock.getpeercert(binary_form=True) or b""
        finally:
            c.close()
        return {"thumbprint": thumbprint_of(der), **_cert_details(der)}

    # -- requests ------------------------------------------------------------------------------------
    def request(self, method: str, path: str, body: Any = None, headers: Optional[dict] = None,
                auth: bool = True) -> Tuple[int, Any, dict]:
        h = {"Accept": "application/json", "Host": host_header(self.address, self.port),
             "User-Agent": "LSX-VE-Management-Console"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if auth and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        h.update(headers or {})
        c = self._connect()
        try:
            c.request(method, path, data, h)
            r = c.getresponse()
            raw = r.read(MAX_RESPONSE + 1)
            rh = {k.lower(): v for k, v in r.getheaders()}
            cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
            rh["_cookies"] = cookies
        except (OSError, http.client.HTTPException) as e:
            raise HostError(f"{host_header(self.address, self.port)} did not answer: {_reason(e)}") from e
        finally:
            c.close()
        if len(raw) > MAX_RESPONSE:
            raise HostError("the host's answer is too large", "protocol")
        payload: Any = None
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except ValueError:
                payload = raw.decode("utf-8", "replace")
        if r.status >= 400:
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            msg = err.get("message") or f"HTTP {r.status}"
            kind = "auth" if r.status == 401 else "http"
            raise HostError(msg, kind, r.status, err.get("code", ""))
        return r.status, payload, rh

    # -- streaming (VM migration: a datastore file from one host to another) -------------------------
    def _headers(self) -> dict:
        h = {"Host": host_header(self.address, self.port), "User-Agent": "LSX-VE-Management-Console"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def download(self, path: str):
        """Yields the body of a GET in 1 MiB chunks."""
        c = self._connect()
        try:
            c.request("GET", path, None, {**self._headers(), "Accept": "application/octet-stream"})
            r = c.getresponse()
            if r.status >= 400:
                raw = r.read(65536)
                try:
                    msg = (json.loads(raw.decode()).get("error") or {}).get("message") or f"HTTP {r.status}"
                except (ValueError, AttributeError):
                    msg = f"HTTP {r.status}"
                raise HostError(msg, "auth" if r.status == 401 else "http", r.status)
            while True:
                chunk = r.read(1048576)
                if not chunk:
                    return
                yield chunk
        except (OSError, http.client.HTTPException) as e:
            raise HostError(f"download from {self.address} failed: {_reason(e)}") from e
        finally:
            c.close()

    def upload(self, path: str, size: int, chunks) -> Any:
        """PUT ``size`` bytes from the iterable ``chunks``; the host's JSON answer."""
        c = self._connect()
        try:
            c.putrequest("PUT", path, skip_host=True, skip_accept_encoding=True)
            for k, val in {**self._headers(), "Content-Type": "application/octet-stream", "Content-Length": str(size),
                           "Accept": "application/json"}.items():
                c.putheader(k, val)
            c.endheaders()
            sent = 0
            for chunk in chunks:
                sent += len(chunk)
                if sent > size:
                    raise HostError("the source file is larger than announced", "protocol")
                c.send(chunk)
            if sent != size:
                raise HostError(f"the source sent {sent} of {size} bytes", "protocol")
            r = c.getresponse()
            raw = r.read(MAX_RESPONSE)
        except (OSError, http.client.HTTPException) as e:
            raise HostError(f"upload to {self.address} failed: {_reason(e)}") from e
        finally:
            c.close()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            payload = None
        if r.status >= 400:
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            raise HostError(err.get("message") or f"HTTP {r.status}", "auth" if r.status == 401 else "http", r.status,
                            err.get("code", ""))
        return payload

    def get(self, path: str) -> Any:
        return self.request("GET", path)[1]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.request(method, path, body)[1]

    # -- joining -------------------------------------------------------------------------------------
    def public_info(self) -> dict:
        info = self.request("GET", "/api/v1/public/info", auth=False)[1]
        if not isinstance(info, dict) or info.get("product") != "LSX-VE":
            raise HostError(f"{self.address} is not an LSX-VE host", "protocol")
        return info

    def join(self, username: str, password: str, console_id: str, console_name: str, console_url: str) -> dict:
        """Log in once as the administrator, ask the host for a console token, log out again."""
        scheme = "http" if self.plain else "https"
        origin = {"Origin": f"{scheme}://{host_header(self.address, self.port)}"}
        try:
            _st, sess, rh = self.request("POST", "/api/v1/auth/login", {"username": username, "password": password},
                                         origin, auth=False)
        except HostError as e:
            if e.status in (401, 429):
                raise HostError(f"the host refused the login: {e.message}", "auth", e.status, e.code) from e
            raise
        cookie = next((c.split(";")[0] for c in rh.get("_cookies", []) if c.startswith("lsxve_session=")), "")
        if not cookie or not isinstance(sess, dict):
            raise HostError("the host did not start a session", "protocol")
        user = sess.get("user") or {}
        if "security.manage" not in (user.get("permissions") or []):
            self._logout(cookie, sess.get("csrf", ""), origin)
            raise HostError(f"the account {username} may not manage users on this host: use an administrator "
                            "account", "auth", 403)
        hdr = {**origin, "Cookie": cookie, "X-CSRF-Token": sess.get("csrf", "")}
        try:
            res = self.request("POST", "/api/v1/host/management", {"console_id": console_id, "console_name": console_name,
                                                                   "console_url": console_url}, hdr, auth=False)[1]
        except HostError as e:
            if e.status == 404:
                raise HostError("this LSX-VE release cannot be managed by a console yet: update the host to "
                                "LSX-VE 1.3.0 or later", "protocol", 404) from e
            raise
        finally:
            self._logout(cookie, sess.get("csrf", ""), origin)
        if not isinstance(res, dict) or not res.get("token"):
            raise HostError("the host did not give the console a token", "protocol")
        return res

    def _logout(self, cookie: str, csrf: str, origin: dict) -> None:
        try:
            self.request("POST", "/api/v1/auth/logout", {}, {**origin, "Cookie": cookie, "X-CSRF-Token": csrf},
                         auth=False)
        except HostError:
            pass


def _reason(e: BaseException) -> str:
    if isinstance(e, socket.timeout):
        return "timed out"
    if isinstance(e, ConnectionRefusedError):
        return "connection refused"
    if isinstance(e, socket.gaierror):
        return "unknown host name"
    return str(e) or e.__class__.__name__
