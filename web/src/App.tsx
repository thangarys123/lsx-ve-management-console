// SPDX-License-Identifier: GPL-2.0-only
import { useCallback, useEffect, useMemo, useState } from "react";
import { Route, Routes, useNavigate } from "react-router-dom";
import { AlarmBadge, useHostState } from "./pages/HostAdmin";
import { api, setCsrf, setUnauthorizedHandler } from "./api";
import { Icon, Logo } from "./icons";
import { live, useLive, useLiveEvent } from "./live";
import { Session, SessionCtx, User, useSession } from "./session";
import { Btn, Dropdown, Field, Modal, useToast } from "./ui";
import { Login } from "./pages/Login";
import { HostManage } from "./pages/HostManage";
import { BottomPane, ConsoleView, ContainerView, DatacenterView, DatastoreView, HostView, InvCtx, InventoryNav, NetworkView, useTree, VmView } from "./pages/Inventory";

export function App() {
  const [state, setState] = useState<"loading" | "anon" | "auth">("loading");
  const [sess, setSess] = useState<{ user: User; csrf: string; version: string; build: string; idle_timeout: number } | null>(null);
  const [hostname, setHostname] = useState("");
  const nav = useNavigate();

  const loadSession = useCallback(async () => {
    try {
      const s = await api.get("/api/v1/auth/session");
      setCsrf(s.csrf);
      setSess(s);
      setState("auth");
    } catch {
      setState("anon");
    }
  }, []);

  useEffect(() => {
    api.get("/api/v1/public/info").then((i) => setHostname(i.hostname)).catch(() => {});
    setUnauthorizedHandler(() => {
      live.stop();
      setSess(null);
      setState("anon");
    });
    loadSession();
  }, [loadSession]);

  const logout = useCallback(async () => {
    try {
      await api.post("/api/v1/auth/logout");
    } catch {
      /* already gone */
    }
    live.stop();
    setSess(null);
    setState("anon");
    nav("/");
  }, [nav]);

  const session: Session | null = useMemo(() => sess && {
    ...sess,
    hostname,
    logout,
    can: (p: string) => sess.user.permissions.includes(p),
  }, [sess, hostname, logout]);

  if (state === "loading") return <div className="login-bg" />;
  if (state === "anon" || !session) return <Login hostname={hostname} onLogin={loadSession} />;
  if (session.user.must_change_password)
    return <SessionCtx.Provider value={session}><ForcedPassword onDone={loadSession} /></SessionCtx.Provider>;
  return (
    <SessionCtx.Provider value={session}>
      <Shell />
    </SessionCtx.Provider>
  );
}

function useIdleLogout(seconds: number, logout: () => void) {
  useEffect(() => {
    let last = Date.now();
    const bump = () => (last = Date.now());
    const evs = ["mousemove", "keydown", "mousedown", "wheel", "touchstart"];
    evs.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const t = setInterval(() => {
      if (Date.now() - last > seconds * 1000) logout();
    }, 15000);
    return () => {
      clearInterval(t);
      evs.forEach((e) => window.removeEventListener(e, bump));
    };
  }, [seconds, logout]);
}

function Shell() {
  const { user, logout, can, version, build, idle_timeout } = useSession();
  const update = useUpdateStatus(can("host.view"));
  const { connected } = useLive();
  const inv = useTree();
  const [navW, setNavW] = useState(() => stored("lsxmc.navWidth", NAV_DEFAULT, NAV_MIN, NAV_MAX));
  const startNavDrag = (e: React.PointerEvent) => dragSize(e, "x", navW, NAV_MIN, NAV_MAX, (w) => {
    setNavW(w); save("lsxmc.navWidth", w);
  });
  const [pw, setPw] = useState(false);
  const toast = useToast();
  const navigate = useNavigate();
  const { alarms } = useHostState();
  useIdleLogout(idle_timeout, logout);

  useEffect(() => {
    live.start();
    api.get("/api/v1/tasks?limit=50").then((t) => live.seed([], t)).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useLiveEvent((type, data) => {
    if (type === "task" && (data.state === "success" || data.state === "error") && data.username === user.username) {
      toast({ kind: data.state === "success" ? "success" : "error", title: data.description, detail: data.message });
    }
  }, [user.username]);

  const [open, setOpenRaw] = useState(() => { try { return localStorage.getItem("lsxmc.tasksOpen") !== "0"; } catch { return true; } });
  const setOpen = (o: boolean) => { setOpenRaw(o); save("lsxmc.tasksOpen", o ? "1" : "0"); };
  const [h, setH] = useState(() => stored("lsxmc.tasksHeight", TASKS_DEFAULT, TASKS_MIN, 2000));
  const maxH = () => Math.max(TASKS_MIN, Math.round(window.innerHeight * 0.7));
  const startDrag = (e: React.PointerEvent) => dragSize(e, "y", open ? h : 0, TASKS_MIN, maxH(),
    (n) => { if (!open) setOpen(true); setH(n); save("lsxmc.tasksHeight", n); }, () => setOpen(false));

  return (
    <InvCtx.Provider value={inv}>
    <div className="shell" style={{ "--nav-w": `${navW}px` } as React.CSSProperties}>
      <header className="topbar">
        <div className="brand">
          <Logo />
          <span className="name">LSX-VE</span>
          <span className="sub">Management Console</span>
        </div>
        <div className="spacer" />
        <AlarmBadge alarms={alarms} onClick={() => navigate("/admin?tab=alarms")} />
        {!connected && <div className="host-chip" title="Live updates disconnected — reconnecting">
          <span className="conn-dot off" /> <span className="tb-word">Reconnecting</span>
        </div>}
        <div className="host-chip edition-chip" title="This is a public development test build, not a stable release">Public Development Test Build</div>
        <div className="host-chip version-chip" title={`LSX-MC ${version}, build ${build}`}>
          <span>LSX-MC <b>{version}</b></span>
          <span className="muted mono tb-build">build {build}</span>
        </div>
        {update?.available && update.latest && (
          <button className="update-chip" title={`LSX-MC ${update.latest.version} (build ${update.latest.build}) is available`}
            onClick={() => navigate("/?tab=updates")}>
            <Icon name="refresh" size={13} /> <span className="tb-word">Update {update.latest.version}</span>
          </button>
        )}
        <Dropdown align="right" label={<><Icon name="user" size={14} /> <span className="tb-ellipsis tb-user">{user.username}</span> <span className="muted small tb-role">({user.role})</span></>}
          items={[
            { label: "Administration", icon: "manage", onClick: () => navigate("/admin"), disabled: !can("host.view") },
            { label: "Change password", icon: "key", onClick: () => setPw(true) },
            "sep",
            { label: `${user.username} (${user.role})`, icon: "user", onClick: () => {}, disabled: true },
            { label: `LSX-MC ${version} (build ${build})`, icon: "info", onClick: () => {}, disabled: true },
            { label: "Log out", icon: "logout", onClick: logout },
          ]} />
      </header>
      <InventoryNav />
      <div className="splitter-v" role="separator" aria-orientation="vertical" aria-label="Resize the Navigator"
        title="Drag to resize the Navigator, double-click to reset" onPointerDown={startNavDrag}
        onDoubleClick={() => { setNavW(NAV_DEFAULT); save("lsxmc.navWidth", NAV_DEFAULT); }} />
      <main className="main">
        <Routes>
          <Route path="/" element={<ConsoleView />} />
          <Route path="/dc/:id" element={<DatacenterView />} />
          <Route path="/host/:id" element={<HostView />} />
          <Route path="/vm/:hid/:uuid" element={<VmView />} />
          <Route path="/ct/:hid/:name" element={<ContainerView />} />
          <Route path="/datastore/:dc/:name" element={<DatastoreView />} />
          <Route path="/network/:dc/:name" element={<NetworkView />} />
          <Route path="/admin" element={<HostManage />} />
          <Route path="*" element={<div className="page"><div className="empty-state"><h3>Page not found</h3></div></div>} />
        </Routes>
      </main>
      <BottomPane height={Math.min(h, maxH())} open={open} setOpen={setOpen} startDrag={startDrag} />
      {pw && <ChangePassword onClose={() => setPw(false)} />}
    </div>
    </InvCtx.Provider>
  );
}

/* ---- resizable Navigator and Recent tasks (sizes are kept per browser) ---- */
const NAV_DEFAULT = 248, NAV_MIN = 160, NAV_MAX = 560;
const TASKS_DEFAULT = 190, TASKS_MIN = 60, TASKS_COLLAPSE = 36;

function stored(key: string, def: number, min: number, max: number): number {
  try {
    const n = Number(localStorage.getItem(key));
    return Number.isFinite(n) && n > 0 ? Math.min(max, Math.max(min, n)) : def;
  } catch { return def; }
}
function save(key: string, v: number | string) {
  try { localStorage.setItem(key, String(v)); } catch { /* private mode: not kept */ }
}

/** Drag the edge of a panel. axis "x": size grows to the right; "y": size grows upwards. */
function dragSize(e: React.PointerEvent, axis: "x" | "y", start: number, min: number, max: number,
                  onSize: (n: number) => void, onBelowMin?: () => void) {
  if (e.button !== 0) return;
  e.preventDefault();
  const el = e.currentTarget as HTMLElement;
  el.setPointerCapture(e.pointerId);
  const origin = axis === "x" ? e.clientX : e.clientY;
  document.body.classList.add(axis === "x" ? "resizing-x" : "resizing-y");
  const move = (ev: PointerEvent) => {
    const d = axis === "x" ? ev.clientX - origin : origin - ev.clientY;
    const raw = start + d;
    if (onBelowMin && raw < TASKS_COLLAPSE) { onBelowMin(); return; }
    onSize(Math.round(Math.min(max, Math.max(min, raw))));
  };
  const up = () => {
    el.removeEventListener("pointermove", move);
    el.removeEventListener("pointerup", up);
    el.removeEventListener("pointercancel", up);
    document.body.classList.remove("resizing-x", "resizing-y");
  };
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);
}

/* ---- update check: shows "Update x.y.z" next to the version when the host reports a newer release ---- */
export interface UpdateStatus {
  version: string; build: string; enabled: boolean; checked: number | null; available: boolean;
  /** "beta" also offers the versions published for testing; unset: a release without update channels */
  channel?: "release" | "beta"; channel_selectable?: boolean; beta_installed?: boolean;
  latest: { version: string; build: string; channel?: "release" | "beta"; released?: string | null; url?: string | null; notes?: string | null;
            package?: { url: string; sha256: string; size: number; file: string } | null } | null;
  error: string | null; message?: string; source?: string | null; installable?: boolean; repo?: string;
  schedule?: string; next_check?: number | null; reboot_pending?: boolean; reboot_reasons?: string[]; hostname?: string;
  lsxmc_available?: boolean;
  changes?: { version: string; build?: string | null; text: string }[];
  current_notes?: { version: string; build?: string | null; text: string } | null;
  rpm_updates?: { count: number; updates?: number; missing?: string[]; kernel: string | null; error?: string | null;
                  pending: { name: string; arch: string; evr: string; installed: string }[] };
  last_install?: { version: string; build: string; previous: string; previous_build: string; installed: number;
                  reboot_required?: boolean; reboot_reasons?: string[] } | null;
  last_failed?: { time: number; error: string; title: string } | null;
}
function useUpdateStatus(allowed: boolean): UpdateStatus | null {
  const [st, setSt] = useState<UpdateStatus | null>(null);
  useEffect(() => {
    if (!allowed) return;
    const load = () => api.get<UpdateStatus>("/api/v1/host/update").then(setSt).catch(() => {});
    load();
    const t = window.setInterval(load, 30 * 60 * 1000);
    return () => window.clearInterval(t);
  }, [allowed]);
  return st;
}

export function ChangePassword({ onClose, forced }: { onClose: () => void; forced?: boolean }) {
  const [cur, setCur] = useState("");
  const [n1, setN1] = useState("");
  const [n2, setN2] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const submit = async () => {
    if (n1 !== n2) return setErr("The new passwords do not match");
    setBusy(true);
    try {
      await api.post("/api/v1/auth/password", { current_password: cur, new_password: n1 });
      toast({ kind: "success", title: "Password changed" });
      onClose();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={forced ? "Password change required" : "Change password"} icon="key" onClose={forced ? () => {} : onClose}
      footer={<>{!forced && <Btn onClick={onClose}>Cancel</Btn>}<Btn kind="primary" disabled={busy || !cur || !n1} onClick={submit}>Change password</Btn></>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        {forced && <div className="alert warn"><Icon name="warn" /><div>You must choose a new password before continuing.</div></div>}
        <Field label="Current password"><input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
        <Field label="New password" help="At least 8 characters with 3 of: lowercase, uppercase, digit, symbol.">
          <input type="password" autoComplete="new-password" value={n1} onChange={(e) => setN1(e.target.value)} />
        </Field>
        <Field label="Confirm new password" error={err}><input type="password" autoComplete="new-password" value={n2} onChange={(e) => setN2(e.target.value)} /></Field>
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}

function ForcedPassword({ onDone }: { onDone: () => void }) {
  return <div className="login-bg"><ChangePassword forced onClose={onDone} /></div>;
}

