import { useState } from "react";
import { api, Txn, useGet } from "../api/client";
import { AccountSelect, Badge, Card, CategorySelect, Confirm, Empty, Field, Modal, State, useLookups } from "../components/ui";
import { day, inr, todayIso } from "../util";

const SEV: Record<string, [string, string]> = { critical: ["crit", "‼ Urgent"], warning: ["warn", "! Check"], info: ["", "Info"] };

export function Planning() {
  const { run, acc } = useLookups();
  const alerts = useGet<any[]>("/alerts"), bills = useGet<any[]>("/bills/upcoming"), budgets = useGet<any[]>("/budgets"), rec = useGet<any[]>("/recurring"), emi = useGet<any[]>("/emi-plans");
  const [b, setB] = useState<{ id?: number; category_id: number | null; limit: string } | null>(null), [plan, setPlan] = useState<any | null>(null);
  const saveBudget = async (e: React.FormEvent) => {
    e.preventDefault();
    const body = { category_id: b!.category_id, monthly_limit: b!.limit };
    if (await run(() => (b!.id ? api("PUT", `/budgets/${b!.id}`, body) : api("POST", "/budgets", body)), "Budget saved")) { setB(null); budgets.reload(); }
  };
  return <>
    {!!alerts.data?.length && <Card title="Alerts"><ul className="list">{alerts.data.map((a) => <li key={a.id}><div><b>{a.title}</b> <Badge tone={SEV[a.severity][0]}>{SEV[a.severity][1]}</Badge><p className="sub">{a.body}</p></div>
      <span className="row"><button onClick={() => run(() => api("POST", `/alerts/${a.id}/dismiss`)).then(alerts.reload)}>Dismiss</button>{a.can_mute && <button className="link" onClick={() => run(() => api("POST", `/alerts/${a.id}/dismiss`, { mute_merchant: true }), "Muted").then(alerts.reload)}>Mute merchant</button>}</span></li>)}</ul></Card>}
    <div className="cols">
      <Card title="Budgets" sub="This month" actions={<button onClick={() => setB({ category_id: null, limit: "" })}>Add budget</button>}><State q={budgets}>{budgets.data?.length ? <ul className="meters">{budgets.data.map((x) => {
        const tone = x.percent >= 100 ? "crit" : x.percent >= 80 || x.projected_paise > x.limit_paise ? "warn" : "";
        return <li key={x.id}><div className="row"><b>{x.category}</b><span className="grow" /><span>{inr(x.spent_paise)} of {inr(x.limit_paise)}</span></div>
          <div className={"meter " + tone} role="meter" aria-valuenow={x.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${x.category} budget used`}><i style={{ width: Math.min(100, x.percent) + "%" }} /></div>
          <div className="row"><span className="sub">{tone === "crit" ? "‼ Used up. " : tone ? "! " : ""}On track for {inr(x.projected_paise)} by month end{x.upcoming_bills_paise ? `, including ${inr(x.upcoming_bills_paise)} in bills` : ""}</span><span className="grow" />
            <button className="link" onClick={() => setB({ id: x.id, category_id: x.category_id, limit: String(x.limit_paise / 100) })}>Edit</button><Confirm label="Remove" className="link" question={`Remove the ${x.category} budget?`} onYes={() => run(() => api("DELETE", `/budgets/${x.id}`)).then(budgets.reload)} /></div></li>; })}</ul>
        : <Empty>Set a monthly limit for a category to see how you are doing.</Empty>}</State></Card>
      <Card title="Coming up" sub="Next 45 days"><State q={bills}>{bills.data?.length ? <table><tbody>{bills.data.map((x) => <tr key={x.key}><td className="nowrap">{day(x.due_date)}</td><td><b>{x.name}</b>{x.overdue && <> <Badge tone="crit">‼ Overdue</Badge></>}{x.minimum_due_paise ? <small>Minimum {inr(x.minimum_due_paise)}</small> : null}</td><td className="num">{inr(x.amount_paise)}</td></tr>)}</tbody></table> : <Empty>No bills due.</Empty>}</State></Card>
    </div>
    <Card title="Recurring payments"><State q={rec}>{rec.data?.length ? <div className="scroll"><table><thead><tr><th>Name</th><th>Repeats</th><th>Last</th><th>Next</th><th className="num">Amount</th><th className="num">Per year</th><th /></tr></thead><tbody>{rec.data.map((r) => <tr key={r.id} className={r.status === "active" ? "" : "dim"}><td><b>{r.name}</b>{r.status !== "active" && <small>{r.status}</small>}</td>
      <td>{({ 7: "Weekly", 30: "Monthly", 91: "Quarterly", 365: "Yearly" } as any)[r.interval_days]}</td><td className="nowrap">{day(r.last_date)}</td><td className="nowrap">{r.status === "active" ? day(r.next_date) : "–"}</td><td className="num">{inr(r.amount_paise)}</td><td className="num">{inr(r.yearly_paise)}</td>
      <td className="num"><button className="link" onClick={() => run(() => api("PATCH", `/recurring/${r.id}`, { status: r.status === "ignored" ? "active" : "ignored" })).then(() => { rec.reload(); bills.reload(); })}>{r.status === "ignored" ? "Track" : "Ignore"}</button></td></tr>)}</tbody></table></div> : <Empty>Found automatically after about three regular payments.</Empty>}</State></Card>
    <Card title="EMIs" sub="The purchase counts once; only interest and fees add to it" actions={<button onClick={() => setPlan({ account_id: "", description: "", principal: "", months: "", start_date: todayIso(), purchase_txn_id: "", conversion_txn_id: "" })}>Add EMI</button>}><State q={emi}>{emi.data?.length ? <div className="scroll"><table><thead><tr><th>For</th><th>Card</th><th className="num">Amount</th><th className="num">Left to bill</th><th className="num">Instalments</th><th className="num">Interest so far</th><th /></tr></thead><tbody>{emi.data.map((p) => <tr key={p.id}><td><b>{p.description}</b><small>since {day(p.start_date)}</small></td><td>{acc(p.account_id)}</td><td className="num">{inr(p.principal_paise)}</td><td className="num">{inr(p.remaining_paise)}</td>
      <td className="num">{p.instalments_billed}{p.months ? ` of ${p.months}` : ""}</td><td className="num">{inr(p.interest_paise)}</td><td className="num nowrap"><button className="link" onClick={() => setPlan({ ...p, account_id: String(p.account_id), principal: String(p.principal_paise / 100), months: p.months ?? "", purchase_txn_id: p.purchase_txn_id ?? "", conversion_txn_id: p.conversion_txn_id ?? "" })}>Edit</button> <Confirm label="Remove" className="link" question="Remove this plan? Its instalments will count as spending again." onYes={() => run(() => api("DELETE", `/emi-plans/${p.id}`)).then(emi.reload)} /></td></tr>)}</tbody></table></div> : <Empty>Card EMIs appear here when the statement shows the conversion.</Empty>}</State></Card>
    {b && <Modal title={b.id ? "Edit budget" : "Add budget"} onClose={() => setB(null)}><form onSubmit={saveBudget}><Field label="Category"><CategorySelect value={b.category_id} kind="expense" none="Choose…" onChange={(v) => setB({ ...b, category_id: v })} /></Field><Field label="Monthly limit (₹)"><input required inputMode="decimal" value={b.limit} onChange={(e) => setB({ ...b, limit: e.target.value })} /></Field><footer><button type="button" onClick={() => setB(null)}>Cancel</button><button className="primary" disabled={!b.category_id}>Save</button></footer></form></Modal>}
    {plan && <EmiForm p={plan} set={setPlan} done={() => { setPlan(null); emi.reload(); }} />}
  </>;
}

function EmiForm({ p, set, done }: { p: any; set: (p: any) => void; done: () => void }) {
  const { run } = useLookups();
  const up = (k: string) => (e: any) => set({ ...p, [k]: e?.target ? e.target.value : e });
  const amount = /^\d+(\.\d{1,2})?$/.test(p.principal) && +p.principal > 0 ? p.principal : null;
  const near = useGet<{ items: Txn[] }>(p.account_id && amount ? `/transactions?account_id=${p.account_id}&min_amount=${amount}&max_amount=${amount}` : null);
  const opts = (d: string) => (near.data?.items ?? []).filter((t) => t.direction === d).map((t) => <option key={t.id} value={t.id}>{day(t.date)} {t.merchant || t.narration}</option>);
  const save = (e: React.FormEvent) => { e.preventDefault(); const body = { account_id: +p.account_id, description: p.description, principal: p.principal, months: p.months ? +p.months : null, start_date: p.start_date, purchase_txn_id: p.purchase_txn_id ? +p.purchase_txn_id : null, conversion_txn_id: p.conversion_txn_id ? +p.conversion_txn_id : null };
    run(() => (p.id ? api("PUT", `/emi-plans/${p.id}`, body) : api("POST", "/emi-plans", body)), "EMI saved").then((ok) => ok && done()); };
  return <Modal title={p.id ? "Edit EMI" : "Add EMI"} onClose={() => set(null)}><form onSubmit={save}><Field label="What it was for"><input required value={p.description} onChange={up("description")} /></Field><div className="grid2"><Field label="Card or account"><AccountSelect required value={p.account_id} types={["card", "bank"]} onChange={up("account_id")} /></Field><Field label="Amount converted (₹)"><input required inputMode="decimal" value={p.principal} onChange={up("principal")} /></Field>
    <Field label="Months"><input type="number" min={1} max={120} value={p.months} onChange={up("months")} /></Field><Field label="Started"><input type="date" required value={p.start_date} onChange={up("start_date")} /></Field></div>
    <Field label="Original purchase" hint="Same card and same amount are listed"><select value={p.purchase_txn_id} onChange={up("purchase_txn_id")}><option value="">Not in my data</option>{opts("debit")}</select></Field><Field label="Bank's conversion credit"><select value={p.conversion_txn_id} onChange={up("conversion_txn_id")}><option value="">None</option>{opts("credit")}</select></Field>
    <footer><button type="button" onClick={() => set(null)}>Cancel</button><button className="primary">Save</button></footer></form></Modal>;
}
