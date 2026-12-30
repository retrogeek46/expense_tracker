import { createContext, ReactNode, useContext, useEffect, useRef, useState } from "react";
import { Account, Category } from "../api/client";

export const Lookups = createContext<{ accounts: Account[]; categories: Category[]; reload: () => void; toast: (m: string, bad?: boolean) => void }>(null!);
export function useLookups() {
  const l = useContext(Lookups);
  const cat = (id: number | null) => l.categories.find((c) => c.id === id)?.name ?? "Uncategorized";
  const acc = (id: number | null) => l.accounts.find((a) => a.id === id)?.name ?? "–";
  /** Run an action, show its error, and report whether it worked. */
  const run = async (f: () => Promise<unknown>, ok?: string) => {
    try { await f(); if (ok) l.toast(ok); return true; } catch (e: any) { l.toast(e.message, true); return false; }
  };
  return { ...l, cat, acc, run };
}

export function Card({ title, sub, actions, children, className = "" }: { title?: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={"card " + className}>
    {(title || actions) && <header><div><h2>{title}</h2>{sub && <p className="sub">{sub}</p>}</div>{actions && <div className="row">{actions}</div>}</header>}
    {children}
  </section>;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} className={wide ? "wide" : ""} onCancel={(e) => { e.preventDefault(); onClose(); }}
    onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}>
    <div className="dialog-body"><header><h2>{title}</h2><button className="ghost" onClick={onClose} aria-label="Close">✕</button></header>{children}</div>
  </dialog>;
}

export const Field = ({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) =>
  <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>;

export const Empty = ({ children }: { children: ReactNode }) => <p className="empty">{children}</p>;
export const Badge = ({ tone = "", children }: { tone?: string; children: ReactNode }) => <span className={"badge " + tone}>{children}</span>;

export function State({ q, children }: { q: { data: any; error: string; loading: boolean; reload: () => void }; children: ReactNode }) {
  if (q.error && !q.data) return <div className="empty">{q.error} <button onClick={q.reload}>Try again</button></div>;
  if (!q.data) return <p className="empty">Loading…</p>;
  return <>{children}</>;
}

export function AccountSelect({ value, onChange, all, types, required }: { value: any; onChange: (v: string) => void; all?: string; types?: string[]; required?: boolean }) {
  const { accounts } = useLookups();
  return <select aria-label="Account" value={value ?? ""} required={required} onChange={(e) => onChange(e.target.value)}>
    <option value="">{all ?? "Choose an account"}</option>
    {accounts.filter((a) => (!a.archived || a.id === +value) && (!types || types.includes(a.type))).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
  </select>;
}

export function CategorySelect({ value, onChange, kind, none = "Uncategorized", label = "Category" }: { value: number | null | string; onChange: (v: number | null) => void; kind?: string; none?: string; label?: string }) {
  const { categories } = useLookups();
  const types = !kind ? ["expense", "income", "investment"] : kind === "income" ? ["income"] : kind === "investment" ? ["investment"] : ["expense"];
  return <select aria-label={label} value={value ?? ""} onChange={(e) => onChange(e.target.value ? +e.target.value : null)}>
    <option value="">{none}</option>
    {types.map((t) => {
      const opts = categories.filter((c) => c.type === t).map((c) => <option key={c.id} value={c.id}>{c.parent_id ? "– " : ""}{c.name}</option>);
      return types.length > 1 ? <optgroup key={t} label={t[0].toUpperCase() + t.slice(1)}>{opts}</optgroup> : opts;
    })}
  </select>;
}

/** Asks before doing something that is awkward to undo. */
export function Confirm({ label, question, onYes, className = "" }: { label: string; question: string; onYes: () => void; className?: string }) {
  const [open, setOpen] = useState(false);
  return <><button className={className} onClick={() => setOpen(true)}>{label}</button>
    {open && <Modal title={label} onClose={() => setOpen(false)}><p>{question}</p>
      <footer><button onClick={() => setOpen(false)}>Cancel</button><button className="danger" onClick={() => { setOpen(false); onYes(); }}>{label}</button></footer></Modal>}</>;
}

/** Ranked bars in one hue: categories are compared by length, so colour carries no meaning. */
export function Bars({ rows, onPick, format }: { rows: { key: string | number; name: string; value: number; note?: string }[]; onPick?: (k: any) => void; format: (n: number) => string }) {
  const max = Math.max(...rows.map((r) => r.value), 1), total = rows.reduce((a, r) => a + Math.max(r.value, 0), 0) || 1;
  return <ul className="bars">{rows.map((r) => {
    const share = Math.round((100 * r.value) / total);
    const inner = <><span className="name">{r.name}</span><span className="track"><i style={{ width: `${Math.max(0, (100 * r.value) / max)}%` }} /></span><span className="num">{format(r.value)}</span></>;
    const tip = `${r.name}: ${format(r.value)}, ${share}%${r.note ? ", " + r.note : ""}`;
    return <li key={r.key} data-tip={tip}>{onPick ? <button className="bar" aria-label={tip} onClick={() => onPick(r.key)}>{inner}</button> : <div className="bar">{inner}</div>}</li>;
  })}</ul>;
}
