import { useEffect, useState } from "react";

export function inr(paise: number | null | undefined, decimals = false): string {
  if (paise == null) return "–";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: decimals ? 2 : 0, maximumFractionDigits: decimals ? 2 : 0 })
    .format(paise / 100);
}
export function compact(paise: number): string {
  const r = Math.abs(paise) / 100, s = paise < 0 ? "-" : "";
  const f = (n: number) => String(+n.toFixed(n < 10 ? 1 : 0));
  return s + "₹" + (r >= 1e7 ? f(r / 1e7) + "Cr" : r >= 1e5 ? f(r / 1e5) + "L" : r >= 1e4 ? f(r / 1e3) + "K" : Math.round(r).toLocaleString("en-IN"));
}
const local = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
export const todayIso = () => local(new Date());
export const day = (iso?: string | null) => iso ? new Date(iso + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "–";
export const month = (m: string) => new Date(m + "-01T00:00").toLocaleDateString("en-IN", { month: "short", year: "2-digit" });

export function range(preset: string): [string, string] {
  const n = new Date(), y = n.getFullYear(), m = n.getMonth();
  const span = (a: Date, b: Date): [string, string] => [local(a), local(b)];
  switch (preset) {
    case "last": return span(new Date(y, m - 1, 1), new Date(y, m, 0));
    case "3m": return span(new Date(y, m - 2, 1), new Date(y, m + 1, 0));
    case "12m": return span(new Date(y, m - 11, 1), new Date(y, m + 1, 0));
    case "fy": { const s = m >= 3 ? y : y - 1; return span(new Date(s, 3, 1), new Date(s + 1, 2, 31)); }
    default: return span(new Date(y, m, 1), new Date(y, m + 1, 0));
  }
}

/** Routes look like #/transactions?category_id=3 */
export function useRoute() {
  const read = () => {
    const [path, query] = (location.hash.slice(2) || "dashboard").split("?");
    return { path, query: Object.fromEntries(new URLSearchParams(query)) as Record<string, string> };
  };
  const [r, set] = useState(read);
  useEffect(() => {
    const f = () => set(read());
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);
  return r;
}
export const go = (path: string, query: Record<string, unknown> = {}) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  location.hash = "/" + path + (p.size ? "?" + p : "");
};
