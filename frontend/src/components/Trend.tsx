import { BarChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef, useState } from "react";
import { compact, inr, month } from "../util";

echarts.use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);
type Row = { month: string; spend_paise: number; income_paise: number };

export function Trend({ rows, onPick }: { rows: Row[]; onPick: (month: string) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const [table, setTable] = useState(false);
  const [dark, setDark] = useState(matchMedia("(prefers-color-scheme: dark)").matches);
  const pick = useRef(onPick);
  pick.current = onPick;
  useEffect(() => {
    const m = matchMedia("(prefers-color-scheme: dark)"), f = () => setDark(m.matches);
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, []);
  useEffect(() => {
    if (!el.current || table) return;
    const css = getComputedStyle(document.documentElement), v = (n: string) => css.getPropertyValue(n).trim();
    const c = echarts.init(el.current);
    const ink = v("--muted"), font = getComputedStyle(document.body).fontFamily;
    const bar = (name: string, color: string, key: "spend_paise" | "income_paise") => ({
      name, type: "bar" as const, data: rows.map((r) => r[key]), barMaxWidth: 24, barGap: "10%",
      itemStyle: { color, borderRadius: [4, 4, 0, 0] as number[] },
    });
    c.setOption({
      animationDuration: 250, textStyle: { fontFamily: font }, grid: { left: 8, right: 8, top: 34, bottom: 4, containLabel: true },
      legend: { left: 0, top: 0, itemWidth: 10, itemHeight: 10, textStyle: { color: v("--text") } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: v("--hover") } }, backgroundColor: v("--surface"), borderColor: v("--line"),
        textStyle: { color: v("--text"), fontSize: 13 }, valueFormatter: (n: any) => inr(n) },
      xAxis: { type: "category", data: rows.map((r) => month(r.month)), axisTick: { show: false }, axisLine: { lineStyle: { color: v("--line") } }, axisLabel: { color: ink } },
      yAxis: { type: "value", splitLine: { lineStyle: { color: v("--line") } }, axisLabel: { color: ink, formatter: (n: number) => compact(n) } },
      series: [bar("Spending", v("--series-1"), "spend_paise"), bar("Income", v("--series-2"), "income_paise")],
    });
    c.on("click", (p) => pick.current(rows[p.dataIndex].month));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); c.dispose(); };
  }, [rows, table, dark]);
  return <>
    {table ? <div className="scroll"><table><thead><tr><th>Month</th><th className="num">Spending</th><th className="num">Income</th></tr></thead>
      <tbody>{rows.map((r) => <tr key={r.month}><td>{month(r.month)}</td><td className="num">{inr(r.spend_paise)}</td><td className="num">{inr(r.income_paise)}</td></tr>)}</tbody></table></div>
      : <div ref={el} className="chart" role="img" aria-label="Monthly spending and income. Use the table button for the figures." />}
    <button className="link" onClick={() => setTable(!table)}>{table ? "Show chart" : "Show as table"}</button>
  </>;
}
