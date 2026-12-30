import { useEffect, useState } from "react";
import { qs, useGet } from "../api/client";
import { AccountSelect, Bars, Card, Empty, State } from "../components/ui";
import { Trend } from "../components/Trend";
import { day, go, inr, range } from "../util";

const PRESETS: [string, string][] = [["this", "This month"], ["last", "Last month"], ["3m", "3 months"], ["12m", "12 months"], ["fy", "Financial year"], ["custom", "Custom"]];

function Delta({ now, before, upIsGood }: { now: number; before: number; upIsGood: boolean }) {
  if (!before) return <span className="delta">No earlier data</span>;
  const pct = Math.round((100 * (now - before)) / Math.abs(before));
  if (!pct) return <span className="delta">Same as before</span>;
  return <span className={"delta " + (pct > 0 === upIsGood ? "good" : "bad")}>{pct > 0 ? "▲" : "▼"} {Math.abs(pct)}% vs previous</span>;
}

export function Dashboard() {
  const [f, set] = useState(() => {
    try { return { preset: "this", custom: range("this"), account: "", basis: "spent", ...JSON.parse(localStorage.getItem("dash") ?? "{}") }; } catch { return { preset: "this", custom: range("this"), account: "", basis: "spent" }; }
  });
  useEffect(() => localStorage.setItem("dash", JSON.stringify(f)), [f]);
  const [start, end] = f.preset === "custom" ? f.custom : range(f.preset);
  const q = qs({ start, end, basis: f.basis, account_id: f.account });
  const long = range("12m");
  const months = (new Date(end).getTime() - new Date(start).getTime()) / 864e5 > 62;
  const s = useGet(`/reports/summary${q}`), cats = useGet<any[]>(`/reports/by-category${q}`), shops = useGet<any[]>(`/reports/by-merchant${q}&limit=8`);
  const trend = useGet<any[]>(`/reports/trend${months ? q : qs({ start: long[0], end: long[1], basis: f.basis, account_id: f.account })}`);
  const rec = useGet(`/reports/recurring`), tags = useGet<any[]>(`/reports/by-tag${q}`);
  const c = s.data?.current, p = s.data?.previous;
  const drill = (extra: object) => go("transactions", { start, end, account_id: f.basis === "spent" ? f.account : "", ...extra });
  const notes: [string, string, () => void][] = [];
  if (s.data) {
    const u = s.data.unexplained;
    if (u.card_payment_breakdown_missing_paise) notes.push([inr(u.card_payment_breakdown_missing_paise), "in card payments without a card statement", () => go("cards")]);
    if (f.basis === "paid" && u.earlier_card_balance_paise) notes.push([inr(u.earlier_card_balance_paise), "paid off card balances from before your first statement", () => go("cards")]);
    if (s.data.cash.unlogged_paise > 0) notes.push([inr(s.data.cash.unlogged_paise), "cash withdrawn but not logged", () => go("transactions", { q: "", kind: "transfer" })]);
    if (s.data.needs_review_count) notes.push([`${s.data.needs_review_count}`, "with low confidence, to review", () => go("review")]);
    if (s.data.unpaid_card_paise) notes.push([inr(s.data.unpaid_card_paise), "on cards, not paid yet", () => go("cards")]);
  }
  return <>
    <div className="filters">
      <div className="segmented" role="group" aria-label="Period">{PRESETS.map(([k, v]) => <button key={k} aria-pressed={f.preset === k} onClick={() => set({ ...f, preset: k, custom: [start, end] })}>{v}</button>)}</div>
      {f.preset === "custom" && <span className="row"><input type="date" aria-label="From" value={start} max={end} onChange={(e) => e.target.value && set({ ...f, custom: [e.target.value, end] })} />
        <input type="date" aria-label="To" value={end} min={start} onChange={(e) => e.target.value && set({ ...f, custom: [start, e.target.value] })} /></span>}
      <AccountSelect value={f.account} all="All accounts" onChange={(v) => set({ ...f, account: v })} />
      <div className="segmented" role="group" aria-label="Count card purchases">
        <button aria-pressed={f.basis === "spent"} title="Card purchases count on the day you bought them" onClick={() => set({ ...f, basis: "spent" })}>When spent</button>
        <button aria-pressed={f.basis === "paid"} title="Card purchases count when the bill was paid from your bank" onClick={() => set({ ...f, basis: "paid" })}>When paid</button></div>
    </div>
    <State q={s}>{c && <div className={"stats" + (s.loading ? " dim" : "")}>
      <div className="stat hero"><span>Spending</span><b>{inr(c.spend_paise)}</b><Delta now={c.spend_paise} before={p.spend_paise} upIsGood={false} /></div>
      <div className="stat"><span>Income</span><b>{inr(c.income_paise)}</b><Delta now={c.income_paise} before={p.income_paise} upIsGood /></div>
      <div className="stat"><span>Left over</span><b>{inr(c.net_paise)}</b><span className="delta">Income minus spending</span></div>
      <div className="stat"><span>Invested</span><b>{inr(c.investment_paise)}</b><span className="delta">Not counted as spending</span></div>
    </div>}</State>
    {!!notes.length && <ul className="notes">{notes.map(([n, t, fn]) => <li key={t}><button onClick={fn}><b>{n}</b> {t}</button></li>)}</ul>}
    <div className="cols">
      <Card title="Where it went" sub={`${day(start)} to ${day(end)}`}><State q={cats}>{cats.data?.length ? <Bars format={inr} rows={cats.data.map((r) => ({ key: r.category_id ?? 0, name: r.name, value: r.amount_paise, note: `${r.count} transactions` }))}
        onPick={(k) => drill({ category_id: k })} /> : <Empty>No spending in this period. <a href="#/imports">Import a statement</a></Empty>}</State></Card>
      <div className="stack">
        <Card title="By month" sub={months ? undefined : "Last 12 months"}><State q={trend}><Trend rows={trend.data ?? []} onPick={(m) => { const [y, mo] = m.split("-").map(Number); set({ ...f, preset: "custom", custom: [`${m}-01`, `${m}-${new Date(y, mo, 0).getDate()}`] }); }} /></State></Card>
        <Card title="Top merchants"><State q={shops}>{shops.data?.length ? <Bars format={inr} rows={shops.data.map((r) => ({ key: r.merchant_key, name: r.merchant, value: r.amount_paise, note: `${r.count} transactions` }))}
          onPick={(k) => k !== "?" && drill({ merchant_key: k })} /> : <Empty>Nothing yet.</Empty>}</State></Card>
        {!!tags.data?.length && <Card title="By tag"><Bars format={inr} rows={tags.data.map((r) => ({ key: r.tag_id, name: r.name, value: r.amount_paise }))} onPick={(k) => drill({ tag_id: k })} /></Card>}
        {!!rec.data?.series.length && <Card title="Recurring payments" sub={`About ${inr(rec.data.yearly_paise)} a year`} actions={<a href="#/planning">Manage</a>}>
          <table><tbody>{rec.data.series.slice(0, 6).map((r: any) => <tr key={r.id}><td>{r.name}</td><td className="sub">next {day(r.next_date)}</td><td className="num">{inr(r.amount_paise)}</td></tr>)}</tbody></table></Card>}
      </div>
    </div>
  </>;
}
