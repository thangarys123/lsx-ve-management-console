# Security model

| Requirement | Implementation |
|---|---|
| Password hashing | scrypt (N=2^15, r=8, p=1, 16-byte salt), constant-time compare, dummy verification for unknown users. Root password uses SHA-512 crypt. |
| Sessions | 256-bit random token in an `HttpOnly; Secure; SameSite=Strict` cookie. Only the sha256 is stored. Idle timeout 30 min and absolute timeout 12 h (configurable). Sessions are revoked on password change, user disable/delete and logout. |
| RBAC | Permissions: inventory.view/manage, vm.power, vm.snapshot, hosts.maintenance, hosts.update, hosts.power, host.view/config/power (the appliance), security.manage, logs.view. Built-in roles Administrator, Operator and ReadOnly cannot be modified, and custom roles can be added. The last enabled administrator cannot be removed. |
| CSRF | `X-CSRF-Token` header bound to the session on every state-changing request, plus an `Origin` check (also on WebSockets). |
| XSS | React escaping. Strict CSP: `default-src 'self'`, no inline script, `frame-ancestors 'none'`. `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, HSTS. |
| Input validation | Every field is validated server-side by type, range and regex (names, host names, IPs, ports, thumbprints). Violations return 422 with the field name. |
| No command execution | No endpoint runs a user-supplied command. `proc.run` executes only allow-listed absolute paths with argv lists (no shell), a fixed environment and timeouts. |
| Least privilege | The API runs as `lsxmc` with `CAP_NET_BIND_SERVICE` only and a systemd sandbox. Root actions go through `lsxmc-agent`, which has a fixed operation table, peer-credential checks and a protected firewall rule for the management service. |
| Web root access | The web UI exposes no shell and no root terminal. Setting the root password is a dedicated validated operation (`security.manage`). |
| Hosts | The console joins a host once with an administrator's credentials, which are never stored. The host issues a 256-bit token for the account `lsxmc` and keeps only its SHA-256; the console stores the token and the host certificate's SHA-256 thumbprint, accepted by the administrator, and refuses any connection whose certificate does not match it. Removing the host revokes the token on the host. |
| Pass-through | Operations on hosts go through an allow-list of paths and methods, each mapped to a console permission (`PASS` in `api/routes_inventory.py`). Everything else is refused with 403 before the host is contacted; there is no generic proxy to a host. |
| Third-party packages | EPEL 9 and Rocky Extras are used at build time with a package **allowlist** (`build/packages.json`, `"only"`): only `htop`, `nload` (EPEL) and `epel-release` (Extras) can come from them, so they can never replace a Rocky package. |
| TLS | TLS 1.2+ only. The self-signed certificate (RSA-3072, SAN = hostname + IPs) is generated on first boot. You can import your own certificate and key (validated as a matching pair, hot-reloaded). HTTP on :80 only redirects. |
| Brute force | Login limited to 20 attempts per 5 min per IP. Accounts lock for 5 min after 5 failures. API rate limit 1200 requests per minute per IP. |
| Audit | Every mutating request records user, IP, action, target and result in the `audit` table (Monitor → Audit log). Agent operations are journaled. |
| Cockpit / Webmin | Excluded at install (`-cockpit*`). `install-lsxmc.sh` disables the cockpit socket and removes the service from firewalld. |
