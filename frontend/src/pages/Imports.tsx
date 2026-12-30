import { useEffect, useRef, useState } from "react";
import { api, ApiError, useGet } from "../api/client";
import { AccountSelect, Badge, Card, Confirm, Empty, Field, Modal, State, useLookups } from "../components/ui";
import { day, inr } from "../util";

const ST: Record<string, [string, string]> = { committed: ["good", "✓ Imported"], needs_review: ["warn", "! Needs review"], needs_mapping: ["warn", "! Needs columns"], failed: ["crit", "✕ Failed"], discarded: ["", "Discarded"], reverted: ["", "Undone"] };
const REC: Record<string, string> = { ok: "Balances match", mismatch: "Balances do not match", unverified: "No balance to check" };

export function Imports() {
  const { acc, run, reload } = useLookups();
  const list = useGet<any[]>("/imports"), sms = useGet<any[]>("/ingest/sms?status=review");
  const [account, setAccount] = useState(""), [password, setPassword] = useState(""), [busy, setBusy] = useState(false), [over, setOver] = useState(false), [open, setOpen] = useState<number | null>(null);
  const pick = useRef<HTMLInputElement>(null);
  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    if (!account) { run(async () => { throw new Error("Choose the account these statements belong to first"); }); return; }
    const d = new FormData();
    d.set("account_id", account);
    if (password) d.set("password", password);
    for (const f of files) d.append("files", f);
    setBusy(true);
    await run(async () => {
      const r = await api<any[]>("POST", "/imports", d);
      const wait = r.find((i) => i.status.startsWith("needs"));
      if (wait) setOpen(wait.id);
    }, "Upload finished");
    setBusy(false);
    if (pick.current) pick.current.value = "";
    list.reload(); reload();
  };
  const current = list.data?.find((i) => i.id === open);
  return <>
    <Card title="Import statements" sub="Excel or CSV is the most reliable. PDF works when it is a real e-statement, not a scan.">
      <div className="filters"><AccountSelect value={account} types={["bank", "card"]} onChange={setAccount} /><input type="password" autoComplete="off" placeholder="PDF password, if any" value={password} onChange={(e) => setPassword(e.target.value)} /></div>
      <div className={"drop" + (over ? " over" : "")} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}>
        <input ref={pick} type="file" multiple hidden accept=".pdf,.xls,.xlsx,.csv,.tsv,.txt,.html" onChange={(e) => upload(e.target.files)} />
        {busy ? <p>Reading…</p> : <><p>Drop files here, or</p><button className="primary" onClick={() => pick.current?.click()}>Choose files</button></>}</div>
      <p className="sub">No accounts yet? <a href="#/settings">Add one in Settings</a>.</p></Card>
    {!!sms.data?.length && <SmsReview rows={sms.data} done={() => { sms.reload(); reload(); }} />}
    <Card title="History"><State q={list}>{list.data?.length ? <div className="scroll"><table><thead><tr><th>File</th><th>Account</th><th>Period</th><th>Rows</th><th>Status</th><th /></tr></thead><tbody>{list.data.map((i) => <tr key={i.id}>
      <td><b>{i.filename}</b>{i.message && <small>{i.message}</small>}</td><td>{acc(i.account_id)}</td><td className="nowrap">{i.period_start ? `${day(i.period_start)} to ${day(i.period_end)}` : "–"}</td>
      <td className="nowrap">{Object.entries(i.counts).map(([k, v]) => `${v} ${k === "merge" ? "matched" : k}`).join(", ") || "–"}</td><td><Badge tone={ST[i.status][0]}>{ST[i.status][1]}</Badge>{["committed", "needs_review"].includes(i.status) && <small>{REC[i.reconciliation]}</small>}</td>
      <td className="num nowrap">{i.status.startsWith("needs") ? <button className="primary" onClick={() => setOpen(i.id)}>Review</button> : i.status === "committed" ? <><button onClick={() => setOpen(i.id)}>Rows</button> <Confirm label="Undo" className="link"
        question={`Remove everything this import added?${i.edited ? ` ${i.edited} transaction(s) you edited will go too.` : ""} Entries it matched return to how they were.`} onYes={() => run(() => api("POST", `/imports/${i.id}/revert`, { force: true }), "Import undone").then(() => { list.reload(); reload(); })} /></> : null}</td></tr>)}</tbody></table></div> : <Empty>Nothing imported yet.</Empty>}</State></Card>
    {current && (current.status === "needs_mapping" ? <Mapping imp={current} onClose={() => { setOpen(null); list.reload(); }} onDone={(i) => { list.reload(); reload(); if (i.status === "committed") setOpen(null); }} /> : <Review imp={current} onClose={() => setOpen(null)} reload={() => { list.reload(); reload(); }} />)}
  </>;
}

function Review({ imp, onClose, reload }: { imp: any; onClose: () => void; reload: () => void }) {
  const { run } = useLookups();
  const waiting = imp.status === "needs_review";
  const [all, setAll] = useState(!waiting);
  const rows = useGet<any[]>(`/imports/${imp.id}/rows`);
  const [fix, setFix] = useState<any | null>(null);
  const [mismatch, setMismatch] = useState(false);
  const act = (r: any, body: object) => run(() => api("PATCH", `/imports/${imp.id}/rows/${r.id}`, body)).then((ok) => { if (ok) { setFix(null); rows.reload(); reload(); } });
  const open = rows.data?.filter((r) => ["error", "flagged"].includes(r.status)) ?? [];
  const shown = all ? rows.data ?? [] : open;
  const commit = async () => {
    try { await api("POST", `/imports/${imp.id}/commit`, { accept_mismatch: mismatch }); reload(); onClose(); } catch (e) { run(async () => { throw e as ApiError; }); }
  };
  return <Modal wide title={imp.filename} onClose={onClose}>
    {waiting && <p>{imp.message || "Everything is resolved."}</p>}
    <p className="sub">Opening {inr(imp.opening_balance_paise, true)} · closing {inr(imp.closing_balance_paise, true)} · {REC[imp.reconciliation]}{imp.difference_paise ? ` (off by ${inr(imp.difference_paise, true)})` : ""} · read with {imp.parser}</p>
    <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Show all rows</label>
    <State q={rows}>{shown.length ? <div className="scroll tall"><table><thead><tr><th>Date</th><th>Description</th><th className="num">Amount</th><th>Result</th>{waiting && <th />}</tr></thead><tbody>{shown.map((r) => <tr key={r.id}>
      <td className="nowrap">{day(r.date)}</td><td>{r.narration || <span className="mono">{r.raw.filter(Boolean).join(" | ")}</span>}</td><td className={"num nowrap" + (r.direction === "credit" ? " in" : "")}>{r.amount_paise ? (r.direction === "credit" ? "+" : "") + inr(r.amount_paise, true) : "–"}</td>
      <td><Badge tone={r.status === "error" ? "crit" : r.status === "flagged" ? "warn" : ""}>{r.status === "merge" ? "matched" : r.status}</Badge>{r.message && <small>{r.message}</small>}</td>
      {waiting && <td className="num nowrap">{r.status === "error" ? <><button onClick={() => setFix({ ...r, direction: r.direction ?? "debit", date: r.date ?? "", amount: r.amount ?? "" })}>Fix</button> <button className="link" onClick={() => act(r, { decision: "skip" })}>Not a transaction</button></>
        : r.status === "flagged" ? <><button onClick={() => act(r, { decision: "merge" })}>Same: match</button> <button onClick={() => act(r, { decision: "import" })}>Different: add</button></>
        : r.status === "new" ? <button className="link" onClick={() => act(r, { decision: "skip" })}>Leave out</button> : r.decided ? <button className="link" onClick={() => act(r, { decision: "import" })}>Add instead</button> : null}</td>}</tr>)}</tbody></table></div> : <Empty>No rows need a decision.</Empty>}</State>
    {fix && <form className="inline" onSubmit={(e) => { e.preventDefault(); act(fix, { date: fix.date, amount: fix.amount, direction: fix.direction, narration: fix.narration }); }}><p className="mono">{fix.raw.filter(Boolean).join(" | ")}</p><div className="grid2">
      <Field label="Date"><input type="date" required value={fix.date} onChange={(e) => setFix({ ...fix, date: e.target.value })} /></Field><Field label="Amount (₹)"><input required inputMode="decimal" value={fix.amount} onChange={(e) => setFix({ ...fix, amount: e.target.value })} /></Field>
      <Field label="Direction"><select value={fix.direction} onChange={(e) => setFix({ ...fix, direction: e.target.value })}><option value="debit">Money out</option><option value="credit">Money in</option></select></Field><Field label="Description"><input value={fix.narration} onChange={(e) => setFix({ ...fix, narration: e.target.value })} /></Field></div>
      <footer><button type="button" onClick={() => setFix(null)}>Cancel</button><button className="primary">Save row</button></footer></form>}
    {waiting && <footer><Confirm label="Discard import" className="danger-text" question="Discard this file? Nothing from it will be added." onYes={() => run(() => api("POST", `/imports/${imp.id}/discard`), "Discarded").then(() => { reload(); onClose(); })} /><span className="grow" />
      {imp.reconciliation === "mismatch" && <label className="check"><input type="checkbox" checked={mismatch} onChange={(e) => setMismatch(e.target.checked)} />Import even though the balance is off</label>}
      <button className="primary" disabled={open.length > 0 || (imp.reconciliation === "mismatch" && !mismatch)} onClick={commit}>{open.length ? `${open.length} to resolve` : "Import"}</button></footer>}
  </Modal>;
}

const ROLES: [string, string][] = [["", "Ignore"], ["date", "Date"], ["narration", "Description"], ["debit", "Money out"], ["credit", "Money in"], ["amount", "Amount"], ["drcr", "Dr/Cr marker"], ["ref", "Reference"], ["balance", "Balance"]];
function Mapping({ imp, onClose, onDone }: { imp: any; onClose: () => void; onDone: (i: any) => void }) {
  const { run } = useLookups();
  const grid: any[][] = imp.preview ?? [], width = Math.max(...grid.map((r) => r.length), 1);
  const [header, setHeader] = useState<number>(imp.mapping?.header_row ?? 0);
  const [roles, setRoles] = useState<string[]>(() => { const a = Array(width).fill(""); for (const [k, v] of Object.entries(imp.mapping?.columns ?? {})) a[v as number] = k; return a; });
  const [sign, setSign] = useState(""), [name, setName] = useState("");
  const columns = Object.fromEntries(roles.map((r, i) => [r, i]).filter(([r]) => r));
  const ready = "date" in columns && "narration" in columns && ("amount" in columns || ("debit" in columns && "credit" in columns)) && !("amount" in columns && !("drcr" in columns) && !sign);
  return <Modal wide title="Which column is which?" onClose={onClose}><p>{imp.message} Click the row that holds the headings, then name the columns.</p>
    <div className="scroll tall"><table className="mapping"><thead><tr><th />{roles.map((r, i) => <th key={i}><select aria-label={`Column ${i + 1}`} value={r} onChange={(e) => setRoles(roles.map((x, j) => (j === i ? e.target.value : x === e.target.value ? "" : x)))}>{ROLES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></th>)}</tr></thead>
      <tbody>{grid.map((r, i) => <tr key={i} className={i === header ? "chosen" : i < header ? "dim" : ""}><td><input type="radio" name="hdr" aria-label={`Row ${i + 1} is the heading`} checked={i === header} onChange={() => setHeader(i)} /></td>{Array.from({ length: width }, (_, j) => <td key={j}>{String(r[j] ?? "")}</td>)}</tr>)}</tbody></table></div>
    <div className="grid2">{"amount" in columns && !("drcr" in columns) && <Field label="A plain positive amount means"><select value={sign} onChange={(e) => setSign(e.target.value)}><option value="">Choose…</option><option value="debit_positive">Money going out</option><option value="credit_positive">Money coming in</option></select></Field>}
      <Field label="Remember as" hint="The same layout will import by itself next time"><input value={name} placeholder="My bank CSV" onChange={(e) => setName(e.target.value)} /></Field></div>
    <footer><button onClick={() => run(() => api("POST", `/imports/${imp.id}/discard`), "Discarded").then(onClose)}>Discard</button><span className="grow" /><button className="primary" disabled={!ready} onClick={() => run(async () => onDone(await api("PUT", `/imports/${imp.id}/mapping`, { sheet: imp.mapping?.sheet ?? 0, header_row: header, columns, sign: sign || null, save_as: name || null })))}>Read the file</button></footer></Modal>;
}

function SmsReview({ rows, done }: { rows: any[]; done: () => void }) {
  const { run } = useLookups();
  const [f, set] = useState<any | null>(null);
  useEffect(() => { if (f && !rows.some((r) => r.id === f.id)) set(null); }, [rows]);
  return <Card title="Bank SMS to check" sub="These could not be recorded automatically"><ul className="list">{rows.map((m) => <li key={m.id}><div><b>{m.message || "Check this message"}</b><p className="mono">{m.text}</p>
    {f?.id === m.id && <form className="row" onSubmit={(e) => { e.preventDefault(); run(() => api("POST", `/ingest/sms/${m.id}/resolve`, { action: "create", account_id: +f.account_id, amount: f.amount, direction: f.direction, merchant: f.merchant || null }), "Added").then(done); }}>
      <AccountSelect required value={f.account_id} onChange={(v) => set({ ...f, account_id: v })} /><input required inputMode="decimal" aria-label="Amount" value={f.amount} onChange={(e) => set({ ...f, amount: e.target.value })} />
      <select aria-label="Direction" value={f.direction} onChange={(e) => set({ ...f, direction: e.target.value })}><option value="debit">Money out</option><option value="credit">Money in</option></select><input aria-label="Merchant" placeholder="Merchant" value={f.merchant} onChange={(e) => set({ ...f, merchant: e.target.value })} /><button className="primary">Add</button></form>}</div>
    <span className="row"><button onClick={() => set({ id: m.id, account_id: String(m.account_id ?? ""), amount: m.parsed.amount ? (m.parsed.amount / 100).toFixed(2) : "", direction: m.parsed.direction || "debit", merchant: m.parsed.payee ?? "" })}>Add…</button><button className="link" onClick={() => run(() => api("POST", `/ingest/sms/${m.id}/resolve`, { action: "ignore" })).then(done)}>Ignore</button></span></li>)}</ul></Card>;
}
