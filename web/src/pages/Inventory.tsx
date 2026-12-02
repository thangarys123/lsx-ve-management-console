// SPDX-License-Identifier: GPL-2.0-only
/* The inventory of the console, laid out like the vSphere Client: a tree of the console, its datacenters,
   hosts, VMs and containers on the left; the selected object with its tabs on the right. Everything shown
   is what the console last read from each host (GET /api/v1/inventory/*); host operations go through the
   console's pass-through (/api/v1/hosts/{id}/api/v1/...), which only allows the operations offered here. */
import { createContext, ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { NavLink, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, enc } from "../api";
import { Icon } from "../icons";
import { useLive } from "../live";
import { useSession } from "../session";
import { Btn, Confirm, DataTable, Dropdown, ErrorBox, Field, Loading, Modal, TaskState, useAction, useAsync, VmState } from "../ui";
import { ago, bytes, cls, duration, mib, ts, OS_LABEL } from "../util";
import { UpdateTab } from "./HostManage";

/* ------------------------------------------------------------------ types and shared state */
export interface TreeVM { uuid: string; name: string; state: string; template: boolean }
export interface TreeHost { id: number; name: string; address: string; status: string; maintenance: boolean; vms: TreeVM[]; containers: { name: string; state: string }[] }
export interface TreeDC { id: number; name: string; hosts: TreeHost[] }
export interface Tree { console: { name: string; id: string; product: string; version: string; build: string }; datacenters: TreeDC[] }
interface Cap { cpu_mhz: number; cpu_used_mhz: number; mem: number; mem_used: number; storage: number; storage_used: number }
interface Totals { hosts: number; vms: number; templates: number; containers: number; datastores: number; networks: number; capacity: Cap }

interface Inv { tree: Tree | null; reload: () => void; version: number }
export const InvCtx = createContext<Inv>({ tree: null, reload: () => {}, version: 0 });
const useInv = () => useContext(InvCtx);

export function useTree(): Inv {
  const { invVersion } = useLive();
  const { data, reload } = useAsync<Tree>(() => api.get("/api/v1/inventory/tree"), [invVersion]);
  return { tree: data, reload, version: invVersion };
}

const HOST_BAD = new Set(["not_responding", "auth_failed", "thumbprint", "disconnected"]);
const ghz = (mhz: number) => (mhz >= 1000 ? `${(mhz / 1000).toFixed(2)} GHz` : `${Math.round(mhz)} MHz`);
const tb = (n: number) => bytes(n, 2);

function hostIcon(h: { status: string; maintenance?: boolean }) {
  const bad = HOST_BAD.has(h.status);
  return <span className={cls("inv-ico host", bad && "bad", h.maintenance && "maint")}><Icon name="host" size={14} />
    {bad && <i className="inv-dot err" />}{!bad && h.maintenance && <i className="inv-dot warn" />}</span>;
}
function vmIcon(state: string, template?: boolean) {
  return <span className={cls("inv-ico vm", state)}><Icon name={template ? "template" : "vm"} size={14} />
    {state === "running" && <i className="inv-play" />}</span>;
}

/* ------------------------------------------------------------------ navigator */
type NavTab = "hosts" | "vms" | "storage" | "network";

export function InventoryNav() {
  const { tree } = useInv();
  const [tab, setTabRaw] = useState<NavTab>(() => { try { return (localStorage.getItem("lsxmc.navTab") as NavTab) || "hosts"; } catch { return "hosts"; } });
  const setTab = (t: NavTab) => { setTabRaw(t); try { localStorage.setItem("lsxmc.navTab", t); } catch { /* not kept */ } };
  const [open, setOpen] = useState<Record<string, boolean>>(() => { try { return JSON.parse(localStorage.getItem("lsxmc.navOpen") || "{}"); } catch { return {}; } });
  const toggle = (k: string, def = true) => {
    const n = { ...open, [k]: !(open[k] ?? def) };
    setOpen(n);
    try { localStorage.setItem("lsxmc.navOpen", JSON.stringify(n)); } catch { /* not kept */ }
  };
  const isOpen = (k: string, def = true) => open[k] ?? def;
  const { version } = useInv();
  const stores = useAsync<any[]>(() => tab === "storage" ? api.get("/api/v1/inventory/datastores") : Promise.resolve([]), [tab, version]);
  const nets = useAsync<any[]>(() => tab === "network" ? api.get("/api/v1/inventory/networks") : Promise.resolve([]), [tab, version]);

  const Twisty = ({ k, def = true, empty }: { k: string; def?: boolean; empty?: boolean }) => (
    <span className={cls("twisty", empty && "hidden")} onClick={(e) => { e.preventDefault(); e.stopPropagation(); toggle(k, def); }}>
      <Icon name={isOpen(k, def) ? "down" : "right"} size={10} />
    </span>
  );
  const link = ({ isActive }: { isActive: boolean }) => cls("inv-item", isActive && "active");

  return (
    <nav className="nav inv-nav" aria-label="Inventory">
      <div className="inv-tabs" role="tablist">
        {([["hosts", "host", "Hosts and Clusters"], ["vms", "vms", "VMs and Templates"], ["storage", "storage", "Storage"], ["network", "network", "Networking"]] as [NavTab, string, string][]).map(([k, ic, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={cls(tab === k && "active")} title={label} onClick={() => setTab(k)}>
            <Icon name={ic} size={17} />
          </button>
        ))}
      </div>
      {!tree ? <Loading /> : (
        <div className="inv-tree">
          <NavLink end to="/" className={link}>
            <Twisty k="root" />
            <span className="inv-ico console"><Icon name="vcenter" size={14} /></span>
            <span className="label">{tree.console.name}</span>
          </NavLink>
          {isOpen("root") && tree.datacenters.map((dc) => {
            const dk = `dc${dc.id}`;
            let children: ReactNode = null;
            if (tab === "hosts") {
              children = dc.hosts.map((h) => {
                const hk = `h${h.id}`;
                const kids = h.vms.length + h.containers.length;
                return (
                  <div key={h.id}>
                    <NavLink to={`/host/${h.id}`} className={link} style={{ paddingLeft: 34 }}>
                      <Twisty k={hk} empty={!kids} />
                      {hostIcon(h)}
                      <span className={cls("label", HOST_BAD.has(h.status) && "italic")}>
                        {h.name}{h.status === "not_responding" ? " (Not responding)" : HOST_BAD.has(h.status) ? " (Disconnected)" : h.maintenance ? " (Maintenance mode)" : ""}
                      </span>
                    </NavLink>
                    {isOpen(hk) && <>
                      {h.vms.map((v) => (
                        <NavLink key={v.uuid} to={`/vm/${h.id}/${v.uuid}`} className={link} style={{ paddingLeft: 66 }} title={v.name}>
                          {vmIcon(v.state, v.template)}<span className="label">{v.name}</span>
                        </NavLink>
                      ))}
                      {h.containers.map((c) => (
                        <NavLink key={c.name} to={`/ct/${h.id}/${enc(c.name)}`} className={link} style={{ paddingLeft: 66 }} title={c.name}>
                          <span className={cls("inv-ico vm", c.state)}><Icon name="container" size={14} /></span><span className="label">{c.name}</span>
                        </NavLink>
                      ))}
                    </>}
                  </div>
                );
              });
            } else if (tab === "vms") {
              const vms = dc.hosts.flatMap((h) => h.vms.map((v) => ({ ...v, hid: h.id }))).sort((a, b) => a.name.localeCompare(b.name));
              children = vms.map((v) => (
                <NavLink key={v.uuid} to={`/vm/${v.hid}/${v.uuid}`} className={link} style={{ paddingLeft: 50 }} title={v.name}>
                  {vmIcon(v.state, v.template)}<span className="label">{v.name}</span>
                </NavLink>
              ));
            } else if (tab === "storage") {
              const names = [...new Set((stores.data ?? []).filter((d) => d.datacenter_id === dc.id).map((d) => d.name))].sort();
              children = names.map((n) => (
                <NavLink key={n} to={`/datastore/${dc.id}/${enc(n)}`} className={link} style={{ paddingLeft: 50 }}>
                  <span className="inv-ico"><Icon name="storage" size={14} /></span><span className="label">{n}</span>
                </NavLink>
              ));
            } else {
              const names = [...new Set((nets.data ?? []).filter((d) => d.datacenter_id === dc.id).map((d) => d.name))].sort();
              children = names.map((n) => (
                <NavLink key={n} to={`/network/${dc.id}/${enc(n)}`} className={link} style={{ paddingLeft: 50 }}>
                  <span className="inv-ico"><Icon name="network" size={14} /></span><span className="label">{n}</span>
                </NavLink>
              ));
            }
            return (
              <div key={dc.id}>
                <NavLink to={`/dc/${dc.id}`} className={link} style={{ paddingLeft: 18 }}>
                  <Twisty k={dk} />
                  <span className="inv-ico dc"><Icon name="datacenter" size={14} /></span>
                  <span className="label">{dc.name}</span>
                </NavLink>
                {isOpen(dk) && children}
              </div>
            );
          })}
          {tree.datacenters.length === 0 && <div className="inv-empty small muted">The inventory is empty. Create a datacenter, then add your LSX-VE hosts to it.</div>}
        </div>
      )}
    </nav>
  );
}

/* ------------------------------------------------------------------ object page frame */
function ObjectPage({ icon, title, sub, actions, tabs, children }: {
  icon: ReactNode; title: ReactNode; sub?: ReactNode; actions?: ReactNode; tabs: [string, string][]; children: (tab: string) => ReactNode;
}) {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") && tabs.some(([k]) => k === params.get("tab")) ? params.get("tab")! : tabs[0][0];
  return (
    <div className="obj">
      <div className="obj-head">
        <span className="obj-icon">{icon}</span>
        <h1>{title}</h1>
        {sub && <span className="obj-sub">{sub}</span>}
        {actions && <><span className="obj-sep" />{actions}</>}
      </div>
      <div className="obj-tabs" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={cls(tab === k && "active")} onClick={() => setParams({ tab: k })}>{label}</button>
        ))}
      </div>
      <div className="obj-body">{children(tab)}</div>
    </div>
  );
}

function Card({ title, children, footer, right, className }: { title: string; children: ReactNode; footer?: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <section className={cls("card", className)}>
      <div className="card-h"><span>{title}</span>{right && <span className="card-r">{right}</span>}</div>
      <div className="card-b">{children}</div>
      {footer && <div className="card-f">{footer}</div>}
    </section>
  );
}

function Bar({ label, used, total, fmt }: { label: string; used: number; total: number; fmt: (n: number) => string }) {
  const p = total > 0 ? Math.min(100, (used / total) * 100) : 0;
  return (
    <div className="capbar">
      <div className="capbar-top"><span>{label}</span><span>Free: {fmt(Math.max(0, total - used))}</span></div>
      <div className={cls("capbar-bar", p >= 90 ? "err" : p >= 75 ? "warn" : "")}><i style={{ width: `${p}%` }} /></div>
      <div className="capbar-bot"><span>Used: {fmt(used)}</span><span>Capacity: {fmt(total)}</span></div>
    </div>
  );
}

function Capacity({ cap }: { cap?: Partial<Cap> | null }) {
  if (!cap) return null;
  return (
    <div className="capbars">
      <Bar label="CPU" used={cap.cpu_used_mhz ?? 0} total={cap.cpu_mhz ?? 0} fmt={ghz} />
      <Bar label="Memory" used={cap.mem_used ?? 0} total={cap.mem ?? 0} fmt={(n) => bytes(n, 2)} />
      <Bar label="Storage" used={cap.storage_used ?? 0} total={cap.storage ?? 0} fmt={tb} />
    </div>
  );
}

function KV({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return <dl className="okv">{rows.map(([k, v], i) => <div key={i}><dt>{k}</dt><dd>{v ?? "—"}</dd></div>)}</dl>;
}

/* ------------------------------------------------------------------ lists */
function useList<T = any>(path: string, deps: unknown[] = []) {
  const { version } = useInv();
  return useAsync<T[]>(() => api.get(path), [path, version, ...deps]);
}

function HostTable({ dc }: { dc?: number }) {
  const nav = useNavigate();
  const { data, error } = useList(`/api/v1/hosts${dc ? `?datacenter=${dc}` : ""}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return <DataTable rows={data} rowKey={(r: any) => String(r.id)} onOpen={(r: any) => nav(`/host/${r.id}`)}
    empty="No hosts" cols={[
      { key: "name", label: "Name", sort: (r: any) => r.name, render: (r: any) => <a className="lnk" onClick={() => nav(`/host/${r.id}`)}>{hostIcon(r)} {r.name}</a> },
      { key: "status", label: "State", sort: (r: any) => r.status, render: (r: any) => <span className={cls("status", r.status === "connected" ? (r.maintenance ? "warning" : "ok") : r.status === "not_responding" ? "error" : "shutoff")}>{r.maintenance && r.status === "connected" ? "Maintenance mode" : r.status_text}</span> },
      { key: "alarms", label: "Status", render: (r: any) => r.alarms.critical ? <span className="status critical">Alert</span> : r.alarms.warning ? <span className="status warning">Warning</span> : <span className="status ok">Normal</span> },
      { key: "cpu", label: "CPU usage", num: true, sort: (r: any) => r.capacity?.cpu_pct ?? 0, render: (r: any) => r.capacity?.cpu_mhz ? `${ghz(r.capacity.cpu_used_mhz)} (${Math.round(r.capacity.cpu_pct ?? 0)}%)` : "—" },
      { key: "mem", label: "Memory usage", num: true, render: (r: any) => r.capacity?.mem ? `${bytes(r.capacity.mem_used)} of ${bytes(r.capacity.mem)}` : "—" },
      { key: "version", label: "Version", render: (r: any) => r.version ? `LSX-VE ${r.version}` : "—" },
      { key: "last_ok", label: "Last read", render: (r: any) => ago(r.last_ok) },
    ]} />;
}

function VmTable({ query, showHost = true }: { query: string; showHost?: boolean }) {
  const nav = useNavigate();
  const { data, error } = useList(`/api/v1/inventory/vms${query}`);
  const [f, setF] = useState("");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return <>
    <div className="toolbar"><input className="search" placeholder="Filter" value={f} onChange={(e) => setF(e.target.value)} /><span className="muted small">{data.length} virtual machine(s)</span></div>
    <DataTable rows={data} filter={f} rowKey={(r: any) => `${r.host_id}:${r.uuid}`} onOpen={(r: any) => nav(`/vm/${r.host_id}/${r.uuid}`)}
      empty="No virtual machines" cols={[
        { key: "name", label: "Name", sort: (r: any) => r.name.toLowerCase(), render: (r: any) => <a className="lnk" onClick={() => nav(`/vm/${r.host_id}/${r.uuid}`)}>{vmIcon(r.state, r.template)} {r.name}</a> },
        { key: "state", label: "State", sort: (r: any) => r.state, render: (r: any) => <VmState state={r.state} /> },
        ...(showHost ? [{ key: "host", label: "Host", sort: (r: any) => r.host_name, render: (r: any) => <a className="lnk" onClick={() => nav(`/host/${r.host_id}`)}>{r.host_name}</a> }] : []),
        { key: "vcpus", label: "CPUs", num: true, sort: (r: any) => r.vcpus },
        { key: "mem", label: "Memory", num: true, sort: (r: any) => r.memory_mib, render: (r: any) => mib(r.memory_mib) },
        { key: "cpu", label: "Host CPU", num: true, sort: (r: any) => r.cpu_pct ?? -1, render: (r: any) => r.cpu_pct !== undefined && r.state === "running" ? `${r.cpu_pct.toFixed(0)}%` : "—" },
        { key: "os", label: "Guest OS", render: (r: any) => OS_LABEL[r.os_type] ?? r.os_type ?? "—" },
      ]} />
  </>;
}

function DatastoreTable({ query }: { query: string }) {
  const nav = useNavigate();
  const { data, error } = useList(`/api/v1/inventory/datastores${query}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return <DataTable rows={data} rowKey={(r: any) => `${r.host_id}:${r.name}`} empty="No datastores" cols={[
    { key: "name", label: "Name", sort: (r: any) => r.name, render: (r: any) => <a className="lnk" onClick={() => nav(`/datastore/${r.datacenter_id}/${enc(r.name)}`)}><Icon name="storage" size={13} /> {r.name}</a> },
    { key: "state", label: "Status", render: (r: any) => <span className={cls("status", r.active ? "ok" : "error")}>{r.active ? "Normal" : "Inaccessible"}</span> },
    { key: "type", label: "Type", render: (r: any) => ({ dir: "Local", fs: "Local", logical: "LVM", netfs: "NFS", iscsi: "iSCSI" } as any)[r.type] ?? r.type ?? "—" },
    { key: "host", label: "Host", sort: (r: any) => r.host_name, render: (r: any) => r.host_name },
    { key: "cap", label: "Capacity", num: true, sort: (r: any) => r.capacity, render: (r: any) => tb(r.capacity) },
    { key: "free", label: "Free", num: true, sort: (r: any) => r.available ?? 0, render: (r: any) => tb(r.available ?? r.capacity - r.allocation) },
  ]} />;
}

function NetworkTable({ query }: { query: string }) {
  const nav = useNavigate();
  const { data, error } = useList(`/api/v1/inventory/networks${query}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return <DataTable rows={data} rowKey={(r: any) => `${r.host_id}:${r.name}`} empty="No networks" cols={[
    { key: "name", label: "Name", sort: (r: any) => r.name, render: (r: any) => <a className="lnk" onClick={() => nav(`/network/${r.datacenter_id}/${enc(r.name)}`)}><Icon name="network" size={13} /> {r.name}</a> },
    { key: "vswitch", label: "Virtual switch", render: (r: any) => r.vswitch ?? r.bridge ?? "—" },
    { key: "vlan", label: "VLAN ID", num: true, render: (r: any) => r.vlan ? r.vlan : "—" },
    { key: "host", label: "Host", sort: (r: any) => r.host_name, render: (r: any) => r.host_name },
  ]} />;
}

function Monitor({ hostId }: { hostId?: number }) {
  const { version } = useInv();
  const alarms = useAsync<any[]>(() => api.get("/api/v1/inventory/alarms"), [version]);
  const tasks = useAsync<any[]>(() => api.get("/api/v1/inventory/tasks?limit=200"), [version]);
  const al = (alarms.data ?? []).filter((a) => hostId === undefined || a.host_id === hostId);
  const tk = (tasks.data ?? []).filter((t) => hostId === undefined || t.host_id === hostId);
  return <div className="stack">
    <h3 className="sec-h">Triggered alarms</h3>
    <DataTable rows={al} rowKey={(r: any) => `${r.host_id}:${r.id}`} empty="No triggered alarms" cols={[
      { key: "sev", label: "Severity", render: (r: any) => <span className={cls("status", r.severity === "critical" ? "critical" : r.severity === "warning" ? "warning" : "ok")}>{r.severity}</span> },
      { key: "obj", label: "Object", render: (r: any) => r.host_name || "Console" },
      { key: "name", label: "Alarm", render: (r: any) => r.name },
      { key: "msg", label: "Details", render: (r: any) => r.message },
      { key: "since", label: "Triggered", render: (r: any) => ts(r.since) },
    ]} />
    <h3 className="sec-h">Tasks</h3>
    <DataTable rows={tk} rowKey={(r: any) => `${r.host_id}:${r.id}`} empty="No tasks" cols={[
      { key: "d", label: "Task", render: (r: any) => r.description },
      { key: "t", label: "Target", render: (r: any) => r.target_name || "—" },
      { key: "h", label: "Host", render: (r: any) => r.host_name || "Console" },
      { key: "s", label: "Status", render: (r: any) => <span title={r.message}><TaskState state={r.state} /></span> },
      { key: "u", label: "Initiator", render: (r: any) => r.username },
      { key: "c", label: "Completed", render: (r: any) => ts(r.finished) },
    ]} />
  </div>;
}

/* ------------------------------------------------------------------ the console (root) */
export function ConsoleView() {
  const { tree } = useInv();
  const { can } = useSession();
  const nav = useNavigate();
  const [newDc, setNewDc] = useState(false);
  const [addHost, setAddHost] = useState(false);
  const { version } = useInv();
  const tot = useAsync<Totals>(() => api.get("/api/v1/inventory/summary"), [version]);
  const alarms = useAsync<any[]>(() => api.get("/api/v1/inventory/alarms"), [version]);
  if (!tree) return <Loading />;
  const crit = (alarms.data ?? []).filter((a) => a.severity === "critical").length;
  const warn = (alarms.data ?? []).filter((a) => a.severity === "warning").length;
  const actions = <Dropdown label="Actions" icon="more" items={[
    { label: "New datacenter...", icon: "datacenter", onClick: () => setNewDc(true), disabled: !can("inventory.manage") },
    { label: "Add host...", icon: "plus", onClick: () => setAddHost(true), disabled: !can("inventory.manage") || tree.datacenters.length === 0 },
    "sep",
    { label: "Administration", icon: "manage", onClick: () => nav("/admin"), disabled: !can("host.view") },
  ]} />;
  return (
    <ObjectPage icon={<Icon name="vcenter" size={22} />} title={tree.console.name} actions={actions}
      tabs={[["summary", "Summary"], ["monitor", "Monitor"], ["datacenters", "Datacenters"], ["hosts", "Hosts"], ["vms", "VMs"], ["datastores", "Datastores"], ["networks", "Networks"], ["updates", "Updates"]]}>
      {(tab) => <>
        {tab === "summary" && <>
          <div className="sum-top">
            <span className="sum-icon"><Icon name="vcenter" size={56} /></span>
            <KV rows={[["Product", tree.console.product], ["Edition", "Public Development Test Build"], ["Version", tree.console.version], ["Build", tree.console.build],
              ["Datacenters", tree.datacenters.length], ["Hosts", tot.data?.hosts ?? "—"], ["Virtual machines", tot.data?.vms ?? "—"],
              ["Containers", tot.data?.containers ?? "—"]]} />
            <div className="grow" />
            <Capacity cap={tot.data?.capacity} />
          </div>
          <div className="cards">
            <Card title="Health status">
              <div className="health">
                <Icon name={crit ? "error" : warn ? "warn" : "check"} size={28} style={{ color: crit ? "var(--err)" : warn ? "var(--warn)" : "var(--ok)" }} />
                <div><b>{crit ? "Alert" : warn ? "Warning" : "Good"}</b><div className="small muted">{crit} critical, {warn} warning alarm(s) on the console and its hosts</div></div>
              </div>
            </Card>
            <Card title="Hosts">
              {tree.datacenters.flatMap((d) => d.hosts).length === 0 ? <div className="muted small">No hosts yet.{can("inventory.manage") && tree.datacenters.length > 0 && <> <a className="lnk" onClick={() => setAddHost(true)}>Add a host</a></>}</div> :
                <KV rows={[["Connected", tree.datacenters.flatMap((d) => d.hosts).filter((h) => h.status === "connected").length],
                  ["In maintenance mode", tree.datacenters.flatMap((d) => d.hosts).filter((h) => h.maintenance).length],
                  ["Not responding", tree.datacenters.flatMap((d) => d.hosts).filter((h) => h.status === "not_responding").length],
                  ["Disconnected", tree.datacenters.flatMap((d) => d.hosts).filter((h) => HOST_BAD.has(h.status) && h.status !== "not_responding").length]]} />}
            </Card>
            {tree.datacenters.length === 0 && can("inventory.manage") && (
              <Card title="Get started">
                <p className="small">Create a datacenter, then add your LSX-VE hosts to it with the user name and password of an administrator of each host.
                  The console then works as the account <code>lsxmc</code> on every host.</p>
                <Btn kind="primary" icon="datacenter" onClick={() => setNewDc(true)}>New datacenter</Btn>
              </Card>
            )}
          </div>
        </>}
        {tab === "monitor" && <Monitor />}
        {tab === "datacenters" && <DataTable rows={tree.datacenters} rowKey={(r) => String(r.id)} onOpen={(r) => nav(`/dc/${r.id}`)} empty="No datacenters" cols={[
          { key: "name", label: "Name", render: (r) => <a className="lnk" onClick={() => nav(`/dc/${r.id}`)}><Icon name="datacenter" size={13} /> {r.name}</a> },
          { key: "hosts", label: "Hosts", num: true, render: (r) => r.hosts.length },
          { key: "vms", label: "Virtual machines", num: true, render: (r) => r.hosts.reduce((n, h) => n + h.vms.length, 0) },
        ]} />}
        {tab === "hosts" && <HostTable />}
        {tab === "vms" && <VmTable query="" />}
        {tab === "datastores" && <DatastoreTable query="" />}
        {tab === "networks" && <NetworkTable query="" />}
        {tab === "updates" && <>
          <UpdateTab />
          <h3 className="sec-h">Updates of the hosts</h3>
          <HostsUpdates />
        </>}
        {newDc && <DatacenterDialog onClose={() => setNewDc(false)} />}
        {addHost && <AddHostWizard onClose={() => setAddHost(false)} />}
      </>}
    </ObjectPage>
  );
}

function DatacenterDialog({ dc, onClose }: { dc?: TreeDC; onClose: () => void }) {
  const [name, setName] = useState(dc?.name ?? "Datacenter");
  const { run, busy } = useAction();
  const { reload } = useInv();
  const nav = useNavigate();
  const save = async () => {
    const r = await run(() => dc ? api.patch(`/api/v1/datacenters/${dc.id}`, { name }) : api.post("/api/v1/datacenters", { name }),
      dc ? "Datacenter renamed" : "Datacenter created");
    if (r) { reload(); onClose(); if (!dc) nav(`/dc/${r.id}`); }
  };
  return (
    <Modal title={dc ? "Rename datacenter" : "New datacenter"} icon="datacenter" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={busy || !name.trim()} onClick={save}>OK</Btn></>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <Field label="Name"><input autoFocus value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></Field>
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}

/* ------------------------------------------------------------------ Add host (vCenter: Add Host wizard) */
function AddHostWizard({ dcId, onClose }: { dcId?: number; onClose: () => void }) {
  const { tree } = useInv();
  const [step, setStep] = useState(0);
  const [address, setAddress] = useState("");
  const [port, setPort] = useState("443");
  const [dc, setDc] = useState<number>(dcId ?? tree?.datacenters[0]?.id ?? 0);
  const [probe, setProbe] = useState<any>(null);
  const [user, setUser] = useState("root");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const steps = ["Name and location", "Security alert", "Connection settings", "Ready to complete"];
  const next = async () => {
    setErr(null);
    if (step === 0) {
      setBusy(true);
      try { setProbe(await api.post("/api/v1/hosts/probe", { address: address.trim(), port: Number(port) || 443 })); setStep(1); }
      catch (e: any) { setErr(e.message); }
      finally { setBusy(false); }
      return;
    }
    setStep(step + 1);
  };
  const finish = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.post("/api/v1/hosts", { datacenter_id: dc, address: probe.address, port: probe.port, username: user, password: pw,
        thumbprint: probe.certificate.thumbprint });
      onClose();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  const c = probe?.certificate;
  return (
    <Modal title="Add host" icon="host" size="mid" onClose={onClose}
      footer={<>
        <Btn onClick={onClose}>Cancel</Btn>
        {step > 0 && <Btn onClick={() => setStep(step - 1)} disabled={busy}>Back</Btn>}
        {step < 3 ? <Btn kind="primary" disabled={busy || (step === 0 && (!address.trim() || !dc)) || (step === 2 && (!user || !pw))} onClick={next}>{step === 1 ? "Yes, trust this host" : "Next"}</Btn>
          : <Btn kind="primary" disabled={busy} onClick={finish}>Finish</Btn>}
      </>}>
      <div className="wiz">
        <ol className="wiz-steps">{steps.map((s, i) => <li key={s} className={cls(i === step && "cur", i < step && "done")}>{i + 1}. {s}</li>)}</ol>
        <div className="wiz-body form">
          {step === 0 && <>
            <Field label="Host name or IP address" help="The management address of an LSX-VE host (LSX-VE 1.3.0 or later)."><input autoFocus value={address} onChange={(e) => setAddress(e.target.value)} placeholder="192.168.1.111" /></Field>
            <Field label="Port"><input value={port} onChange={(e) => setPort(e.target.value.replace(/\D/g, ""))} style={{ width: 100 }} /></Field>
            <Field label="Location">
              <select value={dc} onChange={(e) => setDc(Number(e.target.value))}>{tree?.datacenters.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
            </Field>
          </>}
          {step === 1 && c && <>
            <div className="alert warn"><Icon name="warn" /><div className="grow">The certificate of <b>{probe.address}</b> cannot be verified by a certificate authority.
              Compare the thumbprint with the one shown on the host's console (F2 &gt; View Support Information) before you trust it.</div></div>
            <KV rows={[["Host", `${probe.host.hostname} (${probe.host.product} ${probe.host.version}, build ${probe.host.build})`],
              ["SHA-256 thumbprint", <code className="fingerprint">{c.thumbprint}</code>], ["Subject", c.subject || "—"], ["Issuer", c.issuer || "—"],
              ["Valid until", c.not_after || "—"]]} />
          </>}
          {step === 2 && <>
            <div className="small muted">The user name and password of an administrator of the host are used once, to give the console its own account
              (<code>lsxmc</code>) and token on the host. They are not stored.</div>
            <Field label="User name"><input autoFocus value={user} autoComplete="off" onChange={(e) => setUser(e.target.value)} /></Field>
            <Field label="Password"><input type="password" value={pw} autoComplete="new-password" onChange={(e) => setPw(e.target.value)} /></Field>
          </>}
          {step === 3 && <KV rows={[["Host", `${probe.host.hostname} (${probe.address}${probe.port !== 443 ? `:${probe.port}` : ""})`], ["Version", `LSX-VE ${probe.host.version}`],
            ["Location", tree?.datacenters.find((d) => d.id === dc)?.name], ["Connect as", user], ["Thumbprint", <code className="fingerprint">{c?.thumbprint}</code>]]} />}
          {err && <div className="alert err"><Icon name="error" /><div className="grow">{err}</div></div>}
          {step === 3 && <div className="small muted">The host is added by a task (Recent tasks). Its virtual machines keep running.</div>}
        </div>
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ updates of all hosts (console and datacenter) */
function updateText(u: any): { text: string; tone: string } {
  if (u.status !== "connected") return { text: "Host not connected", tone: "shutoff" };
  if (u.enabled === false) return { text: "Updates switched off on the host", tone: "shutoff" };
  if (u.error) return { text: `Check failed: ${u.error}`, tone: "error" };
  if (u.available) {
    const parts = [u.lsxve_available && u.latest ? `LSX-VE ${u.latest.version}` : "", u.rpm_updates?.count ? `${u.rpm_updates.count} Rocky Linux package(s)` : ""].filter(Boolean);
    return { text: `Available: ${parts.join(", ") || "updates"}`, tone: "warning" };
  }
  if (u.reboot_pending) return { text: "Up to date, restart required", tone: "warning" };
  return { text: u.checked ? "Up to date" : "Not checked yet", tone: u.checked ? "ok" : "shutoff" };
}

function HostsUpdates({ dc }: { dc?: number }) {
  const { can } = useSession();
  const nav = useNavigate();
  const { version } = useInv();
  const { run, busy } = useAction();
  const { data, error, reload } = useAsync<any[]>(() => api.get("/api/v1/inventory/updates"), [version]);
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { if (data) setRows(data); }, [data]);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!rows) return <Loading />;
  const list = rows.filter((r) => dc === undefined || r.datacenter_id === dc);
  const avail = list.filter((r) => r.status === "connected" && r.available).length;
  const checkAll = () => run(() => api.post<any[]>("/api/v1/inventory/updates/check", dc ? { datacenter_id: dc } : {}), "Update check finished on the hosts")
    .then((r) => { if (r) setRows(r); });
  return (
    <div className="stack">
      <div className="toolbar">
        <Btn icon="refresh" kind="primary" disabled={busy || !can("hosts.update") || !list.some((r) => r.status === "connected")} onClick={checkAll}>
          {busy ? "Checking the hosts..." : "Check all hosts for updates"}</Btn>
        <span className="small muted">{list.length} host(s){avail ? `, ${avail} with updates available` : ""}. Install an update on the host's Updates tab.</span>
      </div>
      <DataTable rows={list} rowKey={(r: any) => String(r.id)} onOpen={(r: any) => nav(`/host/${r.id}?tab=updates`)} empty="No hosts in the inventory" cols={[
        { key: "n", label: "Host", sort: (r: any) => r.name, render: (r: any) => <a className="lnk" onClick={() => nav(`/host/${r.id}?tab=updates`)}><Icon name="host" size={13} /> {r.name}</a> },
        ...(dc === undefined ? [{ key: "dc", label: "Datacenter", render: (r: any) => r.datacenter }] : []),
        { key: "v", label: "Installed", render: (r: any) => r.version ? `LSX-VE ${r.version} (${r.build})` : "—" },
        { key: "s", label: "Update status", render: (r: any) => { const t = updateText(r); return <span className={cls("status", t.tone)}>{t.text}</span>; } },
        { key: "c", label: "Last checked", render: (r: any) => r.checked ? ago(r.checked) : "—" },
        { key: "m", label: "Maintenance", render: (r: any) => r.maintenance ? <span className="badge amber">Maintenance mode</span> : "" },
      ]} />
    </div>
  );
}

/* ------------------------------------------------------------------ datacenter */
export function DatacenterView() {
  const { id } = useParams();
  const { tree, reload } = useInv();
  const { can } = useSession();
  const nav = useNavigate();
  const { run } = useAction();
  const [dlg, setDlg] = useState<"" | "rename" | "remove" | "host">("");
  const { version } = useInv();
  const dcId = Number(id);
  const tot = useAsync<Totals>(() => api.get(`/api/v1/inventory/summary?datacenter=${dcId}`), [dcId, version]);
  const dc = tree?.datacenters.find((d) => d.id === dcId);
  if (!tree) return <Loading />;
  if (!dc) return <div className="page"><div className="empty-state"><h3>This datacenter is not in the inventory</h3></div></div>;
  const actions = <Dropdown label="Actions" icon="more" disabled={!can("inventory.manage")} items={[
    { label: "Add host...", icon: "plus", onClick: () => setDlg("host") },
    { label: "Rename...", icon: "edit", onClick: () => setDlg("rename") },
    "sep",
    { label: "Delete", icon: "trash", danger: true, onClick: () => setDlg("remove"), disabled: dc.hosts.length > 0 },
  ]} />;
  return (
    <ObjectPage icon={<Icon name="datacenter" size={22} />} title={dc.name} actions={actions}
      tabs={[["summary", "Summary"], ["monitor", "Monitor"], ["hosts", "Hosts"], ["vms", "VMs"], ["datastores", "Datastores"], ["networks", "Networks"], ["updates", "Updates"]]}>
      {(tab) => <>
        {tab === "updates" && <HostsUpdates dc={dcId} />}
        {tab === "summary" && <div className="sum-top">
          <span className="sum-icon"><Icon name="datacenter" size={56} /></span>
          <KV rows={[["Hosts", tot.data?.hosts ?? "—"], ["Virtual machines", tot.data?.vms ?? "—"], ["Templates", tot.data?.templates ?? "—"],
            ["Containers", tot.data?.containers ?? "—"], ["Networks", tot.data?.networks ?? "—"], ["Datastores", tot.data?.datastores ?? "—"]]} />
          <div className="grow" />
          <Capacity cap={tot.data?.capacity} />
        </div>}
        {tab === "monitor" && <Monitor />}
        {tab === "hosts" && <HostTable dc={dcId} />}
        {tab === "vms" && <VmTable query={`?datacenter=${dcId}`} />}
        {tab === "datastores" && <DatastoreTable query={`?datacenter=${dcId}`} />}
        {tab === "networks" && <NetworkTable query={`?datacenter=${dcId}`} />}
        {dlg === "rename" && <DatacenterDialog dc={dc} onClose={() => setDlg("")} />}
        {dlg === "host" && <AddHostWizard dcId={dc.id} onClose={() => setDlg("")} />}
        {dlg === "remove" && <Confirm title="Delete datacenter" danger confirmLabel="Delete" message={`Delete the empty datacenter ${dc.name}?`}
          onClose={() => setDlg("")} onConfirm={async () => { if (await run(() => api.del(`/api/v1/datacenters/${dc.id}`), "Datacenter deleted")) { reload(); nav("/"); } }} />}
      </>}
    </ObjectPage>
  );
}

/* ------------------------------------------------------------------ host */
export function HostView() {
  const { id } = useParams();
  const hid = Number(id);
  const { version, tree, reload: reloadTree } = useInv();
  const { can } = useSession();
  const nav = useNavigate();
  const { run, busy } = useAction();
  const { data: h, error, reload } = useAsync<any>(() => api.get(`/api/v1/hosts/${hid}`), [hid, version]);
  const [dlg, setDlg] = useState<"" | "maint" | "remove" | "connect" | "move" | "reboot" | "poweroff">("");
  if (error) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>;
  if (!h) return <Loading />;
  const s = h.summary ?? {};
  const ok = h.status === "connected";
  const pass = (method: "post" | "put", path: string, body: any = {}, msg?: string) =>
    run(() => (api as any)[method](`/api/v1/hosts/${hid}${path}`, body), msg).then((r) => { reload(); return r; });
  const actions = <Dropdown label="Actions" icon="more" items={[
    { label: h.maintenance ? "Exit maintenance mode" : "Enter maintenance mode...", icon: "manage", disabled: !ok || !can("hosts.maintenance"),
      onClick: () => h.maintenance ? pass("put", "/api/v1/host/maintenance", { enabled: false }, "Exit maintenance mode requested") : setDlg("maint") },
    "sep",
    { label: "Connect", icon: "refresh", disabled: !can("inventory.manage") || ok, onClick: () => setDlg("connect") },
    { label: "Disconnect", icon: "close", disabled: !can("inventory.manage") || h.status === "disconnected",
      onClick: () => run(() => api.post(`/api/v1/hosts/${hid}/disconnect`), "Host disconnected").then(() => { reload(); reloadTree(); }) },
    { label: "Move to datacenter...", icon: "datacenter", disabled: !can("inventory.manage") || (tree?.datacenters.length ?? 0) < 2, onClick: () => setDlg("move") },
    { label: "Refresh", icon: "refresh", onClick: () => run(() => api.post(`/api/v1/hosts/${hid}/refresh`)).then(reload) },
    "sep",
    { label: "Restart host...", icon: "restart", disabled: !ok || !can("hosts.power"), onClick: () => setDlg("reboot") },
    { label: "Shut down host...", icon: "power", disabled: !ok || !can("hosts.power"), onClick: () => setDlg("poweroff") },
    "sep",
    { label: "Open the host client", icon: "globe", onClick: () => window.open(`https://${h.address}${h.port !== 443 ? `:${h.port}` : ""}/`, "_blank", "noopener") },
    { label: "Remove from inventory...", icon: "trash", danger: true, disabled: !can("inventory.manage"), onClick: () => setDlg("remove") },
  ]} />;
  const cap = h.capacity ?? {};
  return (
    <ObjectPage icon={hostIcon(h)} title={h.name} sub={!ok ? <span className="badge red">{h.status_text}</span> : h.maintenance ? <span className="badge amber">Maintenance mode</span> : undefined} actions={actions}
      tabs={[["summary", "Summary"], ["monitor", "Monitor"], ["vms", "VMs"], ["datastores", "Datastores"], ["networks", "Networks"], ["updates", "Updates"]]}>
      {(tab) => <>
        {!ok && <div className="alert err" style={{ marginBottom: 12 }}><Icon name="error" /><div className="grow"><b>{h.status_text}.</b> {h.error} {h.last_ok ? `Last read ${ago(h.last_ok)}; the data shown is from then.` : ""}</div>
          {can("inventory.manage") && <Btn size="sm" onClick={() => setDlg("connect")}>Connect...</Btn>}</div>}
        {tab === "summary" && <>
          <div className="sum-top">
            <span className="sum-icon"><Icon name="host" size={56} /></span>
            <KV rows={[["Hypervisor", s.version ? `LSX-VE ${s.version} (build ${s.build})` : "—"], ["Model", [s.dmi?.sys_vendor, s.dmi?.product_name].filter(Boolean).join(" ") || "—"],
              ["Processor type", s.cpu?.model], ["Logical processors", s.cpu?.threads], ["Virtual machines", s.vms ? s.vms.running + s.vms.stopped + s.vms.paused : "—"],
              ["State", h.maintenance ? "Maintenance mode" : h.status_text], ["Uptime", s.uptime ? duration(s.uptime) : "—"]]} />
            <div className="grow" />
            <Capacity cap={cap} />
          </div>
          <div className="cards c2">
            <Card title="Hardware">
              <KV rows={[["Manufacturer", s.dmi?.sys_vendor], ["Model", s.dmi?.product_name],
                ["CPU", s.cpu ? `${s.cpu.cores} cores, ${s.cpu.threads} threads × ${ghz(s.cpu.mhz)} (${s.cpu.sockets} socket${s.cpu.sockets > 1 ? "s" : ""})` : "—"],
                ["Memory", cap.mem ? `${bytes(cap.mem_used)} / ${bytes(cap.mem)}` : "—"], ["Firmware", s.firmware ? String(s.firmware).toUpperCase() : "—"],
                ["Networking", s.hostname], ["Storage", s.storage ? `${s.storage.datastores} datastore(s), ${tb(s.storage.capacity)}` : "—"]]} />
            </Card>
            <Card title="Configuration">
              <KV rows={[["Image", s.os?.PRETTY_NAME ?? (s.version ? `LSX-VE ${s.version}` : "—")], ["Kernel", s.kernel],
                ["Management address", `${h.address}${h.port !== 443 ? `:${h.port}` : ""}`],
                ["Certificate thumbprint", <code className="fingerprint small">{h.thumbprint}</code>],
                ["Added", `${ts(h.added)} by ${h.added_by || "—"}`], ["Last read", ago(h.last_ok)]]} />
            </Card>
            <Card title="Alarms">
              {h.alarms.critical + h.alarms.warning === 0 ? <div className="health"><Icon name="check" size={22} style={{ color: "var(--ok)" }} /> No triggered alarms</div>
                : <div className="health"><Icon name="warn" size={22} style={{ color: h.alarms.critical ? "var(--err)" : "var(--warn)" }} /> {h.alarms.critical} critical, {h.alarms.warning} warning (Monitor)</div>}
            </Card>
          </div>
        </>}
        {tab === "monitor" && <Monitor hostId={hid} />}
        {tab === "vms" && <VmTable query={`?host=${hid}`} showHost={false} />}
        {tab === "datastores" && <DatastoreTable query={`?host=${hid}`} />}
        {tab === "networks" && <NetworkTable query={`?host=${hid}`} />}
        {tab === "updates" && <HostUpdates h={h} reload={reload} />}
        {dlg === "maint" && <Confirm title="Enter maintenance mode" confirmLabel="Enter maintenance mode" onClose={() => setDlg("")}
          message={<><p>No virtual machine or container can be powered on on <b>{h.name}</b> while it is in maintenance mode.</p>
            <p className="small muted">Running VMs and containers keep running: shut them down first, or move VMs to another host (VM &gt; Actions &gt; Migrate).</p></>}
          onConfirm={() => pass("put", "/api/v1/host/maintenance", { enabled: true, shutdown_vms: false }, "Enter maintenance mode requested").then(() => setDlg(""))} />}
        {dlg === "remove" && <Confirm title="Remove host" danger confirmLabel="Remove" onClose={() => setDlg("")}
          message={<><p>Remove <b>{h.name}</b> from the inventory?</p><p className="small muted">The host revokes the console's token. Its virtual machines keep running; add the host again to manage it.</p></>}
          onConfirm={async () => { if (await run(() => api.del(`/api/v1/hosts/${hid}`), "Host removed")) { reloadTree(); nav("/"); } }} />}
        {(dlg === "reboot" || dlg === "poweroff") && <HostPowerDialog h={h} action={dlg} onClose={() => setDlg("")} />}
        {dlg === "connect" && <ConnectDialog h={h} onClose={() => { setDlg(""); reload(); reloadTree(); }} />}
        {dlg === "move" && <MoveDialog h={h} onClose={() => { setDlg(""); reload(); reloadTree(); }} />}
        {busy && null}
      </>}
    </ObjectPage>
  );
}

function HostPowerDialog({ h, action, onClose }: { h: any; action: "reboot" | "poweroff"; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [name, setName] = useState("");
  const { run, busy } = useAction();
  const verb = action === "reboot" ? "Restart" : "Shut down";
  return (
    <Modal title={`${verb} host`} icon="power" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="danger" disabled={busy || name !== h.name || !reason.trim()}
        onClick={() => run(() => api.post(`/api/v1/hosts/${h.id}/api/v1/host/power`, { action, confirm: h.name, reason }), `${verb} requested`).then((r) => r && onClose())}>{verb}</Btn></>}>
      <div className="form">
        <p>{verb} <b>{h.name}</b>? Running virtual machines are shut down by their autostart settings.</p>
        <Field label="Reason (logged on the host)"><input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field label={`Type the host name (${h.name}) to confirm`}><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

function ConnectDialog({ h, onClose }: { h: any; onClose: () => void }) {
  const needCreds = h.status === "auth_failed";
  const newCert = h.status === "thumbprint";
  const [user, setUser] = useState("root");
  const [pw, setPw] = useState("");
  const [cert, setCert] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [creds, setCreds] = useState(needCreds);
  useEffect(() => { if (newCert) api.post(`/api/v1/hosts/${h.id}/certificate`).then(setCert).catch((e) => setErr(e.message)); }, [h.id, newCert]);
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      await api.post(`/api/v1/hosts/${h.id}/connect`, { ...(creds ? { username: user, password: pw } : {}), ...(cert ? { thumbprint: cert.thumbprint } : {}) });
      onClose();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Connect ${h.name}`} icon="host" size="mid" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={busy || (creds && (!user || !pw)) || (newCert && !cert)} onClick={go}>{newCert ? "Trust and connect" : "Connect"}</Btn></>}>
      <div className="form">
        {newCert && <>
          <div className="alert warn"><Icon name="warn" /><div className="grow">The host now presents a different certificate. Trust it only if you replaced or regenerated the certificate on the host.</div></div>
          {cert && <KV rows={[["Old thumbprint", <code className="fingerprint">{h.thumbprint}</code>], ["New thumbprint", <code className="fingerprint">{cert.thumbprint}</code>], ["Subject", cert.subject || "—"]]} />}
        </>}
        {needCreds && <div className="small muted">The host no longer accepts the console's token (it was disconnected on the host, or the lsxmc account was changed). Join it again with an administrator account.</div>}
        {!needCreds && <label className="check"><input type="checkbox" checked={creds} onChange={(e) => setCreds(e.target.checked)} /> Join the host again with an administrator account (new token)</label>}
        {creds && <>
          <Field label="User name"><input value={user} onChange={(e) => setUser(e.target.value)} /></Field>
          <Field label="Password"><input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        </>}
        {err && <div className="alert err"><Icon name="error" /><div className="grow">{err}</div></div>}
      </div>
    </Modal>
  );
}

function MoveDialog({ h, onClose }: { h: any; onClose: () => void }) {
  const { tree } = useInv();
  const [dc, setDc] = useState<number>(h.datacenter_id);
  const { run, busy } = useAction();
  return (
    <Modal title={`Move ${h.name}`} icon="datacenter" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={busy || dc === h.datacenter_id} onClick={() => run(() => api.patch(`/api/v1/hosts/${h.id}`, { datacenter_id: dc }), "Host moved").then(onClose)}>Move</Btn></>}>
      <Field label="Datacenter"><select value={dc} onChange={(e) => setDc(Number(e.target.value))}>{tree?.datacenters.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
    </Modal>
  );
}

function HostUpdates({ h, reload }: { h: any; reload: () => void }) {
  const { can } = useSession();
  const { run, busy } = useAction();
  const u = h.update ?? {};
  const ok = h.status === "connected";
  const hist = useAsync<any[]>(() => ok ? api.get(`/api/v1/hosts/${h.id}/api/v1/host/update/history`) : Promise.resolve([]), [h.id, ok]);
  const rpm = u.rpm_updates?.count ?? 0;
  return (
    <div className="stack">
      <div className="wu-hero" style={{ marginBottom: 8 }}>
        <div className="wu-state">
          <h2>{u.available ? "Updates available" : u.error ? "The last update check failed" : u.checked ? "The host is up to date" : "Not checked yet"}</h2>
          <div className="wu-sub">Installed: LSX-VE {h.version ?? "—"} · last checked {ts(u.checked)}{u.error ? ` — ${u.error}` : ""}{u.reboot_pending ? " · restart required" : ""}</div>
        </div>
        <div className="btn-group">
          <Btn disabled={!ok || busy || !can("hosts.update")} onClick={() => run(() => api.post(`/api/v1/hosts/${h.id}/api/v1/host/update/check`), "Update check finished").then(reload)}>Check for updates</Btn>
          {u.available && <Btn kind="primary" disabled={!ok || busy || !can("hosts.update")} onClick={() => run(() => api.post(`/api/v1/hosts/${h.id}/api/v1/host/update/install`), "Update started on the host (Recent tasks)").then(reload)}>Download and install</Btn>}
        </div>
      </div>
      {u.available && <div className="wu-card"><div className="wu-text">
        {u.lsxve_available && u.latest && <div><b>LSX-VE {u.latest.version}</b> (build {u.latest.build})</div>}
        {rpm > 0 && <div>Rocky Linux updates: {rpm} package(s){u.rpm_updates?.kernel ? `, kernel ${u.rpm_updates.kernel}` : ""}</div>}
        <div className="small muted">Virtual machines and containers keep running; the host's management services restart. A new kernel waits for a restart you start.</div>
      </div></div>}
      <h3 className="sec-h">Update history</h3>
      <DataTable rows={hist.data ?? []} rowKey={(r: any) => `${r.id}:${r.kind}`} empty="No updates installed yet" cols={[
        { key: "t", label: "Update", render: (r: any) => r.title },
        { key: "s", label: "Result", render: (r: any) => <span className={cls("status", r.ok ? "ok" : "error")}>{r.ok ? "Installed" : "Failed"}</span> },
        { key: "d", label: "Details", render: (r: any) => <span className="small muted">{r.ok ? r.detail : r.error}</span> },
        { key: "w", label: "Time", render: (r: any) => ts(r.time) },
      ]} />
    </div>
  );
}

/* ------------------------------------------------------------------ virtual machine */
const POWER: { key: string; label: string; icon: string; when: (s: string) => boolean; msg: string }[] = [
  { key: "start", label: "Power on", icon: "play", when: (s) => s === "shutoff" || s === "crashed", msg: "Power on" },
  { key: "shutdown", label: "Shut down guest OS", icon: "power", when: (s) => s === "running", msg: "Shut down guest OS" },
  { key: "reboot", label: "Restart guest OS", icon: "restart", when: (s) => s === "running", msg: "Restart guest OS" },
  { key: "poweroff", label: "Power off", icon: "stop", when: (s) => s === "running" || s === "paused", msg: "Power off" },
  { key: "reset", label: "Reset", icon: "restart", when: (s) => s === "running", msg: "Reset" },
  { key: "suspend", label: "Suspend", icon: "pause", when: (s) => s === "running", msg: "Suspend" },
  { key: "resume", label: "Resume", icon: "play", when: (s) => s === "paused", msg: "Resume" },
];

export function VmView() {
  const { hid, uuid } = useParams();
  const { version, tree } = useInv();
  const { can } = useSession();
  const nav = useNavigate();
  const { run, busy } = useAction();
  const base = `/api/v1/hosts/${hid}/api/v1/vms/${uuid}`;
  const { data: vm, error, reload } = useAsync<any>(() => api.get(base), [base, version]);
  const [snap, setSnap] = useState(false);
  const [migrate, setMigrate] = useState(false);
  const [ask, setAsk] = useState<string | null>(null);
  const host = tree?.datacenters.flatMap((d) => d.hosts).find((h) => h.id === Number(hid));
  if (error) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>;
  if (!vm) return <Loading />;
  const power = (a: string) => run(() => api.post(`${base}/power/${a}`), `${POWER.find((p) => p.key === a)?.msg}: ${vm.name}`).then(reload);
  const hostUrl = host ? `https://${host.address}/` : "";
  const actions = <>
    <div className="obj-quick">
      <button className="iconbtn" title="Power on" disabled={!can("vm.power") || busy || !POWER[0].when(vm.state)} onClick={() => power("start")}><Icon name="play" size={15} /></button>
      <button className="iconbtn" title="Shut down guest OS" disabled={!can("vm.power") || busy || vm.state !== "running"} onClick={() => setAsk("shutdown")}><Icon name="stop" size={15} /></button>
      <button className="iconbtn" title="Suspend" disabled={!can("vm.power") || busy || vm.state !== "running"} onClick={() => power("suspend")}><Icon name="pause" size={15} /></button>
      <button className="iconbtn" title="Take snapshot" disabled={!can("vm.snapshot")} onClick={() => setSnap(true)}><Icon name="snapshot" size={15} /></button>
    </div>
    <Dropdown label="Actions" icon="more" items={[
      ...POWER.map((p) => ({ label: p.label, icon: p.icon, disabled: !can("vm.power") || !p.when(vm.state), onClick: () => (p.key === "poweroff" || p.key === "reset" || p.key === "shutdown" || p.key === "reboot") ? setAsk(p.key) : power(p.key) })),
      "sep" as const,
      { label: "Take snapshot...", icon: "snapshot", disabled: !can("vm.snapshot"), onClick: () => setSnap(true) },
      { label: "Migrate...", icon: "host", disabled: !can("vm.migrate") || (tree?.datacenters.flatMap((d) => d.hosts).length ?? 0) < 2, onClick: () => setMigrate(true) },
      "sep" as const,
      { label: "Open in the host client", icon: "globe", disabled: !hostUrl, onClick: () => window.open(`${hostUrl}vms/${vm.uuid}`, "_blank", "noopener") },
    ]} />
  </>;
  const hw = vm.hardware ?? {};
  const ips: any[] = vm.guest_ips ?? [];
  return (
    <ObjectPage icon={vmIcon(vm.state, vm.template)} title={vm.name} actions={actions}
      tabs={[["summary", "Summary"], ["snapshots", "Snapshots"], ["datastores", "Datastores"], ["networks", "Networks"]]}>
      {(tab) => <>
        {tab === "summary" && <div className="cards vm-cards">
          <Card title="Guest OS" className="span2">
            <div className="guest">
              <div className={cls("guest-screen", vm.state)}><Icon name={vm.state === "running" ? "vm" : "power"} size={34} style={{ color: vm.state === "running" ? "var(--ok)" : "var(--muted)" }} /></div>
              <div className="grow">
                <KV rows={[["Power status", <VmState state={vm.state} />], ["Guest OS", vm.guest?.os_name || (OS_LABEL[vm.os_type] ?? vm.os_type) + (vm.os_variant ? ` (${vm.os_variant})` : "")],
                  ["Guest agent", vm.guest?.agent === "connected" ? "Running" : vm.guest?.agent ? "Not running" : "Not installed"],
                  ["DNS name", vm.guest?.hostname], ["IP addresses", ips.length ? ips.filter((a) => !a.link_local).map((a) => a.address).join(", ") : "—"],
                  ["Firmware", `${String(hw.firmware ?? vm.firmware ?? "").toUpperCase()}${hw.secure_boot ? ", Secure Boot" : ""}${hw.tpm ? ", vTPM" : ""}`]]} />
                <div className="btn-group" style={{ marginTop: 10 }}>
                  <Btn size="sm" kind="primary" disabled={!hostUrl || vm.state !== "running"} onClick={() => window.open(`${hostUrl}console/${vm.uuid}`, "_blank", "noopener")}>Launch web console</Btn>
                </div>
                <div className="small muted" style={{ marginTop: 4 }}>The console opens on the host ({host?.name}); sign in there.</div>
              </div>
            </div>
          </Card>
          <Card title="Capacity and usage">
            <div className="cu"><div className="cu-h">CPU</div><div className="cu-v"><b>{vm.state === "running" && vm.cpu_pct !== undefined ? `${vm.cpu_pct.toFixed(0)}%` : "0%"}</b> <span className="small muted">of {vm.vcpus} vCPU(s)</span></div></div>
            <div className="cu"><div className="cu-h">Memory</div><div className="cu-v"><b>{vm.mem_used ? bytes(vm.mem_used) : "0 B"}</b> <span className="small muted">of {mib(vm.memory_mib)} allocated</span></div></div>
            <div className="cu"><div className="cu-h">Storage</div><div className="cu-v"><b>{bytes((hw.disks ?? []).reduce((n: number, d: any) => n + (d.allocation ?? 0), 0))}</b> <span className="small muted">used of {bytes((hw.disks ?? []).reduce((n: number, d: any) => n + (d.capacity ?? 0), 0))}</span></div></div>
          </Card>
          <Card title="VM hardware">
            <KV rows={[["CPU", `${vm.vcpus} CPU(s)`], ["Memory", mib(vm.memory_mib)],
              ...(hw.disks ?? []).map((d: any, i: number): [ReactNode, ReactNode] => [`Hard disk ${i + 1}`, `${bytes(d.capacity)} · ${d.datastore ?? "—"}`]),
              ...(hw.nics ?? []).map((n: any, i: number): [ReactNode, ReactNode] => [`Network adapter ${i + 1}`, `${n.network ?? n.bridge ?? "—"} (${n.link === "down" ? "disconnected" : "connected"}) · ${n.mac}`]),
              ["Machine", hw.machine]]} />
          </Card>
          <Card title="Related objects">
            <KV rows={[["Host", host ? <a className="lnk" onClick={() => nav(`/host/${host.id}`)}>{host.name}</a> : "—"],
              ["Networks", [...new Set((hw.nics ?? []).map((n: any) => n.network).filter(Boolean))].join(", ") || "—"],
              ["Storage", [...new Set((hw.disks ?? []).map((d: any) => d.datastore).filter(Boolean))].join(", ") || "—"]]} />
          </Card>
          <Card title="Notes"><div className="small">{vm.description || <span className="muted">No notes</span>}</div></Card>
          <Card title="Snapshots"><div className="small">{(vm.snapshots ?? []).length ? `${vm.snapshots.length} snapshot(s)` : <span className="muted">No snapshot taken</span>}</div></Card>
        </div>}
        {tab === "snapshots" && <Snapshots base={base} vm={vm} reload={reload} />}
        {tab === "datastores" && <DataTable rows={hw.disks ?? []} rowKey={(d: any) => d.target} empty="No disks" cols={[
          { key: "ds", label: "Datastore", render: (d: any) => d.datastore ?? "—" }, { key: "t", label: "Disk", render: (d: any) => d.target },
          { key: "p", label: "File", render: (d: any) => <span className="mono small">{d.path}</span> }, { key: "c", label: "Size", num: true, render: (d: any) => bytes(d.capacity) }]} />}
        {tab === "networks" && <DataTable rows={hw.nics ?? []} rowKey={(n: any) => n.mac} empty="No network adapters" cols={[
          { key: "n", label: "Network", render: (n: any) => n.network ?? n.bridge ?? "—" }, { key: "m", label: "MAC address", render: (n: any) => <span className="mono">{n.mac}</span> },
          { key: "a", label: "Adapter", render: (n: any) => n.model }, { key: "l", label: "Connected", render: (n: any) => n.link === "down" ? "No" : "Yes" }]} />}
        {snap && <SnapshotDialog base={base} onClose={() => { setSnap(false); reload(); }} />}
        {migrate && <MigrateDialog vm={vm} hostId={Number(hid)} onClose={() => setMigrate(false)} />}
        {ask && <Confirm title={POWER.find((p) => p.key === ask)?.label ?? ask} danger={ask === "poweroff" || ask === "reset"} confirmLabel={POWER.find((p) => p.key === ask)?.label}
          message={`${POWER.find((p) => p.key === ask)?.label} ${vm.name}?`} onClose={() => setAsk(null)} onConfirm={() => { setAsk(null); power(ask); }} />}
      </>}
    </ObjectPage>
  );
}

function Snapshots({ base, vm, reload }: { base: string; vm: any; reload: () => void }) {
  const { can } = useSession();
  const { run } = useAction();
  const [ask, setAsk] = useState<{ op: "revert" | "delete"; name: string } | null>(null);
  const rows = vm.snapshots ?? [];
  return <>
    <DataTable rows={rows} rowKey={(s: any) => s.name} empty="No snapshot taken" cols={[
      { key: "n", label: "Name", render: (s: any) => <b>{s.name}</b> }, { key: "d", label: "Description", render: (s: any) => s.description || "—" },
      { key: "c", label: "Created", render: (s: any) => ts(s.created) }, { key: "cur", label: "", render: (s: any) => s.current ? <span className="badge blue">You are here</span> : null },
      { key: "a", label: "", render: (s: any) => can("vm.snapshot") && <span className="btn-group"><Btn size="sm" onClick={() => setAsk({ op: "revert", name: s.name })}>Revert</Btn><Btn size="sm" kind="danger" onClick={() => setAsk({ op: "delete", name: s.name })}>Delete</Btn></span> },
    ]} />
    {ask && <Confirm title={ask.op === "revert" ? "Revert to snapshot" : "Delete snapshot"} danger={ask.op === "delete"} confirmLabel={ask.op === "revert" ? "Revert" : "Delete"}
      message={ask.op === "revert" ? `Revert ${vm.name} to ${ask.name}? The current state is lost unless it has a snapshot.` : `Delete snapshot ${ask.name}?`}
      onClose={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); run(() => a.op === "revert" ? api.post(`${base}/snapshots/${enc(a.name)}/revert`) : api.del(`${base}/snapshots/${enc(a.name)}`), a.op === "revert" ? "Reverted" : "Snapshot deleted").then(reload); }} />}
  </>;
}

/* Migrate (vCenter: Migrate > Change both compute resource and storage). With LSX-VE 1.4.0 on both hosts a running VM
   moves live (memory and disks copied while it runs) and a powered-off VM moves as it is (same UUID, MAC addresses,
   snapshots, UEFI/TPM state); older hosts fall back to an OVA. The plan endpoint says what is possible. */
function MigrateDialog({ vm, hostId, onClose }: { vm: any; hostId: number; onClose: () => void }) {
  const { tree } = useInv();
  const { run, busy } = useAction();
  const hosts = (tree?.datacenters ?? []).flatMap((d) => d.hosts.map((h) => ({ ...h, dc: d.name }))).filter((h) => h.id !== hostId);
  const usable = hosts.filter((h) => h.status === "connected" && !h.maintenance);
  const [target, setTarget] = useState<number>(usable[0]?.id ?? 0);
  const plan = useAsync<any>(() => target ? api.get(`/api/v1/hosts/${hostId}/vms/${vm.uuid}/migrate/plan?target=${target}`) : Promise.resolve(null), [target]);
  const p = plan.data;
  const [mode, setMode] = useState<"live" | "cold">(vm.state === "running" ? "live" : "cold");
  const [datastore, setDatastore] = useState("");
  const [nets, setNets] = useState<string[]>([]);
  const [devs, setDevs] = useState<Record<string, string>>({});
  const [shutdown, setShutdown] = useState(vm.state === "running");
  const [powerOn, setPowerOn] = useState(vm.state === "running");
  const [keep, setKeep] = useState(false);
  const [copyIsos, setCopyIsos] = useState(true);
  const [bw, setBw] = useState(0);
  const dsList: any[] = (p?.target?.datastores ?? []).filter((d: any) => d.file);
  const tNets: string[] = p?.target?.networks ?? [];
  const nics: any[] = p?.nics ?? [];
  const hds: any[] = p?.hostdevs ?? [];
  const tDevs = p?.target?.host_devices ?? { pci: [], usb: [] };
  useEffect(() => {
    if (!p) return;
    if (!dsList.some((d) => d.name === datastore)) {
      const same = dsList.find((d) => d.name === p.disks?.[0]?.datastore);
      setDatastore((same ?? [...dsList].sort((a, b) => (b.available ?? 0) - (a.available ?? 0))[0])?.name ?? "");
    }
    setNets(nics.map((n, i) => tNets.includes(n.source) ? n.source : tNets.includes(nets[i]) ? nets[i] : tNets[0] ?? ""));
    const d: Record<string, string> = {};
    for (const h of hds) {
      const same = h.type === "pci" ? (tDevs.pci ?? []).find((x: any) => x.address === h.address && !(x.used_by ?? []).length) : null;
      d[h.id] = devs[h.id] ?? (same ? `pci:${same.address}` : "");
    }
    setDevs(d);
    if (mode === "live" && (p.blockers?.live ?? []).length && !(p.blockers?.cold ?? []).length) setMode("cold");
  }, [p]); // eslint-disable-line react-hooks/exhaustive-deps
  const blockers: string[] = p ? (p.blockers?.[mode] ?? []) : [];
  const liveBlocked = !p || (p.blockers?.live ?? []).length > 0;
  const need = (p?.disks ?? []).reduce((n: number, d: any) => n + (d.physical ?? d.allocation ?? d.capacity ?? 0), 0);
  const chosen = dsList.find((d) => d.name === datastore);
  const offOk = mode === "live" || vm.state === "shutoff" || (vm.state === "running" && shutdown);
  const multiNet = p && !p.native && new Set(nets).size > 1;
  const missingIsos = (p?.cdroms ?? []).filter((c: any) => c.iso && !(p.target?.isos ?? []).includes(c.iso)).map((c: any) => c.iso);
  const problem = !usable.length ? "No other connected host (out of maintenance mode) is in the inventory."
    : blockers.length ? blockers.join("; ")
    : !offOk ? `${vm.name} is ${vm.state}: power it off, choose to shut it down first, or move it while it runs.`
    : multiNet ? "Different networks per adapter need LSX-VE 1.4.0 on both hosts: choose one network for all." : "";
  const hostdevBody = () => Object.fromEntries(hds.map((h) => {
    const v = devs[h.id];
    if (!v) return [h.id, null];
    if (v.startsWith("pci:")) return [h.id, { type: "pci", address: v.slice(4) }];
    const [, vendor, product] = v.split(":");
    return [h.id, { type: "usb", vendor, product }];
  }));
  const go = () => run(() => api.post(`/api/v1/hosts/${hostId}/vms/${vm.uuid}/migrate`, {
    target_host_id: target, mode, target_datastore: datastore, networks: nets, shutdown: mode === "cold" && shutdown,
    power_on: mode === "cold" && powerOn, keep_source: mode === "cold" && keep, copy_isos: copyIsos,
    bandwidth_mib: bw || 0, hostdevs: mode === "cold" ? hostdevBody() : {},
  }), `Migration of ${vm.name} started (Recent tasks)`).then((r) => r && onClose());
  return (
    <Modal title={`Migrate ${vm.name}`} icon="host" size="mid" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={busy || !p || !!problem || !target || !datastore || nets.some((n) => !n)} onClick={go}>Migrate</Btn></>}>
      <div className="form">
        <Field label="Target host">
          <select value={target} onChange={(e) => setTarget(Number(e.target.value))}>
            {hosts.map((h) => <option key={h.id} value={h.id} disabled={h.status !== "connected" || h.maintenance}>
              {h.name} ({h.dc}){h.status !== "connected" ? " — not connected" : h.maintenance ? " — maintenance mode" : ""}</option>)}
          </select>
        </Field>
        {plan.error && <ErrorBox error={plan.error} onRetry={plan.reload} />}
        {target > 0 && !p && !plan.error && <Loading />}
        {p && <>
          <Field label="Migration type">
            <div>
              <label className="check"><input type="radio" name="mig-mode" checked={mode === "live"} disabled={liveBlocked} onChange={() => setMode("live")} />
                {" "}Live: the VM keeps running (memory and disks are copied, a short pause at the switch-over)</label>
              <label className="check"><input type="radio" name="mig-mode" checked={mode === "cold"} onChange={() => setMode("cold")} />
                {" "}Powered off{p.native ? ": the VM moves as it is, with its snapshots and firmware state" : ": through an OVA (a host runs LSX-VE older than 1.4.0)"}</label>
            </div>
          </Field>
          {liveBlocked && mode === "cold" && (p.blockers?.live ?? []).length > 0 &&
            <div className="small muted">Live migration is not possible: {(p.blockers.live as string[]).join("; ")}.</div>}
          {problem && <div className="alert warn"><Icon name="warn" /><div className="grow">{problem}</div></div>}
          <Field label="Datastore" help={chosen ? `${bytes(chosen.available ?? 0)} free; the VM's disks use about ${bytes(need)}.` : undefined}
            error={chosen && (chosen.available ?? 0) < need ? "Not enough free space on this datastore" : null}>
            <select value={datastore} onChange={(e) => setDatastore(e.target.value)}>
              {dsList.map((d) => <option key={d.name} value={d.name}>{d.name} ({d.type}, {bytes(d.available ?? 0)} free)</option>)}
            </select>
          </Field>
          {nics.map((n, i) => (
            <Field key={i} label={`Network adapter ${i + 1}`} help={`Now on ${n.source ?? "—"}${n.mac ? ` · ${n.mac}` : ""}`}>
              <select value={nets[i] ?? ""} onChange={(e) => setNets(nets.map((x, j) => j === i ? e.target.value : x))}>
                {tNets.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </Field>
          ))}
          {mode === "cold" && hds.map((h) => (
            <Field key={h.id} label={`${h.type === "pci" ? "PCI" : "USB"} device ${h.address ?? h.ids ?? ""}`} help={h.name}>
              <select value={devs[h.id] ?? ""} onChange={(e) => setDevs({ ...devs, [h.id]: e.target.value })}>
                <option value="">Remove from the VM</option>
                {h.type === "pci" && (tDevs.pci ?? []).map((d: any) => <option key={d.address} value={`pci:${d.address}`} disabled={(d.used_by ?? []).length > 0}>
                  {d.address} {d.vendor} {d.product}{(d.used_by ?? []).length ? ` — used by ${d.used_by.join(", ")}` : ""}</option>)}
                {h.type === "usb" && (tDevs.usb ?? []).map((d: any) => <option key={`${d.vendor_id}:${d.product_id}`} value={`usb:${d.vendor_id}:${d.product_id}`}>
                  {d.vendor_id}:{d.product_id} {d.vendor} {d.product}</option>)}
              </select>
            </Field>
          ))}
          {mode === "cold" && vm.state === "running" && <label className="check"><input type="checkbox" checked={shutdown} onChange={(e) => setShutdown(e.target.checked)} /> Shut down the guest OS first</label>}
          {mode === "cold" && <label className="check"><input type="checkbox" checked={powerOn} onChange={(e) => setPowerOn(e.target.checked)} /> Power on the VM on the target host</label>}
          {mode === "cold" && <label className="check"><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep the original VM on the source host (the copy gets a new UUID and MAC addresses)</label>}
          {missingIsos.length > 0 && <label className="check"><input type="checkbox" checked={copyIsos} onChange={(e) => setCopyIsos(e.target.checked)} /> Copy the ISO image {missingIsos.join(", ")} to the target host (otherwise the CD/DVD drive is left empty)</label>}
          {p.native && <Field label="Bandwidth limit" help="MiB/s for copying disks and memory; 0 = no limit.">
            <input type="number" min={0} max={100000} value={bw} onChange={(e) => setBw(Math.max(0, Number(e.target.value) || 0))} />
          </Field>}
          <div className="small muted">
            {mode === "live" ? "The source host copies the disks and memory to the target host through an encrypted tunnel to its HTTPS port; both hosts need a compatible CPU. If anything fails, the VM keeps running on the source host."
              : p.native ? `The VM keeps its UUID and MAC addresses${p.snapshots ? `, its ${p.snapshots} snapshot(s)` : ""} and its UEFI/TPM state; the disk files are copied as they are.`
              : "The moved VM gets a new UUID and new MAC addresses; all adapters connect to one network."}
          </div>
        </>}
      </div>
    </Modal>
  );
}

function SnapshotDialog({ base, onClose }: { base: string; onClose: () => void }) {
  const [name, setName] = useState(`snapshot-${new Date().toISOString().slice(0, 16).replace(/[-:T]/g, "")}`);
  const [desc, setDesc] = useState("");
  const [memory, setMemory] = useState(false);
  const { run, busy } = useAction();
  return (
    <Modal title="Take snapshot" icon="snapshot" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={busy || !name} onClick={() => run(() => api.post(`${base}/snapshots`, { name, description: desc, memory }), "Snapshot requested").then((r) => r && onClose())}>Create</Btn></>}>
      <div className="form">
        <Field label="Name"><input value={name} maxLength={63} onChange={(e) => setName(e.target.value.replace(/[^A-Za-z0-9_.-]/g, "-"))} /></Field>
        <Field label="Description"><textarea value={desc} rows={3} maxLength={500} onChange={(e) => setDesc(e.target.value)} /></Field>
        <label className="check"><input type="checkbox" checked={memory} onChange={(e) => setMemory(e.target.checked)} /> Include the virtual machine's memory</label>
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ container */
export function ContainerView() {
  const { hid, name } = useParams();
  const { version, tree } = useInv();
  const { can } = useSession();
  const { run, busy } = useAction();
  const base = `/api/v1/hosts/${hid}/api/v1/containers/${enc(name ?? "")}`;
  const { data: ct, error, reload } = useAsync<any>(() => api.get(base), [base, version]);
  const host = tree?.datacenters.flatMap((d) => d.hosts).find((h) => h.id === Number(hid));
  if (error) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>;
  if (!ct) return <Loading />;
  const act = (a: string, label: string) => run(() => api.post(`${base}/power/${a}`), `${label}: ${ct.name}`).then(reload);
  return (
    <ObjectPage icon={<Icon name="container" size={22} />} title={ct.name}
      actions={<Dropdown label="Actions" icon="more" disabled={!can("vm.power") || busy} items={[
        { label: "Start", icon: "play", disabled: ct.state === "running", onClick: () => act("start", "Start") },
        { label: "Shut down", icon: "power", disabled: ct.state !== "running", onClick: () => act("shutdown", "Shut down") },
        { label: "Restart", icon: "restart", disabled: ct.state !== "running", onClick: () => act("restart", "Restart") },
        { label: "Stop (force)", icon: "stop", disabled: ct.state === "stopped", onClick: () => act("stop", "Stop") },
      ]} />}
      tabs={[["summary", "Summary"]]}>
      {() => <div className="cards c2">
        <Card title="Container">
          <KV rows={[["State", <VmState state={ct.state} />], ["Host", host?.name], ["IP addresses", (ct.ips ?? []).join(", ") || "—"],
            ["Memory", ct.memory_mib ? mib(ct.memory_mib) : "No limit"], ["CPUs", ct.cpus ?? "—"], ["Distribution", ct.source ?? ct.image ?? "—"]]} />
        </Card>
        <Card title="Notes"><div className="small">{ct.description || <span className="muted">No notes</span>}</div></Card>
      </div>}
    </ObjectPage>
  );
}

/* ------------------------------------------------------------------ datastore / network (by name, per datacenter) */
export function DatastoreView() {
  const { dc, name } = useParams();
  const { data } = useList(`/api/v1/inventory/datastores?datacenter=${dc}`);
  const rows = (data ?? []).filter((d) => d.name === name);
  const cap = rows.reduce((n, d) => Math.max(n, d.capacity ?? 0), 0);
  const used = rows.reduce((n, d) => Math.max(n, d.allocation ?? 0), 0);
  return (
    <ObjectPage icon={<Icon name="storage" size={22} />} title={name} tabs={[["summary", "Summary"], ["hosts", "Hosts"]]}>
      {(tab) => tab === "summary" ? <div className="sum-top">
        <span className="sum-icon"><Icon name="storage" size={56} /></span>
        <KV rows={[["Type", rows[0]?.type ?? "—"], ["Hosts", rows.length], ["Server", rows[0]?.source_host ?? "—"], ["Path", rows[0]?.source_path ?? rows[0]?.path ?? "—"]]} />
        <div className="grow" />
        <div className="capbars"><Bar label="Storage" used={used} total={cap} fmt={tb} /></div>
      </div> : <DataTable rows={rows} rowKey={(r: any) => String(r.host_id)} empty="No hosts" cols={[
        { key: "h", label: "Host", render: (r: any) => r.host_name }, { key: "s", label: "Status", render: (r: any) => <span className={cls("status", r.active ? "ok" : "error")}>{r.active ? "Mounted" : "Inaccessible"}</span> },
        { key: "c", label: "Capacity", num: true, render: (r: any) => tb(r.capacity) }, { key: "f", label: "Free", num: true, render: (r: any) => tb(r.available ?? 0) }]} />}
    </ObjectPage>
  );
}

export function NetworkView() {
  const { dc, name } = useParams();
  const { data } = useList(`/api/v1/inventory/networks?datacenter=${dc}`);
  const vms = useList(`/api/v1/inventory/vms?datacenter=${dc}`);
  const rows = (data ?? []).filter((d) => d.name === name);
  return (
    <ObjectPage icon={<Icon name="network" size={22} />} title={name} tabs={[["hosts", "Hosts"]]}>
      {() => <DataTable rows={rows} rowKey={(r: any) => String(r.host_id)} empty="No hosts" cols={[
        { key: "h", label: "Host", render: (r: any) => r.host_name }, { key: "s", label: "Virtual switch", render: (r: any) => r.vswitch ?? "—" },
        { key: "v", label: "VLAN ID", num: true, render: (r: any) => r.vlan || "—" },
        { key: "n", label: "Virtual machines", num: true, render: (r: any) => (vms.data ?? []).filter((x) => x.host_id === r.host_id).length }]} />}
    </ObjectPage>
  );
}

/* ------------------------------------------------------------------ bottom bar: Recent Tasks / Alarms */
export function BottomPane({ height, open, setOpen, startDrag }: { height: number; open: boolean; setOpen: (o: boolean) => void; startDrag: (e: React.PointerEvent) => void }) {
  const [tab, setTab] = useState<"tasks" | "alarms">("tasks");
  const { version, tree } = useInv();
  const { tasks: liveTasks } = useLive();
  const nav = useNavigate();
  const loc = useLocation();
  const [tick, setTick] = useState(0);
  useEffect(() => { const t = window.setInterval(() => setTick((x) => x + 1), 10000); return () => window.clearInterval(t); }, []);
  const tasks = useAsync<any[]>(() => api.get("/api/v1/inventory/tasks?limit=60"), [version, liveTasks, tick]);
  const alarms = useAsync<any[]>(() => api.get("/api/v1/inventory/alarms"), [version, tick]);
  const hostName = useMemo(() => Object.fromEntries((tree?.datacenters ?? []).flatMap((d) => d.hosts).map((h) => [h.id, h.name])), [tree]);
  const al = alarms.data ?? [];
  const running = (tasks.data ?? []).filter((t) => t.state === "running" || t.state === "queued").length;
  void loc;
  return (
    <div className="tasks-pane">
      <div className="splitter-h" role="separator" aria-orientation="horizontal" aria-label="Resize" onPointerDown={startDrag} />
      <div className="th bottom-tabs">
        <button className="twisty-btn" onClick={() => setOpen(!open)} aria-label={open ? "Collapse" : "Expand"}><Icon name={open ? "down" : "right"} size={12} /></button>
        <button className={cls("bt", tab === "tasks" && "active")} onClick={() => { setTab("tasks"); setOpen(true); }}>Recent Tasks {running > 0 && <span className="badge blue">{running}</span>}</button>
        <button className={cls("bt", tab === "alarms" && "active")} onClick={() => { setTab("alarms"); setOpen(true); }}>Alarms {al.length > 0 && <span className={cls("badge", al.some((a) => a.severity === "critical") ? "red" : "amber")}>{al.length}</span>}</button>
      </div>
      {open && <div className="body" style={{ height }}>
        {tab === "tasks" ? (
          <table className="dt">
            <thead><tr><th>Task name</th><th>Target</th><th>Status</th><th className="tk-opt">Initiator</th><th className="tk-opt">Queued for</th><th className="tk-opt">Start time</th><th className="tk-done">Completion time</th><th className="tk-opt">Server</th></tr></thead>
            <tbody>
              {(tasks.data ?? []).length === 0 && <tr><td className="empty" colSpan={8}>No recent tasks</td></tr>}
              {(tasks.data ?? []).map((t) => (
                <tr key={`${t.host_id}:${t.id}`}>
                  <td>{t.description}</td>
                  <td>{t.host_id && t.target && /^[0-9a-f-]{36}$/.test(t.target) ? <a className="lnk" onClick={() => nav(`/vm/${t.host_id}/${t.target}`)}>{t.target_name}</a> : (t.target_name || "—")}</td>
                  <td>{t.state === "running" ? <span className="row" style={{ gap: 8 }}><span className="progress"><i style={{ width: `${t.progress}%` }} /></span><span className="small muted">{t.progress}%</span></span>
                    : <span title={t.message}><TaskState state={t.state} /> {t.state === "error" && <span className="small muted">{t.message}</span>}</span>}</td>
                  <td className="tk-opt">{t.username}</td>
                  <td className="tk-opt nowrap">{t.started && t.created ? `${Math.max(0, Math.round((t.started - t.created) * 1000))} ms` : "—"}</td>
                  <td className="tk-opt nowrap">{ts(t.started)}</td>
                  <td className="tk-done nowrap">{ts(t.finished)}</td>
                  <td className="tk-opt">{t.host_id ? hostName[t.host_id] ?? t.host_name : tree?.console.name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="dt">
            <thead><tr><th>Object</th><th>Severity</th><th>Alarm name</th><th>Details</th><th>Triggered</th></tr></thead>
            <tbody>
              {al.length === 0 && <tr><td className="empty" colSpan={5}>No triggered alarms</td></tr>}
              {al.map((a) => (
                <tr key={`${a.host_id}:${a.id}`}>
                  <td>{a.host_id ? <a className="lnk" onClick={() => nav(`/host/${a.host_id}`)}>{a.host_name}</a> : tree?.console.name}</td>
                  <td><span className={cls("status", a.severity === "critical" ? "critical" : a.severity === "warning" ? "warning" : "ok")}>{a.severity}</span></td>
                  <td>{a.name}</td><td>{a.message}</td><td className="nowrap">{ts(a.since)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>}
    </div>
  );
}
