import { useEffect, useState } from "react";
import { api, qs, Txn, useGet } from "../api/client";
import { SOURCES, TxnEditor } from "../components/TxnEditor";
import { AccountSelect, Badge, CategorySelect, Confirm, Empty, State, useLookups } from "../components/ui";
import { day, go, inr } from "../util";

const KIND_LABEL: Record<string, string> = { card_payment: "Card payment", self: "Own transfer", cash_withdrawal: "Cash withdrawal", emi_conversion: "EMI conversion", emi_principal: "EMI principal" };

export function Transactions({ query }: { query: Record<string, string> }) {
  const { acc, cat, run, categories } = useLookups();
  const page = +(query.page ?? 1);
  const list = useGet<{ items: Txn[]; total: number; debit_paise: number; credit_paise: number }>("/transactions" + qs({ ...query, per_page: 50, page }));
  const tags = useGet<any[]>("/tags");
  const [edit, setEdit] = useState<Txn | "new" | null>(null);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [text, setText] = useState(query.q ?? "");
  const [tag, setTag] = useState("");
  const key = JSON.stringify(query);
  useEffect(() => { setSel(new Set()); setText(query.q ?? ""); }, [key]);
  const f = (k: string, v: string) => go("transactions", { ...query, page: "", [k]: v });
  const bulk = async (body: object, msg: string) => { if (await run(() => api("PATCH", "/transactions/bulk", { ids: [...sel], ...body }), msg)) { setSel(new Set()); list.reload(); tags.reload(); } };
  const items = list.data?.items ?? [], pages = Math.ceil((list.data?.total ?? 0) / 50);
  const setCat = (t: Txn, category_id: number | null) => run(() => api("PATCH", `/transactions/${t.id}`, { version: t.version, category_id }), "Saved").then(() => list.reload());
  const { page: _p, sort: _s, ...only } = query;

  return <>
    <div className="filters">
      <form onSubmit={(e) => { e.preventDefault(); f("q", text); }}><input type="search" placeholder="Search merchant, note, reference" value={text} onChange={(e) => { setText(e.target.value); if (!e.target.value) f("q", ""); }} /></form>
      <input type="date" aria-label="From" value={query.start ?? ""} onChange={(e) => f("start", e.target.value)} />
      <input type="date" aria-label="To" value={query.end ?? ""} onChange={(e) => f("end", e.target.value)} />
      <AccountSelect value={query.account_id} all="All accounts" onChange={(v) => f("account_id", v)} />
      <select aria-label="Category" value={query.category_id ?? ""} onChange={(e) => f("category_id", e.target.value)}><option value="">All categories</option><option value="0">Uncategorized</option>{categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
      <select aria-label="Type" value={query.kind ?? ""} onChange={(e) => f("kind", e.target.value)}><option value="">All types</option>{["expense", "income", "transfer", "refund", "investment"].map((k) => <option key={k}>{k}</option>)}</select>
      {!!tags.data?.length && <select aria-label="Tag" value={query.tag_id ?? ""} onChange={(e) => f("tag_id", e.target.value)}><option value="">All tags</option>{tags.data.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>}
      <label className="check"><input type="checkbox" checked={query.needs_review === "true"} onChange={(e) => f("needs_review", e.target.checked ? "true" : "")} />Low confidence</label>
      <label className="check"><input type="checkbox" checked={query.deleted === "true"} onChange={(e) => f("deleted", e.target.checked ? "true" : "")} />Deleted</label>
      {Object.keys(only).length > 0 && <button className="link" onClick={() => go("transactions")}>Clear filters</button>}
      <span className="grow" /><a className="button" href={"/api/v1/export.csv" + qs(only)} download>Export CSV</a><button className="primary" onClick={() => setEdit("new")}>Add transaction</button>
    </div>
    {sel.size > 0 && <div className="bulk"><b>{sel.size} selected</b>
      <CategorySelect value="" none="Set category…" label="Set category" onChange={(v) => v && bulk({ set: { category_id: v } }, "Category set")} />
      <form className="row" onSubmit={(e) => { e.preventDefault(); if (tag.trim()) bulk({ add_tags: [tag.trim()] }, "Tag added").then(() => setTag("")); }}><input placeholder="Add tag" aria-label="Add tag" list="tags" value={tag} onChange={(e) => setTag(e.target.value)} /><button>Add</button></form>
      <datalist id="tags">{tags.data?.map((t) => <option key={t.id}>{t.name}</option>)}</datalist>
      <Confirm label="Delete" className="danger-text" question={`Delete ${sel.size} transactions? You can restore them later.`} onYes={async () => { if (await run(() => api("POST", "/transactions/bulk-delete", { ids: [...sel] }), "Deleted")) { setSel(new Set()); list.reload(); } }} />
      <button className="link" onClick={() => setSel(new Set())}>Cancel</button></div>}
    <section className="card flush"><State q={list}>{items.length ? <div className={"scroll" + (list.loading ? " dim" : "")}><table className="txns">
      <thead><tr><th><input type="checkbox" aria-label="Select all on this page" checked={items.length > 0 && items.every((t) => sel.has(t.id))} onChange={(e) => setSel(new Set(e.target.checked ? items.map((t) => t.id) : []))} /></th>
        <th>Date</th><th>Merchant</th><th>Category</th><th className="num">Confidence</th><th>Account</th><th className="num">Amount</th></tr></thead>
      <tbody>{items.map((t) => <tr key={t.id}>
        <td><input type="checkbox" aria-label={`Select ${t.merchant}`} checked={sel.has(t.id)} onChange={(e) => { const s = new Set(sel); e.target.checked ? s.add(t.id) : s.delete(t.id); setSel(s); }} /></td>
        <td className="nowrap">{day(t.date)}</td>
        <td><button className="cell" onClick={() => !t.deleted && setEdit(t)}><b>{t.merchant || t.narration || "No description"}</b><small>{t.narration}</small></button>
          <span className="row">{t.provisional && <Badge>From SMS</Badge>}{t.tag_details.map((x) => <span key={x.name} title={x.confidence < 1 ? `Added from ${SOURCES[x.source]}` : undefined}><Badge>{x.name}{x.confidence < 1 && ` ${Math.round(x.confidence * 100)}%`}</Badge></span>)}{t.notes && <Badge>Note</Badge>}</span></td>
        <td>{t.deleted ? <button onClick={() => run(() => api("POST", `/transactions/${t.id}/restore`), "Restored").then(() => list.reload())}>Restore</button>
          : t.kind === "transfer" ? (t.transfer_type === "card_payment" ? <a href={`#/cards?txn=${t.id}`}>Card payment: see what it paid for</a> : <span className="sub">{KIND_LABEL[t.transfer_type] ?? "Transfer"}</span>)
          : t.splits.length ? <button className="link" onClick={() => setEdit(t)}>{t.splits.map((s) => cat(s.category_id)).join(", ")}</button>
          : <span className="row nowrap"><CategorySelect value={t.category_id} kind={t.kind} onChange={(v) => setCat(t, v)} />
            {t.needs_review && t.category_id && <button className="link" onClick={() => run(() => api("POST", `/transactions/${t.id}/confirm-category`), "Confirmed").then(() => list.reload())}>Confirm</button>}</span>}</td>
        <td className="num nowrap" title={SOURCES[t.category_source] ? `Set by ${SOURCES[t.category_source]}` : undefined}>{t.confidence == null ? "–" : t.needs_review ? <Badge tone="warn">! {Math.round(t.confidence * 100)}%</Badge> : `${Math.round(t.confidence * 100)}%`}</td>
        <td className="nowrap sub">{acc(t.account_id)}</td>
        <td className={"num nowrap" + (t.direction === "credit" ? " in" : "")}>{t.direction === "credit" ? "+" : ""}{inr(t.amount_paise, true)}</td></tr>)}</tbody></table></div>
      : <Empty>No transactions match. {Object.keys(only).length ? <button className="link" onClick={() => go("transactions")}>Clear filters</button> : <a href="#/imports">Import a statement</a>}</Empty>}</State>
      {!!list.data?.total && <footer className="pager"><span>{list.data.total.toLocaleString("en-IN")} transactions · {inr(list.data.debit_paise)} out · {inr(list.data.credit_paise)} in</span><span className="grow" />
        <button disabled={page <= 1} onClick={() => go("transactions", { ...query, page: page - 1 })}>Previous</button><span>Page {page} of {pages}</span><button disabled={page >= pages} onClick={() => go("transactions", { ...query, page: page + 1 })}>Next</button></footer>}
    </section>
    {edit && <TxnEditor txn={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} onSaved={() => { list.reload(); tags.reload(); }} />}
  </>;
}
