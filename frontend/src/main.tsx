import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, setCsrf, useGet } from "./api/client";
import { Field, Lookups } from "./components/ui";
import { Cards } from "./pages/Cards";
import { Dashboard } from "./pages/Dashboard";
import { Imports } from "./pages/Imports";
import { Planning } from "./pages/Planning";
import { Review } from "./pages/Review";
import { Settings } from "./pages/Settings";
import { Transactions } from "./pages/Transactions";
import "./style.css";
import { useRoute } from "./util";

const NAV: [string, string][] = [["dashboard", "Dashboard"], ["transactions", "Transactions"], ["review", "Review"], ["cards", "Card payments"], ["planning", "Planning"], ["imports", "Import"], ["settings", "Settings"]];

function Login({ onDone }: { onDone: () => void }) {
  const [pw, setPw] = useState(""), [err, setErr] = useState("");
  return <main className="login"><form className="card" onSubmit={async (e) => { e.preventDefault(); try { setCsrf((await api("POST", "/login", { password: pw })).csrf); onDone(); } catch (x: any) { setErr(x.message); } }}>
    <h1>Expenses</h1><Field label="Password"><input type="password" autoFocus required autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>{err && <p className="bad" role="alert">{err}</p>}<button className="primary">Log in</button></form></main>;
}

function Shell({ onLogout }: { onLogout: () => void }) {
  const { path, query } = useRoute();
  const accounts = useGet<any[]>("/accounts"), categories = useGet<any[]>("/categories"), alerts = useGet<any[]>("/alerts"), imports = useGet<any[]>("/imports"), review = useGet<any>("/review?limit=1");
  const [msg, setMsg] = useState<{ m: string; bad?: boolean; n: number } | null>(null);
  const toast = useCallback((m: string, bad?: boolean) => setMsg({ m, bad, n: Date.now() }), []);
  useEffect(() => { if (msg) { const t = setTimeout(() => setMsg(null), msg.bad ? 8000 : 3000); return () => clearTimeout(t); } }, [msg]);
  useEffect(() => { alerts.reload(); review.reload(); }, [path]);
  const reload = () => { accounts.reload(); categories.reload(); imports.reload(); review.reload(); };
  const badge: Record<string, number> = { review: review.data?.total ?? 0, planning: alerts.data?.length ?? 0, imports: imports.data?.filter((i) => i.status.startsWith("needs")).length ?? 0 };
  const title = NAV.find(([k]) => k === path)?.[1] ?? "Not found";
  useEffect(() => { document.title = `${title} · Expenses`; }, [title]);
  if (!accounts.data || !categories.data) return <p className="empty">{accounts.error || categories.error || "Loading…"}</p>;
  return <Lookups.Provider value={{ accounts: accounts.data, categories: categories.data, reload, toast }}>
    <nav><strong>Expenses</strong>{NAV.map(([k, v]) => <a key={k} href={`#/${k}`} aria-current={path === k ? "page" : undefined}>{v}{badge[k] ? <span className="count">{badge[k]}</span> : null}</a>)}<span className="grow" /><button className="ghost" onClick={() => api("POST", "/logout").finally(onLogout)}>Log out</button></nav>
    <main><h1>{title}</h1>{path === "dashboard" ? <Dashboard /> : path === "transactions" ? <Transactions query={query} /> : path === "review" ? <Review onChange={review.reload} /> : path === "cards" ? <Cards query={query} /> : path === "planning" ? <Planning /> : path === "imports" ? <Imports /> : path === "settings" ? <Settings /> : <p><a href="#/dashboard">Go to the dashboard</a></p>}</main>
    <div className={"toast" + (msg ? " show" : "") + (msg?.bad ? " bad" : "")} role="status" popover="manual" ref={(el) => { if (el) { if (msg) { el.hidePopover(); el.showPopover(); } else el.hidePopover(); } }}>{msg?.m}</div>
  </Lookups.Provider>;
}

function App() {
  const [state, set] = useState<"wait" | "in" | "out">("wait");
  useEffect(() => {
    api("GET", "/session").then((s) => { setCsrf(s.csrf); set("in"); }).catch(() => set("out"));
    const f = () => set("out");
    addEventListener("logged-out", f);
    return () => removeEventListener("logged-out", f);
  }, []);
  return state === "wait" ? null : state === "in" ? <Shell onLogout={() => set("out")} /> : <Login onDone={() => set("in")} />;
}
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
