# Architecture

```
 browser ──HTTPS──▶ lsxmc-api (user lsxmc) ──HTTPS, bearer token, pinned thumbprint──▶ lsxve-api on each host
                       │  sqlite /var/lib/lsxmc/lsxmc.db (users, datacenters, hosts, tasks, audit)
                       └─ Unix socket ──▶ lsxmc-agent (root, fixed operations: network, time, SSH, firewall, updates)
```

## Services

| Unit | Role |
|---|---|
| `lsxmc-api` | HTTPS API and web client on :443 (HTTP :80 redirects), runs as `lsxmc` |
| `lsxmc-agent` | root helper with a fixed operation table, reached over a local socket only |
| `lsxmc-dcui` | the text console on tty1 (status, F2 customisation) |
| `lsxmc-init` | boot-time set-up (certificate, admin account, console banner) |

## Joining a host

1. `POST /api/v1/hosts/probe`: the console opens TLS to the host and returns the certificate (SHA-256
   thumbprint, subject, issuer, validity) and `GET /api/v1/public/info` (the product must be LSX-VE).
2. The administrator accepts the thumbprint and gives a host administrator's credentials.
3. Task `inventory.host.add`: login on the host, check `security.manage`, then
   `POST /api/v1/host/management` with the console's id, name and URL. The host creates or resets the
   account `lsxmc` (Administrator role, a random password nobody knows), revokes older console tokens
   and returns a new 256-bit token. The console logs the administrator out and stores the token and
   the thumbprint. The password is not stored.
4. Every later request carries `Authorization: Bearer <token>`; the host keeps only its SHA-256.
   A connection whose certificate does not match the pinned thumbprint is refused before any data is
   sent (status *certificate changed*; Connect shows the new thumbprint to accept).

Removing a host calls `DELETE /api/v1/host/management` (the host revokes the token and disables
`lsxmc`). An administrator can also disconnect the console on the host (Manage > Security & SSH).

## Polling

`inventory_loop` reads every host every `host_poll_seconds` (20 s) in the I/O pool: summary, VMs,
containers, datastores, port groups, alarms, recent tasks, maintenance mode and update state. The
results are kept in memory; the WebSocket sends an `inventory` event when anything changes and the
browser reloads the tree. Status: `connected`, `not_responding` (no answer / timeout), `disconnected`
(by an administrator), `auth_failed` (401: the token was revoked), `thumbprint`.

## Operations on hosts

`/api/v1/hosts/{id}/api/v1/...` forwards one request to the host, but only for an allow-list of
paths and methods (`PASS` in `api/routes_inventory.py`), each mapped to a console permission:
VM detail, power and snapshots; container detail and power; maintenance mode; host power; update
check, install and history; tasks. Anything else is refused with 403 before the host is contacted.

## Updates

The console's own updates work like an LSX-VE host's: `latest.json` on the `releases` branch of
`thangarys123/lsx-ve-management-console`, checked every day at 17:00, downloaded and verified
(SHA-256), installed by the agent with the release's `install-lsxmc.sh`, Rocky Linux packages with
`dnf upgrade <names>`, services restarted, and the appliance restarted only when the administrator
chooses. With the update channel Beta the console also
reads the `beta` branch and takes the newer of the two. The Updates tab of a host drives that host's own update API through the allow-list.
