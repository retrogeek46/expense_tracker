import { useState } from "react";
import { api, Txn, useGet } from "../api/client";
import { inr, todayIso } from "../util";
import { AccountSelect, CategorySelect, Confirm, Field, Modal, useLookups } from "./ui";

const KINDS = ["expense", "income", "transfer", "refund", "investment"];
const TRANSFERS: Record<string, string> = { "": "Other", card_payment: "Card bill payment", self: "Between own accounts", cash_withdrawal: "Cash withdrawal",
  emi_conversion: "EMI conversion", emi_principal: "EMI principal" };

export function TxnEditor({ txn, defaults, onClose, onSaved }: { txn?: Txn; defaults?: Partial<Txn>; onClose: () => void; onSaved: () => void }) {
  const { run, cat, reload } = useLookups();
  const [f, set] = useState({
    account_id: String(txn?.account_id ?? defaults?.account_id ?? ""), date: txn?.date ?? todayIso(), amount: txn?.amount ?? "", direction: txn?.direction ?? "debit",
    merchant: txn?.merchant ?? "", kind: txn?.kind ?? "", transfer_type: txn?.transfer_type ?? "", category_id: txn?.category_id ?? null as number | null,
    notes: txn?.notes ?? "", tags: txn?.tags.join(", ") ?? "",
  });
  const [splits, setSplits] = useState(txn?.splits.map((s) => ({ category_id: s.category_id, amount: s.amount })) ?? []);
  const [splitting, setSplitting] = useState(!!txn?.splits.length);
  const [always, setAlways] = useState(false);
  const hist = useGet<any[]>(txn ? `/transactions/${txn.id}/history` : null);
  const up = (k: string) => (e: any) => set({ ...f, [k]: e?.target ? e.target.value : e });
  const tags = f.tags.split(",").map((t) => t.trim()).filter(Boolean);
  const left = Math.round(+f.amount * 100) - splits.reduce((a, s) => a + Math.round(+s.amount * 100), 0);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = await run(async () => {
      if (!txn) {
        await api("POST", "/transactions", { account_id: +f.account_id, date: f.date, amount: f.amount, direction: f.direction, merchant: f.merchant || null, narration: f.merchant,
          kind: f.kind || null, category_id: f.category_id, notes: f.notes, tags });
        return;
      }
      const orig: any = { account_id: String(txn.account_id), date: txn.date, amount: txn.amount, direction: txn.direction, merchant: txn.merchant, kind: txn.kind,
        transfer_type: txn.transfer_type, category_id: txn.category_id, notes: txn.notes };
      const body: any = { version: txn.version };
      for (const k of Object.keys(orig)) if ((f as any)[k] !== orig[k]) body[k] = k === "account_id" ? +f.account_id : (f as any)[k];
      if (tags.join() !== txn.tags.join()) body.tags = tags;
      if (splitting) delete body.category_id;
      // Splits must match the amount, so clear them before changing it.
      if (txn.splits.length && (!splitting || body.amount)) { const r = await api("PUT", `/transactions/${txn.id}/splits`, { splits: [] }); body.version = r.version; }
      await api("PATCH", `/transactions/${txn.id}`, body);
      if (splitting) await api("PUT", `/transactions/${txn.id}/splits`, { splits });
      if (always && f.category_id) {
        await api("POST", "/rules", { name: `Always: ${f.merchant}`, match_type: "merchant", pattern: txn.merchant_key, category_id: f.category_id });
        await api("POST", "/rules/apply");
      }
    }, "Saved");
    if (ok) { reload(); onSaved(); onClose(); }
  };

  return <Modal title={txn ? "Edit transaction" : "Add transaction"} onClose={onClose}>
    <form onSubmit={save}>
      <div className="grid2">
        <Field label="Amount (₹)"><input required inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,2})?" title="For example 1234.50" value={f.amount} onChange={up("amount")} autoFocus={!txn} /></Field>
        <Field label="Direction"><select value={f.direction} onChange={up("direction")}><option value="debit">Money out</option><option value="credit">Money in</option></select></Field>
        <Field label="Date"><input type="date" required value={f.date} onChange={up("date")} /></Field>
        <Field label="Account"><AccountSelect required value={f.account_id} onChange={up("account_id")} /></Field>
      </div>
      <Field label="Merchant or person"><input value={f.merchant} maxLength={120} required={!txn} onChange={up("merchant")} /></Field>
      <div className="grid2">
        <Field label="Type"><select value={f.kind} onChange={up("kind")}>{!txn && <option value="">Work it out for me</option>}{KINDS.map((k) => <option key={k} value={k}>{k[0].toUpperCase() + k.slice(1)}</option>)}</select></Field>
        {f.kind === "transfer" ? (txn && <Field label="Transfer type"><select value={f.transfer_type} onChange={up("transfer_type")}>{Object.entries(TRANSFERS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>)
          : !splitting && <Field label="Category" hint={txn && txn.category_source !== "manual" && txn.category_id ? `${Math.round((txn.category_confidence ?? 0) * 100)}% sure, set by ${SOURCES[txn.category_source]}` : undefined}>
            <CategorySelect value={f.category_id} kind={f.kind || (f.direction === "credit" ? "income" : "expense")} onChange={up("category_id")} none={txn ? "Uncategorized" : "Work it out for me"} /></Field>}
      </div>
      {txn && f.kind !== "transfer" && !splitting && f.category_id !== txn.category_id && f.category_id && txn.merchant_key.length > 1 &&
        <label className="check"><input type="checkbox" checked={always} onChange={(e) => setAlways(e.target.checked)} />Always put {f.merchant} in {cat(f.category_id)}</label>}
      {txn && f.kind !== "transfer" && (splitting ? <fieldset><legend>Several categories</legend>
        {splits.map((s, i) => <div className="row" key={i}>
          <CategorySelect value={s.category_id} kind={f.kind} onChange={(v) => setSplits(splits.map((x, j) => j === i ? { ...x, category_id: v } : x))} />
          <input required inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,2})?" aria-label="Split amount" value={s.amount} onChange={(e) => setSplits(splits.map((x, j) => j === i ? { ...x, amount: e.target.value } : x))} />
          <button type="button" className="ghost" aria-label="Remove split" onClick={() => setSplits(splits.filter((_, j) => j !== i))}>✕</button></div>)}
        <div className="row"><button type="button" onClick={() => setSplits([...splits, { category_id: null, amount: left > 0 ? (left / 100).toFixed(2) : "" }])}>Add category</button>
          <button type="button" disabled={!splits.length} onClick={() => { const total = Math.round(+f.amount * 100), n = splits.length; setSplits(splits.map((s, i) => ({ ...s, amount: ((Math.floor(total / n) + (i < total % n ? 1 : 0)) / 100).toFixed(2) }))); }}>Divide evenly</button>
          <button type="button" onClick={() => { setSplitting(false); setSplits([]); }}>Use one category</button>
          <span className={left ? "bad" : "sub"}>{left ? `${inr(left, true)} left to assign` : "Adds up"}</span></div>
      </fieldset> : <button type="button" className="link" onClick={() => { setSplitting(true); const total = Math.round(+f.amount * 100), half = Math.ceil(total / 2); setSplits([{ category_id: f.category_id, amount: (half / 100).toFixed(2) }, { category_id: null, amount: ((total - half) / 100).toFixed(2) }]); }}>Use several categories</button>)}
      <Field label="Tags" hint="Separate with commas"><input value={f.tags} onChange={up("tags")} placeholder="Goa trip, office" /></Field>
      <Field label="Notes"><textarea rows={2} maxLength={1000} value={f.notes} onChange={up("notes")} /></Field>
      {txn && <details><summary>Bank details and history</summary>
        <dl><dt>Description</dt><dd className="mono">{txn.narration || "–"}</dd><dt>Reference</dt><dd className="mono">{txn.ref || "–"}</dd><dt>Added by</dt><dd>{txn.source}{txn.provisional ? ", waiting for the statement" : ""}</dd></dl>
        <ol className="history">{hist.data?.map((h, i) => <li key={i}>{new Date(h.at).toLocaleString("en-IN")}: {h.action}{h.action === "edited" ? ` (${Object.keys(h.changes).join(", ").replaceAll("_", " ")})` : ""}</li>)}</ol></details>}
      <footer>
        {txn && <Confirm label="Delete" className="danger-text" question="Delete this transaction? You can restore it later from the deleted filter." onYes={async () => { if (await run(() => api("DELETE", `/transactions/${txn.id}`), "Deleted")) { onSaved(); onClose(); } }} />}
        <span className="grow" /><button type="button" onClick={onClose}>Cancel</button><button className="primary" disabled={splitting && left !== 0}>Save</button>
      </footer>
    </form>
  </Modal>;
}
export const SOURCES: Record<string, string> = { manual: "you", rule: "your rule", memory: "your earlier choice", seed: "built-in rule", classifier: "learned guess", llm: "AI suggestion", none: "" };
