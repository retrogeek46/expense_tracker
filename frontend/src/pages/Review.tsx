import { useEffect, useState } from "react";
import { api, Txn, useGet } from "../api/client";
import { SOURCES, TxnEditor } from "../components/TxnEditor";
import { Badge, Card, Empty, State, useLookups } from "../components/ui";
import { day, inr } from "../util";

type Group = { merchant: string; merchant_key: string; direction: string; kind: string; count: number; amount_paise: number; confidence: number;
  category_suggestions: { category_id: number; confidence: number; source: string }[]; tag_suggestions: { name: string; confidence: number }[]; transactions: Txn[] };
const pct = (n: number) => `${Math.round(n * 100)}%`;
const keyOf = (g: Group) => g.transactions[0].id + g.kind;

export function Review({ onChange }: { onChange: () => void }) {
  const q = useGet<{ total: number; groups_total: number; review_below: number; groups: Group[] }>("/review"), tags = useGet<{ id: number; name: string }[]>("/tags");
  const [later, setLater] = useState<Set<string>>(new Set());
  const [edit, setEdit] = useState<Txn | null>(null);
  const reload = () => { q.reload(); tags.reload(); onChange(); };
  const groups = q.data?.groups.filter((g) => !later.has(keyOf(g))) ?? [];
  return <State q={q}>
    <p className="sub">{q.data?.total ? `${q.data.total} transactions in ${q.data.groups_total} groups are uncategorized or less than ${pct(q.data.review_below)} certain. Biggest amounts come first. A single category you choose is remembered for that merchant; mixed ones are asked about each time.` : ""}</p>
    {groups.map((g) => <GroupCard key={keyOf(g)} g={g} allTags={tags.data?.map((t) => t.name) ?? []} onDone={reload} onEdit={setEdit} onLater={() => setLater(new Set(later).add(keyOf(g)))} />)}
    {!groups.length && <Card><Empty>{later.size && q.data?.total ? <>The rest is set aside for later. <button className="link" onClick={() => setLater(new Set())}>Show it again</button></> : "Nothing to review. Everything is categorized with good confidence."}</Empty></Card>}
    {edit && <TxnEditor txn={edit} onClose={() => setEdit(null)} onSaved={reload} />}
  </State>;
}

function GroupCard({ g, allTags, onDone, onEdit, onLater }: { g: Group; allTags: string[]; onDone: () => void; onEdit: (t: Txn) => void; onLater: () => void }) {
  const { categories, cat, run } = useLookups();
  const existing = [...new Set(g.transactions.flatMap((t) => t.tags))];
  const [cats, setCats] = useState<number[]>(g.category_suggestions[0]?.confidence >= 0.5 ? [g.category_suggestions[0].category_id] : []);
  const [tags, setTags] = useState<string[]>(existing);
  const [text, setText] = useState(""), [out, setOut] = useState<Set<number>>(new Set()), [busy, setBusy] = useState(false);
  const ids = g.transactions.map((t) => t.id);
  useEffect(() => setOut(new Set()), [ids.join()]);
  const chosen = ids.filter((i) => !out.has(i));
  const type = g.kind === "income" ? "income" : g.kind === "investment" ? "investment" : "expense";
  const suggested = g.category_suggestions.map((s) => s.category_id);
  const flip = <T,>(a: T[], x: T) => (a.includes(x) ? a.filter((y) => y !== x) : [...a, x]);
  const addTag = () => { if (text.trim() && !tags.includes(text.trim())) setTags([...tags, text.trim()]); setText(""); };
  const patch = async (body: object, msg: string) => { setBusy(true); const ok = await run(() => api("PATCH", "/transactions/bulk", { ids: chosen, ...body }), msg); setBusy(false); if (ok) onDone(); };
  const save = () => patch({ set: { category_ids: cats }, add_tags: tags, remove_tags: existing.filter((t) => !tags.includes(t)) }, `${chosen.length} saved`);
  const chip = (id: number, note?: string, title?: string) => <button key={id} aria-pressed={cats.includes(id)} title={title} onClick={() => setCats(flip(cats, id))}>{cats.includes(id) ? "✓ " : ""}{cat(id)}{note && <small> {note}</small>}</button>;
  return <Card title={g.merchant || g.transactions[0].narration || "No description"} sub={`${g.count} transaction${g.count > 1 ? "s" : ""} · ${inr(g.amount_paise)} ${g.direction === "credit" ? "in" : "out"}`}
    actions={<Badge tone="warn">{g.confidence ? `${pct(g.confidence)} sure` : "Uncategorized"}</Badge>}>
    <div className="pick"><span>Category</span><div className="chips">{g.category_suggestions.map((s) => chip(s.category_id, pct(s.confidence), SOURCES[s.source]))}{cats.filter((c) => !suggested.includes(c)).map((c) => chip(c))}
      <select aria-label="Add category" value="" onChange={(e) => e.target.value && setCats(flip(cats, +e.target.value))}><option value="">{cats.length ? "Add another…" : "Choose…"}</option>{categories.filter((c) => c.type === type && !cats.includes(c.id)).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
      {cats.length > 1 && <span className="sub">Each amount is divided evenly between {cats.length} categories</span>}</div></div>
    <div className="pick"><span>Tags</span><div className="chips">{[...new Set([...tags, ...g.tag_suggestions.map((t) => t.name)])].map((t) => { const s = g.tag_suggestions.find((x) => x.name === t); return <button key={t} aria-pressed={tags.includes(t)} onClick={() => setTags(flip(tags, t))}>{tags.includes(t) ? "✓ " : ""}{t}{s && <small> {pct(s.confidence)}</small>}</button>; })}
      <form className="row" onSubmit={(e) => { e.preventDefault(); addTag(); }}><input aria-label="Add tag" placeholder="Add tag" list="all-tags" maxLength={60} value={text} onChange={(e) => setText(e.target.value)} onBlur={addTag} /></form><datalist id="all-tags">{allTags.map((t) => <option key={t}>{t}</option>)}</datalist></div></div>
    <details open={g.count <= 3}><summary>{g.count} transaction{g.count > 1 ? "s" : ""}</summary><div className="scroll"><table><tbody>{g.transactions.map((t) => <tr key={t.id}><td>{g.count > 1 && <input type="checkbox" aria-label={`Include ${day(t.date)}`} checked={!out.has(t.id)} onChange={() => { const s = new Set(out); s.has(t.id) ? s.delete(t.id) : s.add(t.id); setOut(s); }} />}</td><td className="nowrap">{day(t.date)}</td><td><small>{t.narration}</small></td><td className="num nowrap">{inr(t.amount_paise, true)}</td><td className="num"><button className="link" onClick={() => onEdit(t)}>Edit</button></td></tr>)}</tbody></table></div></details>
    <div className="row"><button className="primary" disabled={!cats.length || !chosen.length || busy} onClick={save}>{chosen.length > 1 ? `Save ${chosen.length}` : "Save"}</button><button onClick={onLater}>Later</button><span className="grow" />
      <button className="link" disabled={busy || !chosen.length} title="Money moved between your own accounts" onClick={() => patch({ set: { kind: "transfer" } }, "Marked as transfer")}>Not {g.direction === "credit" ? "income" : "spending"}, it is a transfer</button></div>
  </Card>;
}
