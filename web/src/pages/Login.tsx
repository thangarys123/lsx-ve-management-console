// SPDX-License-Identifier: GPL-2.0-only
import { useState } from "react";
import { api, setCsrf } from "../api";
import { Icon, Logo } from "../icons";

const DOCS_URL = "https://lsxve.foghost-liberec.eu/docs/management-console.html";

/* Pointy-top hexagon of radius r around cx, cy. */
const hex = (cx: number, cy: number, r: number) =>
  [0, 1, 2, 3, 4, 5].map((k) => {
    const a = (Math.PI / 3) * k - Math.PI / 2;
    return `${(cx + r * Math.cos(a)).toFixed(1)},${(cy + r * Math.sin(a)).toFixed(1)}`;
  }).join(" ");

/* Decorative right-hand panel: a honeycomb of translucent cells, brighter along a diagonal band, with a few
   larger outlined hexagons on top. */
const R = 56, W = Math.sqrt(3) * R, COLORS = ["#3d8bfd", "#56b4f9", "#2fc5b0", "#2a6fdb"];
const CELLS = (() => {
  const out: { p: string; c: string; o: number }[] = [];
  for (let row = -1; row < 11; row++)
    for (let col = -1; col < 11; col++) {
      const cx = col * W + (row & 1 ? W / 2 : 0), cy = row * 1.5 * R;
      const glow = Math.max(0, 1 - Math.abs(cx - cy * 1.1 - 120) / 620);   // a bright diagonal through the middle
      const h = (row * 11 + col * 17 + row * col * 3 + 40) % 13;              // fixed pseudo-random pick
      if (h === 4 || h === 9) continue;                                       // some cells stay dark
      out.push({ p: hex(cx, cy, R - 3), c: COLORS[h % 4], o: +(0.05 + glow * (h % 3 === 0 ? 0.38 : 0.16)).toFixed(3) });
    }
  return out;
})();
const RINGS: [number, number, number, number][] = [[620, 300, 150, 0.35], [760, 520, 90, 0.28], [380, 560, 110, 0.18], [860, 180, 70, 0.22]];
function Weave() {
  return (
    <svg className="sso-art" viewBox="0 0 1000 800" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <rect width="1000" height="800" fill="#0c1729" />
      {CELLS.map((x, i) => <polygon key={i} points={x.p} fill={x.c} fillOpacity={x.o} />)}
      {RINGS.map(([cx, cy, r, o], i) => <polygon key={`r${i}`} points={hex(cx, cy, r)} fill="none" stroke="#9fd0ff" strokeOpacity={o} strokeWidth="2" />)}
    </svg>
  );
}

export function Login({ hostname, onLogin }: { hostname: string; onLogin: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api.post("/api/v1/auth/login", { username, password });
      setCsrf(r.csrf);
      setPassword("");
      onLogin();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="sso">
      <section className="sso-side">
        <form className="sso-form" onSubmit={submit}>
          <Logo size={34} />
          <h1>LSX-VE <span>Management Console</span></h1>
          <input aria-label="User name" placeholder="User name" type="text" autoFocus autoComplete="username"
            value={username} onChange={(e) => setUsername(e.target.value)} />
          <input aria-label="Password" placeholder="Password" type="password" autoComplete="current-password"
            value={password} onChange={(e) => setPassword(e.target.value)} />
          {error && <div className="sso-err" role="alert"><Icon name="error" size={13} /><span>{error}</span></div>}
          <button className="sso-btn" disabled={busy || !username || !password}>{busy ? "Signing in…" : "Log in"}</button>
          <div className="sso-meta">
            {hostname && <div className="sso-host"><Icon name="host" size={12} style={{ verticalAlign: -2 }} /> {hostname}</div>}
            <div>Public Development Test Build</div>
          </div>
        </form>
      </section>
      <Weave />
      <footer className="sso-foot">
        <a href={DOCS_URL} target="_blank" rel="noopener noreferrer"><Icon name="info" size={13} style={{ verticalAlign: -2 }} /> Open the Management Console documentation</a>
        <span>Sessions expire after inactivity. All actions are audited.</span>
      </footer>
    </div>
  );
}
