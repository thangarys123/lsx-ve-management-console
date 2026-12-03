// SPDX-License-Identifier: GPL-2.0-only
import { useState } from "react";
import { api, setCsrf } from "../api";
import { Icon, Logo } from "../icons";

const DOCS_URL = "https://lsxve.foghost-liberec.eu/docs/management-console.html";

/* Decorative right-hand panel: translucent bands crossing at ±45°, so overlaps weave a plaid. */
type Band = [offset: number, width: number, color: string, opacity: number];
const RISING: Band[] = [
  [-620, 120, "#3d8bfd", 0.30], [-430, 70, "#56b4f9", 0.22], [-260, 170, "#2fc5b0", 0.16], [-20, 90, "#3d8bfd", 0.34],
  [120, 140, "#56b4f9", 0.18], [330, 60, "#2a6fdb", 0.40], [470, 150, "#2fc5b0", 0.14], [690, 100, "#3d8bfd", 0.26],
];
const FALLING: Band[] = [
  [-600, 150, "#56b4f9", 0.18], [-380, 90, "#3d8bfd", 0.30], [-210, 60, "#2fc5b0", 0.22], [-80, 180, "#2a6fdb", 0.26],
  [170, 80, "#56b4f9", 0.24], [300, 130, "#3d8bfd", 0.20], [520, 70, "#2fc5b0", 0.18], [640, 160, "#56b4f9", 0.14],
];
function Weave() {
  const bands = (list: Band[], angle: number) => (
    <g transform={`rotate(${angle} 500 400)`}>
      {list.map(([x, w, c, o], i) => <rect key={i} x={500 + x} y={-600} width={w} height={2000} fill={c} fillOpacity={o} />)}
    </g>
  );
  return (
    <svg className="sso-art" viewBox="0 0 1000 800" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <rect width="1000" height="800" fill="#0c1729" />
      {bands(RISING, 45)}
      {bands(FALLING, -45)}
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
          <input aria-label="User name" placeholder="user name or user@domain" type="text" autoFocus autoComplete="username"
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
