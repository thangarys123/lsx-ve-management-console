// SPDX-License-Identifier: GPL-2.0-only
// Administration of the console appliance: alarms, syslog / SNMP, power policy, lockdown mode,
// account lockout and support bundles (vCenter Server appliance management equivalents).
import { ReactNode, useEffect, useState } from "react";
import { api, enc } from "../api";
import { Icon } from "../icons";
import { useLive, useLiveEvent } from "../live";
import { useSession } from "../session";
import { Btn, Confirm, DataTable, ErrorBox, Field, Loading, Panel, useAction, useAsync } from "../ui";
import { ago, bytes, ts } from "../util";

/* ------------------------------------------------------------------ shared live state */
export interface Alarm {
  id: string; definition: string; name: string; object: string; severity: "critical" | "warning" | "info";
  message: string; target: string; since: number; acknowledged: boolean; acknowledged_by?: string;
}

/** Active alarms of the console, kept current from the WebSocket. */
export function useHostState() {
  const { can } = useSession();
  const [alarms, setAlarms] = useState<Alarm[]>([]);
  const load = () => {
    if (!can("host.view")) return;
    api.get("/api/v1/alarms").then((r) => setAlarms(r?.alarms ?? [])).catch(() => {});
  };
  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps
  useLiveEvent((type, data) => {
    if (type === "alarm") setAlarms(data?.alarms ?? []);
  }, []);
  const { connected } = useLive();
  useEffect(() => { if (connected) load(); }, [connected]); // eslint-disable-line react-hooks/exhaustive-deps
  return { alarms };
}

const SEV_CLASS: Record<string, string> = { critical: "error", warning: "warning", info: "ok" };

export function AlarmBadge({ alarms, onClick }: { alarms: Alarm[]; onClick: () => void }) {
  const open = alarms.filter((a) => !a.acknowledged && a.severity !== "info");
  const crit = open.filter((a) => a.severity === "critical").length;
  if (!open.length) return null;
  return (
    <button className="host-chip" onClick={onClick} title="Triggered alarms" style={{ cursor: "pointer" }}>
      <Icon name="warn" size={14} style={{ color: crit ? "var(--err)" : "var(--warn)" }} />
      {crit > 0 && <span className="badge red">{crit}<span className="tb-word"> critical</span></span>}
      {open.length - crit > 0 && <span className="badge amber">{open.length - crit}<span className="tb-word"> warning</span></span>}
    </button>
  );
}

/* ------------------------------------------------------------------ Monitor > Alarms */
export function AlarmsTab() {
  const { can } = useSession();
  const { data, error, reload, setData } = useAsync(() => api.get("/api/v1/alarms"));
  const { run, busy } = useAction();
  const [sel, setSel] = useState<string[]>([]);
  const [st, setSt] = useState<any>(null);
  useEffect(() => { if (data && !st) setSt(data.settings); }, [data]); // eslint-disable-line react-hooks/exhaustive-deps
  useLiveEvent((type, d) => { if (type === "alarm") setData((x: any) => ({ ...(x ?? {}), alarms: d.alarms })); }, []);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data || !st) return <Loading />;
  const cur = data.alarms.find((a: Alarm) => a.id === sel[0]);
  const ro = !can("host.config");
  const num = (k: string, f: string, label: string, unit = "%", max = 100) => (
    <Field label={label}>
      <span className="unit-input"><input type="number" min={1} max={max} value={st[k][f]} disabled={ro || !st[k].enabled}
        onChange={(e) => setSt({ ...st, [k]: { ...st[k], [f]: Number(e.target.value) } })} /><span>{unit}</span></span>
    </Field>
  );
  const def = (k: string, title: string, fields: ReactNode) => (
    <Panel title={<label className="check" style={{ margin: 0 }}><input type="checkbox" checked={st[k].enabled} disabled={ro}
      onChange={(e) => setSt({ ...st, [k]: { ...st[k], enabled: e.target.checked } })} /> {title}</label>}>
      <div className="grid c3">{fields}</div>
    </Panel>
  );
  return (
    <>
      <div className="toolbar">
        <Btn icon="check" disabled={ro || !cur || cur.acknowledged || busy} onClick={() => run(() => api.post(`/api/v1/alarms/${enc(cur.id)}/ack`), "Alarm acknowledged").then(reload)}>Acknowledge</Btn>
        <div className="grow" />
        <Btn icon="refresh" onClick={reload}>Refresh</Btn>
      </div>
      <Panel flush title="Triggered alarms" icon="warn">
        <DataTable rowKey={(r: Alarm) => r.id} rows={data.alarms} selected={sel} onSelect={setSel} empty="No alarms are triggered"
          cols={[
            { key: "severity", label: "Status", render: (r: Alarm) => <span className={`status ${SEV_CLASS[r.severity]}`}>{r.severity === "info" ? "Info" : r.severity === "critical" ? "Critical" : "Warning"}</span> },
            { key: "name", label: "Alarm" },
            { key: "message", label: "Description" },
            { key: "since", label: "Triggered", sort: (r: Alarm) => r.since, render: (r: Alarm) => <span className="nowrap" title={ts(r.since)}>{ago(r.since)}</span> },
            { key: "acknowledged", label: "Acknowledged", render: (r: Alarm) => r.acknowledged ? `Yes (${r.acknowledged_by})` : "No" },
          ]} />
      </Panel>
      <div className="page-head" style={{ marginTop: 14 }}><h2 style={{ fontSize: 15 }}>Alarm definitions</h2>
        <div className="grow" />
        {!ro && <Btn kind="primary" disabled={busy} onClick={() => run(() => api.put("/api/v1/alarms/settings", st), "Alarm definitions saved").then((r: any) => r && (setSt(r.settings), reload()))}>Save definitions</Btn>}
      </div>
      <div className="small muted" style={{ marginBottom: 8 }}>Alarms are evaluated every 30 seconds. A triggered or cleared alarm is written to the event log and to the system log (forwarded by remote syslog). Always-on alarms: datastore inaccessible, VM crashed, hypervisor unavailable, maintenance mode.</div>
      <div className="grid c2">
        {def("host_cpu", "Host CPU usage", <>{num("host_cpu", "warning", "Warning above")}{num("host_cpu", "critical", "Critical above")}{num("host_cpu", "minutes", "Sustained for", "min", 60)}</>)}
        {def("host_memory", "Host memory usage", <>{num("host_memory", "warning", "Warning above")}{num("host_memory", "critical", "Critical above")}</>)}
        {def("datastore_usage", "Datastore usage on disk", <>{num("datastore_usage", "warning", "Warning above")}{num("datastore_usage", "critical", "Critical above")}</>)}
        {def("vm_cpu", "Virtual machine CPU usage", <>{num("vm_cpu", "warning", "Warning above")}{num("vm_cpu", "critical", "Critical above")}{num("vm_cpu", "minutes", "Sustained for", "min", 60)}</>)}
        {def("uplink", "Network uplink connectivity", <div className="small muted">Critical when all uplinks of a virtual switch are down, warning when redundancy is lost.</div>)}
        {def("certificate", "Host certificate expiration", <>{num("certificate", "warning_days", "Warn days before expiry", "days", 365)}</>)}
      </div>
      {!ro && <AlarmEmailPanel />}
    </>
  );
}

/** Alarm action "send a notification e-mail" (SMTP). */
function AlarmEmailPanel() {
  const { data, error, reload } = useAsync(() => api.get("/api/v1/alarms/email"));
  const { run, busy } = useAction();
  const [f, setF] = useState<any>(null);
  useEffect(() => { if (data) setF({ ...data, recipients: (data.recipients ?? []).join(", "), password: "" }); }, [data]);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!f) return null;
  const set = (k: string, val: any) => setF({ ...f, [k]: val });
  const body = () => ({ ...f, recipients: f.recipients.split(/[\s,;]+/).filter(Boolean), password: f.password || undefined });
  return (
    <Panel title={<label className="check" style={{ margin: 0 }}><input type="checkbox" checked={f.enabled} onChange={(e) => set("enabled", e.target.checked)} /> Send alarm e-mails</label>} icon="mail">
      <div className="form">
        <div className="small muted">A triggered alarm (and optionally its clearing) is sent to these addresses, like the ESXi alarm action "Send a notification e-mail".</div>
        <div className="grid c3">
          <Field label="SMTP server"><input type="text" value={f.server} placeholder="smtp.example.com" onChange={(e) => set("server", e.target.value)} /></Field>
          <Field label="Port"><input type="number" min={1} max={65535} value={f.port} onChange={(e) => set("port", Number(e.target.value))} /></Field>
          <Field label="Security">
            <select value={f.security} onChange={(e) => { const s = e.target.value; setF({ ...f, security: s, port: s === "tls" ? 465 : s === "starttls" ? 587 : 25 }); }}>
              <option value="starttls">STARTTLS</option><option value="tls">TLS (SMTPS)</option><option value="none">None</option>
            </select>
          </Field>
          <Field label="User name" help="Empty: no SMTP authentication."><input type="text" autoComplete="off" value={f.username} onChange={(e) => set("username", e.target.value)} /></Field>
          <Field label="Password" help={f.password_set ? "A password is stored. Leave empty to keep it." : undefined}><input type="password" autoComplete="new-password" value={f.password} disabled={!f.username} onChange={(e) => set("password", e.target.value)} /></Field>
          <Field label="Sender address"><input type="text" value={f.sender} placeholder="lsxmc@example.com" onChange={(e) => set("sender", e.target.value)} /></Field>
        </div>
        <Field label="Recipients" help="Comma separated, up to 10."><input type="text" value={f.recipients} placeholder="admin@example.com" onChange={(e) => set("recipients", e.target.value)} /></Field>
        <div className="row" style={{ gap: 16 }}>
          <Field label="Send for">
            <select value={f.min_severity} onChange={(e) => set("min_severity", e.target.value)}>
              <option value="warning">Warning and critical alarms</option><option value="critical">Critical alarms only</option>
            </select>
          </Field>
          <label className="check"><input type="checkbox" checked={f.on_clear} onChange={(e) => set("on_clear", e.target.checked)} /> Also when an alarm is cleared</label>
        </div>
        <div className="btn-group">
          <Btn kind="primary" disabled={busy} onClick={() => run(() => api.put("/api/v1/alarms/email", body()), "Alarm e-mail settings saved").then((r: any) => r && reload())}>Save</Btn>
          <Btn icon="mail" disabled={busy || !data?.server} onClick={() => run(() => api.post("/api/v1/alarms/email/test"), "Test message sent")}>Send test message</Btn>
        </div>
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ Manage > Logging & monitoring */
export function LoggingTab() {
  return <div className="grid c2"><SyslogPanel /><SnmpPanel /><PowerPanel /></div>;
}

function SyslogPanel() {
  const { can } = useSession();
  const { data, error, reload } = useAsync(() => api.get("/api/v1/host/syslog"));
  const { run, busy } = useAction();
  const [t, setT] = useState<any[]>([]);
  const [sev, setSev] = useState("debug");
  const [ca, setCa] = useState("");
  useEffect(() => { if (data) { setT(data.targets); setSev(data.severity ?? "debug"); setCa(""); } }, [data]);
  const ro = !can("host.config") || !data?.available;
  return (
    <Panel title="Remote syslog" icon="log">
      <ErrorBox error={error} onRetry={reload} />
      {data && <div className="form">
        {!data.available && <div className="alert warn"><Icon name="warn" /><div>rsyslog is not installed on this host.</div></div>}
        <div className="small muted">Host log messages (LSX-MC, hypervisor, kernel, alarms) are forwarded to these servers (ESXi Syslog.global.logHost: udp://, tcp://, ssl://). Up to 4 servers.</div>
        <Field label="Forward messages">
          <select value={sev} disabled={ro} onChange={(e) => setSev(e.target.value)}>
            <option value="debug">All messages</option><option value="info">Info and above</option><option value="notice">Notice and above</option>
            <option value="warning">Warning and above</option><option value="err">Errors and above</option><option value="crit">Critical only</option>
          </select>
        </Field>
        {t.map((x, i) => (
          <div key={i} className="row" style={{ gap: 6 }}>
            <input type="text" placeholder="syslog.example.com" value={x.host} disabled={ro} onChange={(e) => setT(t.map((y, j) => j === i ? { ...y, host: e.target.value } : y))} style={{ flex: 1 }} />
            <select value={x.protocol} disabled={ro} style={{ width: 80 }} onChange={(e) => { const pr = e.target.value; setT(t.map((y, j) => j === i ? { ...y, protocol: pr, port: pr === "tls" ? 6514 : (y.port === 6514 ? 514 : y.port) } : y)); }}><option value="udp">UDP</option><option value="tcp">TCP</option><option value="tls" disabled={!data.tls_available}>TLS</option></select>
            {x.protocol === "tls" && <label className="check nowrap" title="Check the server certificate (CA and server name)"><input type="checkbox" checked={x.verify !== false} disabled={ro} onChange={(e) => setT(t.map((y, j) => j === i ? { ...y, verify: e.target.checked } : y))} /> Verify</label>}
            <input type="number" value={x.port} min={1} max={65535} disabled={ro} style={{ width: 90 }} onChange={(e) => setT(t.map((y, j) => j === i ? { ...y, port: Number(e.target.value) } : y))} />
            <Btn icon="trash" disabled={ro} title="Remove" onClick={() => setT(t.filter((_, j) => j !== i))} />
          </div>
        ))}
        {t.some((x) => x.protocol === "tls") && <Field label="CA certificate for TLS (PEM)" help={data.ca_set ? "A custom CA is stored. Paste a new one to replace it; leave empty to keep it." : "Empty: the system CA store (public CAs). Paste your CA for a private syslog server."}>
          <textarea className="mono small" rows={4} value={ca} disabled={ro} placeholder="-----BEGIN CERTIFICATE-----" onChange={(e) => setCa(e.target.value)} />
        </Field>}
        {!data.tls_available && <div className="small muted">TLS needs the rsyslog-gnutls package (installed with the LSX-MC update).</div>}
        <div className="btn-group">
          <Btn icon="plus" disabled={ro || t.length >= 4} onClick={() => setT([...t, { host: "", port: 514, protocol: "udp", verify: true }])}>Add server</Btn>
          <Btn kind="primary" disabled={ro || busy} onClick={() => run(() => api.put("/api/v1/host/syslog", { targets: t, severity: sev, ca_pem: ca || undefined }), "Remote syslog saved").then(reload)}>Save</Btn>
          {data.ca_set && <Btn disabled={ro || busy} onClick={() => run(() => api.put("/api/v1/host/syslog", { targets: t, severity: sev, ca_pem: "" }), "Custom CA removed").then(reload)}>Use system CAs</Btn>}
        </div>
      </div>}
    </Panel>
  );
}

function SnmpPanel() {
  const { can } = useSession();
  const { data, error, reload } = useAsync(() => api.get("/api/v1/host/snmp"));
  const { run, busy } = useAction();
  const [f, setF] = useState<any>({ enabled: false, community: "", sources: "", location: "", contact: "" });
  const [users, setUsers] = useState<any[]>([]);
  const [traps, setTraps] = useState<any[]>([]);
  const [dropCommunity, setDropCommunity] = useState(false);
  useEffect(() => {
    if (!data) return;
    setF({ enabled: data.enabled, community: "", sources: (data.sources ?? []).join(", "), location: data.location ?? "", contact: data.contact ?? "" });
    setUsers((data.users ?? []).map((u: any) => ({ ...u, auth_password: "", priv_password: "", stored: true })));
    setTraps(data.traps ?? []); setDropCommunity(false);
  }, [data]);
  const ro = !can("host.config") || !data?.available;
  return (
    <Panel title="SNMP agent" icon="monitor">
      <ErrorBox error={error} onRetry={reload} />
      {data && <div className="form">
        {!data.available && <div className="alert warn"><Icon name="warn" /><div>net-snmp is not installed on this host.</div></div>}
        <div className="kv"><div>Agent</div><div><span className={`status ${data.running ? "running" : "shutoff"}`}>{data.running ? "Running" : "Stopped"}</span> <span className="small muted">SNMP v2c / v3, read-only, UDP 161</span></div></div>
        <label className="check"><input type="checkbox" checked={f.enabled} disabled={ro} onChange={(e) => setF({ ...f, enabled: e.target.checked })} /> Enable SNMP agent</label>
        <Field label="Read-only community (v2c)" help={data.community_set ? "A community is set. Leave empty to keep it." : "6–32 characters: letters, digits, . _ ~ -. Empty: no v2c access (SNMPv3 users only)."}>
          <input type="password" autoComplete="off" value={f.community} disabled={ro || dropCommunity} onChange={(e) => setF({ ...f, community: e.target.value })} />
        </Field>
        {data.community_set && <label className="check"><input type="checkbox" checked={dropCommunity} disabled={ro} onChange={(e) => setDropCommunity(e.target.checked)} /> Remove the community (no SNMP v2c queries)</label>}
        <Field label="Allowed source networks" help="Comma separated, e.g. 10.0.0.0/8, 192.168.1.10/32. The firewall opens UDP 161 only while the agent is enabled.">
          <input type="text" value={f.sources} disabled={ro} onChange={(e) => setF({ ...f, sources: e.target.value })} />
        </Field>
        <div className="grid c2">
          <Field label="Location"><input type="text" value={f.location} disabled={ro} onChange={(e) => setF({ ...f, location: e.target.value })} /></Field>
          <Field label="Contact"><input type="text" value={f.contact} disabled={ro} onChange={(e) => setF({ ...f, contact: e.target.value })} /></Field>
        </div>
        <Field label="SNMPv3 users (read-only, authentication + encryption)" help="Passwords: 8-64 characters without spaces or quotes. Leave them empty to keep the stored ones.">
          <div className="form" style={{ gap: 6 }}>
            {users.map((u, i) => (
              <div key={i} className="row" style={{ gap: 6 }}>
                <input type="text" placeholder="user" value={u.name} disabled={ro || u.stored} style={{ width: 110 }} onChange={(e) => setUsers(users.map((x, j) => j === i ? { ...x, name: e.target.value } : x))} />
                <select value={u.auth} disabled={ro} style={{ width: 100 }} onChange={(e) => setUsers(users.map((x, j) => j === i ? { ...x, auth: e.target.value } : x))}><option>SHA-256</option><option>SHA-512</option><option>SHA</option></select>
                <input type="password" autoComplete="new-password" placeholder={u.stored ? "auth (kept)" : "auth password"} value={u.auth_password} disabled={ro} style={{ flex: 1 }} onChange={(e) => setUsers(users.map((x, j) => j === i ? { ...x, auth_password: e.target.value } : x))} />
                <span className="small muted">AES</span>
                <input type="password" autoComplete="new-password" placeholder={u.stored ? "privacy (kept)" : "privacy password"} value={u.priv_password} disabled={ro} style={{ flex: 1 }} onChange={(e) => setUsers(users.map((x, j) => j === i ? { ...x, priv_password: e.target.value } : x))} />
                <Btn icon="trash" disabled={ro} title="Remove" onClick={() => setUsers(users.filter((_, j) => j !== i))} />
              </div>
            ))}
            <div><Btn icon="plus" size="sm" kind="outline" disabled={ro || users.length >= 8} onClick={() => setUsers([...users, { name: "", auth: "SHA-256", priv: "AES", auth_password: "", priv_password: "" }])}>Add user</Btn></div>
          </div>
        </Field>
        <Field label="Trap targets (SNMP v2c)" help="The agent sends coldStart, authentication failure and link up / down traps to these receivers.">
          <div className="form" style={{ gap: 6 }}>
            {traps.map((t, i) => (
              <div key={i} className="row" style={{ gap: 6 }}>
                <input type="text" placeholder="nms.example.com" value={t.host} disabled={ro} style={{ flex: 1 }} onChange={(e) => setTraps(traps.map((x, j) => j === i ? { ...x, host: e.target.value } : x))} />
                <input type="number" min={1} max={65535} value={t.port} disabled={ro} style={{ width: 80 }} onChange={(e) => setTraps(traps.map((x, j) => j === i ? { ...x, port: Number(e.target.value) } : x))} />
                <input type="password" autoComplete="off" placeholder="community" value={t.community} disabled={ro} style={{ width: 130 }} onChange={(e) => setTraps(traps.map((x, j) => j === i ? { ...x, community: e.target.value } : x))} />
                <Btn icon="trash" disabled={ro} title="Remove" onClick={() => setTraps(traps.filter((_, j) => j !== i))} />
              </div>
            ))}
            <div><Btn icon="plus" size="sm" kind="outline" disabled={ro || traps.length >= 4} onClick={() => setTraps([...traps, { host: "", port: 162, community: "" }])}>Add trap target</Btn></div>
          </div>
        </Field>
        <div><Btn kind="primary" disabled={ro || busy} onClick={() => run(() => api.put("/api/v1/host/snmp", {
          ...f, sources: f.sources.split(/[\s,]+/).filter(Boolean), community: dropCommunity ? "" : (f.community || null),
          users: users.map(({ stored, ...u }) => u), traps,
        }), "SNMP configuration saved").then(reload)}>Save</Btn></div>
      </div>}
    </Panel>
  );
}

function PowerPanel() {
  const { can } = useSession();
  const { data, error, reload } = useAsync(() => api.get("/api/v1/host/power-policy"));
  const { run, busy } = useAction();
  const ro = !can("host.config") || !data?.available;
  return (
    <Panel title="Power management" icon="power">
      <ErrorBox error={error} onRetry={reload} />
      {data && <div className="form">
        {!data.available && <div className="alert warn"><Icon name="warn" /><div>tuned is not installed on this host.</div></div>}
        <div className="small muted">Power policy of the host CPUs (tuned profile). Active profile: <span className="mono">{data.active || "none"}</span></div>
        {data.policies.map((p: any) => (
          <label key={p.id} className="check" style={{ alignItems: "flex-start" }}>
            <input type="radio" name="pp" checked={data.active === p.id} disabled={ro || busy}
              onChange={() => run(() => api.put("/api/v1/host/power-policy", { policy: p.id }), `Power policy: ${p.label}`).then(reload)} />
            <span><b>{p.label}</b><br /><span className="small muted">{p.description}</span></span>
          </label>
        ))}
      </div>}
    </Panel>
  );
}

/* ------------------------------------------------------------------ Manage > Security additions */
export function LockdownPanels() {
  const { can } = useSession();
  const lk = useAsync(() => api.get("/api/v1/host/lockdown"));
  const pol = useAsync(() => api.get("/api/v1/host/security-policy"));
  const { run, busy } = useAction();
  const [mode, setMode] = useState<string | null>(null);
  const [p, setP] = useState<any>(null);
  useEffect(() => { if (pol.data) setP(pol.data); }, [pol.data]);
  const ro = !can("security.manage");
  const cur = lk.data?.mode ?? "disabled";
  const LBL: Record<string, string> = { disabled: "Disabled", normal: "Normal", strict: "Strict" };
  return (
    <div className="grid c2" style={{ marginTop: 10 }}>
      <Panel title="Lockdown mode" icon="shield">
        <ErrorBox error={lk.error} onRetry={lk.reload} />
        <div className="form">
          <div className="kv"><div>Current mode</div><div><span className={`status ${cur === "disabled" ? "shutoff" : "warning"}`}>{LBL[cur]}</span></div></div>
          <div className="small muted">
            <b>Normal</b>: SSH is stopped and cannot be enabled; the local console (DCUI) still works with the root password.<br />
            <b>Strict</b>: additionally the console customization menu, Shut Down/Restart and all local login terminals are disabled –
            the host can only be managed from this web interface. Keep at least one working web administrator.
          </div>
          <div className="btn-group">
            {["disabled", "normal", "strict"].map((m) => <Btn key={m} kind={m === cur ? "primary" : "outline"} disabled={ro || busy || m === cur} onClick={() => setMode(m)}>{LBL[m]}</Btn>)}
          </div>
        </div>
      </Panel>
      <Panel title="Account lockout" icon="key">
        <ErrorBox error={pol.error} onRetry={pol.reload} />
        {p && <div className="form">
          <div className="small muted">Applies to LSX-MC web users. A locked account unlocks automatically after the lockout time, or with <span className="mono">lsxmc-admin unlock</span> on the console.</div>
          <div className="grid c2">
            <Field label="Failed attempts before lockout" help="0 = never lock"><input type="number" min={0} max={100} value={p.login_max_failures} disabled={ro} onChange={(e) => setP({ ...p, login_max_failures: Number(e.target.value) })} /></Field>
            <Field label="Lockout time"><span className="unit-input"><input type="number" min={0} max={86400} value={p.login_lockout_seconds} disabled={ro} onChange={(e) => setP({ ...p, login_lockout_seconds: Number(e.target.value) })} /><span>s</span></span></Field>
          </div>
          <div><Btn kind="primary" disabled={ro || busy} onClick={() => run(() => api.put("/api/v1/host/security-policy", { login_max_failures: p.login_max_failures, login_lockout_seconds: p.login_lockout_seconds }), "Account lockout policy saved").then(pol.reload)}>Save</Btn></div>
        </div>}
      </Panel>
      <Panel title="Directory services" icon="users">
        <div className="small muted">Users of Active Directory or another LDAP directory can log in with their directory account when
          directory logins are set up (Administration &gt; Directory). Local accounts (Administration &gt; Users) always keep working.</div>
      </Panel>
      {mode && <Confirm title={`Lockdown mode: ${LBL[mode]}`} danger={mode === "strict"} confirmLabel={`Set ${LBL[mode]}`}
        typed={mode === "strict" ? "strict" : undefined}
        message={mode === "disabled" ? "SSH can be enabled again and the local console is fully available." :
          mode === "normal" ? "SSH will be stopped and cannot be enabled while lockdown mode is on." :
          "SSH, local login terminals and the console customization menu will be disabled. Recovery is only possible from this web interface."}
        onConfirm={() => run(() => api.put("/api/v1/host/lockdown", { mode }), `Lockdown mode set to ${LBL[mode]}`).then(lk.reload)}
        onClose={() => setMode(null)} />}
    </div>
  );
}

/* ------------------------------------------------------------------ Administration > Directory (vCenter: identity sources) */
interface Dir {
  enabled: boolean; type: "ad" | "openldap" | "custom"; servers: string[]; starttls: boolean; verify_certificate: boolean; ca_certificate: string;
  bind_dn: string; bind_password_set: boolean; user_base_dn: string; group_base_dn: string; user_filter: string; group_mode: "search" | "member_of";
  group_filter: string; attr_full_name: string; role_mappings: { group: string; role: string }[]; timeout: number;
  presets: Record<string, { user_filter: string; group_mode: string; group_filter: string; attr_full_name: string }>;
}

export function DirectoryTab() {
  const { data, error, reload } = useAsync<Dir>(() => api.get("/api/v1/security/directory"));
  const roles = useAsync<any>(() => api.get("/api/v1/roles"));
  const { run, busy } = useAction();
  const [d, setD] = useState<Dir | null>(null);
  const [servers, setServers] = useState("");
  const [pw, setPw] = useState("");
  const [tUser, setTUser] = useState("");
  const [tPw, setTPw] = useState("");
  const [test, setTest] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  useEffect(() => { if (data) { setD(data); setServers(data.servers.join("\n")); } }, [data]);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!d) return <Loading />;
  const set = (p: Partial<Dir>) => setD({ ...d, ...p });
  const preset = (t: Dir["type"]) => set(t === "custom" ? { type: t } : { type: t, ...(d.presets[t] as any) });
  const body = () => {
    const { presets, bind_password_set, ...rest } = d;
    return { ...rest, servers: servers.split(/[\s,]+/).filter(Boolean), ...(pw ? { bind_password: pw } : {}) };
  };
  const save = () => run(() => api.put<Dir>("/api/v1/security/directory", body()), d.enabled ? "Directory logins saved and enabled" : "Directory settings saved")
    .then((r) => { if (r) { setD(r); setPw(""); } });
  const runTest = async () => {
    setTesting(true); setTest(null);
    try { setTest(await api.post("/api/v1/security/directory/test", { settings: body(), username: tUser, password: tPw })); }
    catch (e: any) { setTest({ ok: false, steps: [{ step: "Settings", ok: false, detail: e.message }] }); }
    finally { setTesting(false); }
  };
  const roleNames: string[] = (roles.data?.roles ?? []).map((r: any) => r.name);
  const ad = d.type === "ad";
  return (
    <div className="grid c2" style={{ marginTop: 10, alignItems: "start" }}>
      <Panel title="Identity source" icon="users">
        <div className="form">
          <label className="check"><input type="checkbox" checked={d.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> <b>Allow directory users to log in</b></label>
          <div className="small muted">A user without a local account logs in with the directory. The role comes from the user's groups (role mappings below) at every login.
            Local accounts always log in locally, also when the directory cannot be reached.</div>
          <Field label="Directory type">
            <select value={d.type} onChange={(e) => preset(e.target.value as Dir["type"])}>
              <option value="ad">Active Directory (LDAP)</option><option value="openldap">OpenLDAP / 389 Directory Server / FreeIPA</option><option value="custom">Other LDAP directory</option>
            </select>
          </Field>
          <Field label="Servers" help="One URL per line, tried in order: ldaps://dc1.example.com or ldap://dc1.example.com:389">
            <textarea rows={2} value={servers} spellCheck={false} onChange={(e) => setServers(e.target.value)} placeholder={ad ? "ldaps://dc1.example.com\nldaps://dc2.example.com" : "ldaps://ldap.example.com"} />
          </Field>
          <label className="check"><input type="checkbox" checked={d.starttls} onChange={(e) => set({ starttls: e.target.checked })} /> Use StartTLS on ldap:// servers</label>
          <label className="check"><input type="checkbox" checked={d.verify_certificate} onChange={(e) => set({ verify_certificate: e.target.checked })} /> Verify the server certificate</label>
          {!d.verify_certificate && <div className="alert warn"><Icon name="warn" /><div className="grow">Without verification the console cannot tell the directory from an impostor that collects passwords. Use it for a test only.</div></div>}
          <Field label="CA certificate (optional)" help="PEM of the CA that issued the directory's certificate, if the system CAs do not cover it.">
            <textarea rows={3} className="mono" spellCheck={false} value={d.ca_certificate} onChange={(e) => set({ ca_certificate: e.target.value })} placeholder="-----BEGIN CERTIFICATE-----" />
          </Field>
          <Field label="Service account (bind DN)" help="Reads users and groups. Leave empty for an anonymous bind.">
            <input value={d.bind_dn} spellCheck={false} onChange={(e) => set({ bind_dn: e.target.value })} placeholder={ad ? "CN=svc-lsxmc,OU=Service Accounts,DC=example,DC=com" : "uid=lsxmc,ou=services,dc=example,dc=com"} />
          </Field>
          <Field label="Service account password" help={d.bind_password_set ? "A password is stored. Leave empty to keep it." : undefined}>
            <input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} />
          </Field>
          <Field label="Base DN for users"><input value={d.user_base_dn} spellCheck={false} onChange={(e) => set({ user_base_dn: e.target.value })} placeholder="DC=example,DC=com" /></Field>
          <Field label="User filter" help="{username} is the name typed at login.">
            <input className="mono" value={d.user_filter} spellCheck={false} onChange={(e) => set({ user_filter: e.target.value, type: "custom" })} />
          </Field>
          <Field label="Groups">
            <select value={d.group_mode} onChange={(e) => set({ group_mode: e.target.value as Dir["group_mode"], type: "custom" })}>
              <option value="search">Search the groups that contain the user{ad ? " (nested groups too)" : ""}</option>
              <option value="member_of">Read the user's memberOf attribute (direct groups only)</option>
            </select>
          </Field>
          {d.group_mode === "search" && <>
            <Field label="Base DN for groups" help="Empty: the base DN for users."><input value={d.group_base_dn} spellCheck={false} onChange={(e) => set({ group_base_dn: e.target.value })} /></Field>
            <Field label="Group filter" help="{dn} is the user's DN, {username} the login name.">
              <input className="mono" value={d.group_filter} spellCheck={false} onChange={(e) => set({ group_filter: e.target.value, type: "custom" })} />
            </Field>
          </>}
          <Field label="Full name attribute"><input value={d.attr_full_name} style={{ width: 200 }} onChange={(e) => set({ attr_full_name: e.target.value })} /></Field>
        </div>
      </Panel>
      <div className="stack">
        <Panel title="Role mappings" icon="key">
          <div className="form">
            <div className="small muted">The first group the user belongs to gives the role. A user in none of these groups cannot log in.</div>
            {d.role_mappings.map((m, i) => (
              <div key={i} className="btn-group" style={{ alignItems: "center" }}>
                <input style={{ flex: 1, minWidth: 0 }} spellCheck={false} value={m.group} placeholder="CN=LSX Admins,OU=Groups,DC=example,DC=com"
                  onChange={(e) => set({ role_mappings: d.role_mappings.map((x, j) => j === i ? { ...x, group: e.target.value } : x) })} />
                <select value={m.role} style={{ width: 150 }} onChange={(e) => set({ role_mappings: d.role_mappings.map((x, j) => j === i ? { ...x, role: e.target.value } : x) })}>
                  {roleNames.map((r) => <option key={r} value={r}>{r}</option>)}
                </select>
                <Btn size="sm" title="Higher priority" disabled={i === 0} onClick={() => { const a = [...d.role_mappings]; [a[i - 1], a[i]] = [a[i], a[i - 1]]; set({ role_mappings: a }); }}>Up</Btn>
                <Btn icon="trash" title="Remove" onClick={() => set({ role_mappings: d.role_mappings.filter((_, j) => j !== i) })} />
              </div>
            ))}
            <div><Btn icon="plus" size="sm" kind="outline" disabled={d.role_mappings.length >= 32} onClick={() => set({ role_mappings: [...d.role_mappings, { group: "", role: "ReadOnly" }] })}>Add mapping</Btn></div>
          </div>
        </Panel>
        <Panel title="Test" icon="check">
          <div className="form">
            <div className="small muted">Tests the settings above (also before they are saved). With a user name it finds the user and shows the groups and the role; with a password it checks the password too.</div>
            <div className="grid c2">
              <Field label="User name"><input value={tUser} autoComplete="off" onChange={(e) => setTUser(e.target.value)} placeholder="jdoe" /></Field>
              <Field label="Password (optional)"><input type="password" autoComplete="new-password" value={tPw} onChange={(e) => setTPw(e.target.value)} /></Field>
            </div>
            <div><Btn disabled={testing} onClick={runTest}>{testing ? "Testing..." : "Test"}</Btn></div>
            {test && <div className="dir-test">
              {test.steps.map((s: any, i: number) => <div key={i} className="dir-step"><Icon name={s.ok ? "check" : "error"} size={14} style={{ color: s.ok ? "var(--ok)" : "var(--err)" }} />
                <b>{s.step}</b><span className="small">{s.detail}</span></div>)}
              {test.user?.groups?.length > 0 && <details><summary className="small">{test.user.groups.length} group(s)</summary>
                <ul className="small mono">{test.user.groups.map((g: string) => <li key={g}>{g}</li>)}</ul></details>}
            </div>}
          </div>
        </Panel>
        <div className="btn-group"><Btn kind="primary" disabled={busy} onClick={save}>Save</Btn><Btn onClick={() => { reload(); setPw(""); setTest(null); }}>Discard changes</Btn></div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Manage > Support */
export function SupportTab() {
  const { can } = useSession();
  const info = useAsync(() => api.get("/api/v1/host/support-info"));
  const list = useAsync(() => can("host.config") ? api.get<any[]>("/api/v1/host/support-bundles") : Promise.resolve([]));
  const { run, busy } = useAction();
  const { tasks } = useLive();
  const running = tasks.some((t) => t.kind === "host.support_bundle" && (t.state === "running" || t.state === "queued"));
  useLiveEvent((type, d) => { if (type === "task" && d.kind === "host.support_bundle" && d.state !== "running") list.reload(); }, []);
  const i = info.data;
  return (
    <div className="grid c2">
      <Panel title="Support information" icon="info">
        <ErrorBox error={info.error} onRetry={info.reload} />
        {i && <div className="kv">
          <div>Product</div><div>{i.product} {i.version}</div>
          <div>Host name</div><div>{i.hostname}</div>
          <div>Manufacturer</div><div>{i.manufacturer || "—"}</div>
          <div>Model</div><div>{i.model || "—"}</div>
          <div>Serial number</div><div className="mono">{i.serial || "—"}</div>
          <div>System UUID</div><div className="mono">{i.uuid || "—"}</div>
          <div>BIOS</div><div>{i.bios || "—"}</div>
          <div>Certificate SHA-256</div><div className="mono small" style={{ wordBreak: "break-all" }}>{i.cert_sha256 || "—"}</div>
        </div>}
      </Panel>
      <Panel title="Support bundle" icon="log" right={can("host.config") && <Btn size="sm" kind="primary" disabled={busy || running}
        onClick={() => run(() => api.post("/api/v1/host/support-bundles"), "Generating support bundle")}>{running ? "Generating…" : "Generate support bundle"}</Btn>}>
        <div className="small muted" style={{ marginBottom: 8 }}>A .tar.gz with logs of the current and previous boot, service state, network, storage, VM definitions and LSX-MC configuration.
          Passwords, keys and the SNMP community are left out. The 3 newest bundles are kept.</div>
        <ErrorBox error={list.error} onRetry={list.reload} />
        <table className="dt">
          <thead><tr><th>Bundle</th><th className="num">Size</th><th>Created</th><th /></tr></thead>
          <tbody>
            {(list.data ?? []).length === 0 && <tr><td className="empty" colSpan={4}>No support bundles</td></tr>}
            {(list.data ?? []).map((b) => <tr key={b.name}><td className="mono small">{b.name}</td><td className="num">{bytes(b.size)}</td><td className="nowrap">{ts(b.created)}</td>
              <td className="right"><a className="btn sm" href={`/api/v1/host/support-bundles/${enc(b.name)}`} download>Download</a></td></tr>)}
          </tbody>
        </table>
      </Panel>
    </div>
  );
}
