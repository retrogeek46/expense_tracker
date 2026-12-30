import { useState } from "react";
import { api, Txn, useGet } from "../api/client";
import { Badge, Bars, Card, Empty, Modal, State, useLookups } from "../components/ui";
import { day, go, inr } from "../util";

const STATUS: Record<string, [string, string]> = { paid: ["good", "✓ Paid"], part_paid: ["warn", "◐ Part paid"], unpaid: ["", "○ Unpaid"] };

export function Cards({ query }: { query: Record<string, string> }) {
  const { acc, run } = useLookups();
  const st = useGet<any[]>("/card-statements"), tr = useGet<any[]>("/transfers"), sug = useGet<any[]>("/transfers/suggestions"), issues = useGet<any[]>("/reconciliation/issues");
  const [stmt, setStmt] = useState<number | null>(null);
  const refresh = () => { st.reload(); tr.reload(); sug.reload(); issues.reload(); };
  const pay = tr.data?.filter((t) => t.type === "card_payment") ?? [], own = tr.data?.filter((t) => t.type !== "card_payment") ?? [];
  const unlink = (id: number) => run(() => api("DELETE", `/transfers/${id}`), "Unlinked").then(refresh);
  return <>
    {!!issues.data?.length && <Card title="Does not add up yet" sub={`${issues.data.length} to look at`}><ul className="list">{issues.data.slice(0, 30).map((i, n) => <li key={n}><div><b>{i.message}</b>
      <p className="sub">{i.transaction ? `${day(i.transaction.date)} · ${acc(i.transaction.account_id)} · ${i.transaction.merchant || i.transaction.narration} · ${inr(i.transaction.amount_paise)}` : `Difference ${inr(i.difference_paise ?? i.gap_paise, true)}`}</p></div>
      {["breakdown_missing", "payment_source_missing", "statement_gap"].includes(i.type) && <a className="button" href="#/imports">Upload statement</a>}
      {i.type === "emi_unmatched" && <a className="button" href="#/planning">Set up EMI</a>}</li>)}</ul></Card>}
    {!!sug.data?.length && <Card title="Could these be the same money?" sub="Same amount, close dates, but not certain enough to link"><ul className="list">{sug.data.slice(0, 20).map((s) => <li key={`${s.from_transaction.id}-${s.to_transaction.id}`}>
      <div><b>{inr(s.from_transaction.amount_paise)}</b> {acc(s.from_transaction.account_id)} → {acc(s.to_transaction.account_id)}<p className="sub">{day(s.from_transaction.date)} {s.from_transaction.narration} · {day(s.to_transaction.date)} {s.to_transaction.narration}</p></div>
      <button onClick={() => run(() => api("POST", "/transfers", { from_transaction_id: s.from_transaction.id, to_transaction_id: s.to_transaction.id }), "Linked").then(refresh)}>Link</button></li>)}</ul></Card>}
    <Card title="Bill payments" sub="Open a payment to see the purchases it paid for"><State q={tr}>{pay.length ? <div className="scroll"><table><thead><tr><th>Paid</th><th>From</th><th>Card</th><th className="num">Amount</th><th /></tr></thead><tbody>
      {pay.map((t) => <tr key={t.id}><td className="nowrap">{day(t.from_transaction.date)}</td><td>{acc(t.from_transaction.account_id)}</td><td>{acc(t.to_transaction.account_id)}</td><td className="num">{inr(t.from_transaction.amount_paise)}</td>
        <td className="num nowrap"><button onClick={() => go("cards", { txn: t.from_transaction.id })}>See purchases</button> <button className="link" onClick={() => unlink(t.id)}>Unlink</button></td></tr>)}</tbody></table></div>
      : <Empty>No linked card payments yet. Import both the bank statement and the card statement; the order does not matter.</Empty>}</State></Card>
    <Card title="Card statements"><State q={st}>{st.data?.length ? <div className="scroll"><table><thead><tr><th>Card</th><th>Up to</th><th>Due</th><th className="num">Total due</th><th className="num">Unpaid</th><th>Status</th><th /></tr></thead><tbody>
      {st.data.map((s) => <tr key={s.id}><td>{acc(s.account_id)}</td><td className="nowrap">{day(s.period_end)}</td><td className="nowrap">{day(s.due_date)}</td><td className="num">{inr(s.total_due_paise)}</td><td className="num">{inr(s.unpaid_paise)}</td>
        <td><Badge tone={STATUS[s.status][0]}>{STATUS[s.status][1]}</Badge></td><td className="num"><button onClick={() => setStmt(s.id)}>Open</button></td></tr>)}</tbody></table></div> : <Empty>No card statements with a total due have been imported.</Empty>}</State></Card>
    {!!own.length && <Card title="Between your own accounts" sub="Not counted as spending or income"><table><tbody>{own.slice(0, 50).map((t) => <tr key={t.id}><td className="nowrap">{day(t.from_transaction.date)}</td><td>{acc(t.from_transaction.account_id)} → {acc(t.to_transaction.account_id)}</td><td className="num">{inr(t.from_transaction.amount_paise)}</td><td className="num"><button className="link" onClick={() => unlink(t.id)}>Unlink</button></td></tr>)}</tbody></table></Card>}
    {query.txn && <Settlement id={+query.txn} onClose={() => go("cards")} />}
    {stmt && <Statement id={stmt} onClose={() => setStmt(null)} />}
  </>;
}

function Settlement({ id, onClose }: { id: number; onClose: () => void }) {
  const q = useGet<any>(`/transactions/${id}/settlement`), { acc, cat } = useLookups(), s = q.data;
  const head: Txn | undefined = s?.bank ?? s?.card;
  return <Modal wide title={head ? `${inr(head.amount_paise)} card payment` : "Card payment"} onClose={onClose}><State q={q}>{s && <>
    <p className="sub">{s.bank ? `${day(s.bank.date)} from ${acc(s.bank.account_id)}` : "Payment source not imported"} → {s.card ? acc(s.card.account_id) : "card statement not imported"}</p>
    {s.status === "breakdown_missing" ? <Empty>The matching card statement is missing, so these purchases are not known yet. <a href="#/imports">Upload it</a></Empty> : <>
      <Bars format={(n) => inr(n)} rows={s.by_category.map((c: any) => ({ key: c.name, name: c.name, value: c.amount_paise }))} />
      <div className="scroll"><table><thead><tr><th>Date</th><th>Purchase</th><th>Category</th><th>Statement</th><th className="num">Paid here</th></tr></thead><tbody>
        {s.items.map((i: any, n: number) => <tr key={n}><td className="nowrap">{i.transaction ? day(i.transaction.date) : "–"}</td><td>{i.transaction ? i.transaction.merchant || i.transaction.narration : "Balance from before your first statement"}</td>
          <td className="sub">{!i.transaction ? "–" : i.transaction.transfer_type === "emi_principal" ? "EMI instalment" : i.transaction.splits.length ? "Split" : cat(i.transaction.category_id)}</td><td className="sub nowrap">{day(i.statement_end)}</td>
          <td className="num nowrap">{inr(i.paid_paise, true)}{i.transaction && i.paid_paise < i.transaction.amount_paise && <small> of {inr(i.transaction.amount_paise, true)}</small>}</td></tr>)}
      </tbody><tfoot><tr><td colSpan={4}>Purchases covered</td><td className="num">{inr(s.allocated_paise, true)}</td></tr>
        {!!s.carried_forward_paise && <tr><td colSpan={4}>Carried forward to later purchases</td><td className="num">{inr(s.carried_forward_paise, true)}</td></tr>}
        {!!s.link_difference_paise && <tr><td colSpan={4}>Bank and card amounts differ by</td><td className="num">{inr(s.link_difference_paise, true)}</td></tr>}</tfoot></table></div>
      <p className="sub">Payments cover the oldest purchases first. A purchase can show less than its full price when a refund or another payment covered the rest.</p></>}
  </>}</State></Modal>;
}

function Statement({ id, onClose }: { id: number; onClose: () => void }) {
  const q = useGet<any>(`/card-statements/${id}`), { acc, cat } = useLookups(), s = q.data;
  return <Modal wide title={s ? `${acc(s.account_id)}, ${day(s.period_end)}` : "Statement"} onClose={onClose}><State q={q}>{s && <>
    <table className="sum"><tbody><tr><td>Previous balance</td><td className="num">{inr(s.previous_balance_paise, true)}</td></tr><tr><td>+ Purchases</td><td className="num">{inr(s.purchases_paise, true)}</td></tr><tr><td>+ Fees and interest</td><td className="num">{inr(s.fees_paise, true)}</td></tr>
      <tr><td>− Payments and refunds</td><td className="num">{inr(s.credits_paise, true)}</td></tr></tbody><tfoot><tr><td>Total due</td><td className="num">{inr(s.total_due_paise, true)}</td></tr>{!!s.difference_paise && <tr className="bad"><td>⚠ Does not add up by</td><td className="num">{inr(s.difference_paise, true)}</td></tr>}</tfoot></table>
    <div className="scroll"><table><thead><tr><th>Date</th><th>Merchant</th><th>Category</th><th className="num">Amount</th><th className="num">Unpaid</th></tr></thead><tbody>{s.transactions.map((t: any) => <tr key={t.id}><td className="nowrap">{day(t.date)}</td><td>{t.merchant || t.narration}</td><td className="sub">{t.kind === "transfer" ? "Transfer" : cat(t.category_id)}</td>
      <td className={"num" + (t.direction === "credit" ? " in" : "")}>{t.direction === "credit" ? "+" : ""}{inr(t.amount_paise, true)}</td><td className="num">{t.unpaid_paise ? inr(t.unpaid_paise, true) : "–"}</td></tr>)}</tbody></table></div></>}</State></Modal>;
}
