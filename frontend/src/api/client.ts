import { useCallback, useEffect, useRef, useState } from "react";

let csrf = "";
export const setCsrf = (t: string) => { csrf = t; };
export class ApiError extends Error {
  constructor(public status: number, message: string, public detail: any) { super(message); }
}

function explain(detail: any): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => `${d.field ? d.field + ": " : ""}${d.message}`).join("; ");
  return detail?.message ?? "Something went wrong";
}

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  const res = await fetch("/api/v1" + path, {
    method,
    headers: { ...(method === "GET" ? {} : { "X-CSRF-Token": csrf }), ...(body && !form ? { "Content-Type": "application/json" } : {}) },
    body: form ? (body as FormData) : body ? JSON.stringify(body) : undefined,
  }).catch(() => { throw new ApiError(0, "Cannot reach the server", null); });
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && path !== "/login" && path !== "/session") window.dispatchEvent(new Event("logged-out"));
    throw new ApiError(res.status, explain(data?.detail), data?.detail);
  }
  return data as T;
}

export const qs = (o: Record<string, unknown>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? "?" + s : "";
};

/** Loads `path`, keeps the old data on screen while reloading, and ignores answers that arrive out of order. */
export function useGet<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    if (!path) return;
    const me = ++seq.current;
    setLoading(true);
    try {
      const d = await api<T>("GET", path);
      if (me === seq.current) { setData(d); setError(""); }
    } catch (e: any) {
      if (me === seq.current) setError(e.message);
    } finally {
      if (me === seq.current) setLoading(false);
    }
  }, [path]);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload };
}

export type Txn = {
  id: number; account_id: number; date: string; amount: string; amount_paise: number; direction: "debit" | "credit"; narration: string;
  merchant: string; merchant_key: string; vpa: string; ref: string; kind: string; transfer_type: string; category_id: number | null;
  category_source: string; category_confidence: number | null; notes: string; source: string; provisional: boolean; import_id: number | null;
  emi_plan_id: number | null; version: number; deleted: boolean; tags: string[]; confidence: number | null; needs_review: boolean;
  tag_details: { name: string; source: string; confidence: number }[];
  splits: { category_id: number | null; amount: string; amount_paise: number; note: string }[];
};
export type Account = { id: number; name: string; type: "bank" | "card" | "cash"; institution: string; last4: string; archived: boolean;
  has_pdf_password: boolean; transaction_count: number };
export type Category = { id: number; name: string; type: string; parent_id: number | null };
