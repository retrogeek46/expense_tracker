"""Maps any grid of cells (spreadsheet, HTML table or PDF table) to transactions.

A grid is a list of rows; a row is a list of str | number | date | None.
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .normalize import clean_ref, clean_text, parse_amount, parse_date

ROLES = ("date", "value_date", "narration", "ref", "debit", "credit", "amount", "drcr", "balance")

_SYNONYMS = {  # tested in order; first hit wins
    "value_date": r"^value ?(date|dt)",
    "date": r"^(txn|tran|trans|transaction|posting|post|purchase)?\.? ?(date|dt)\b|^date\b|^(transaction|txn) date",
    "drcr": r"^(dr|debit) ?/ ?(cr|credit)|^cr ?/ ?dr|^(txn|transaction|amount)? ?type$|^d ?/ ?c$|^billing ?amount ?sign$",
    "balance": r"balance|^bal\b",
    "debit": r"withdraw|^debit|\bdebits?\b|^dr\b|^paid out",
    "credit": r"deposit|^credit|\bcredits?\b|^cr\b|^paid in",
    "ref": r"ref|chq|cheque|\butr\b|^(txn|transaction|tran) ?(id|no)",
    "amount": r"amount|^amt\b|\bamt\b",
    "narration": r"narration|description|particulars|details|remarks|merchant|^transactions?$",
}


@dataclass
class Row:
    raw: list
    parsed: dict | None = None
    error: str = ""


@dataclass
class Statement:
    parser: str = ""
    rows: list[Row] = field(default_factory=list)
    opening: int | None = None
    closing: int | None = None
    period_start: date | None = None
    period_end: date | None = None
    meta: dict = field(default_factory=dict)
    mapping: dict | None = None
    needs_mapping: str = ""      # why we need help; empty when fine
    preview: list = field(default_factory=list)
    signature: str = ""
    chain_break: str = ""        # running balance does not follow
    chain_ok: bool = False


def jsonable(row: list) -> list:
    return [c.isoformat() if isinstance(c, (date, datetime)) else c for c in row]


def header_roles(row: list) -> dict[str, int]:
    roles: dict[str, int] = {}
    for i, cell in enumerate(row):
        if not isinstance(cell, str) or not cell.strip() or len(cell) > 45:
            continue
        text = re.sub(r"[^a-z0-9/ ]", " ", cell.lower())
        text = re.sub(r"\s+", " ", re.sub(r"\b(inr|rs|in)\b", " ", text)).strip()
        for role, rx in _SYNONYMS.items():
            if re.search(rx, text):
                if role == "drcr" and role in roles:
                    pass  # Kotak has two Dr/Cr columns; the first belongs to the amount
                elif role not in roles:
                    roles[role] = i
                break
    if "date" not in roles and "value_date" in roles:
        roles["date"] = roles.pop("value_date")
    if "debit" in roles and "credit" in roles:
        roles.pop("amount", None)
        roles.pop("drcr", None)
    elif "amount" not in roles and ("debit" in roles) != ("credit" in roles):
        roles.pop("debit", None)
        roles.pop("credit", None)
    return roles


def usable(roles: dict) -> bool:
    return "date" in roles and "narration" in roles and ("amount" in roles or {"debit", "credit"} <= roles.keys())


def find_header(grid: list[list]) -> tuple[int, dict] | None:
    for i, row in enumerate(grid[:120]):
        roles = header_roles(row)
        if usable(roles):
            return i, roles
    return None


def signature(header: list) -> str:
    return hashlib.sha256("|".join(clean_text(c).lower() for c in header).encode()).hexdigest()


def _cell(row, i):
    return row[i] if i is not None and i < len(row) else None


_SUMMARY = re.compile(r"^(sub ?)?total\b|grand total|^page \d|statement summary|\*{3,}|end of statement|^closing bal|^opening bal|"
                      r"^balance (b|c)/?f|brought forward|carried forward|^b/f|^c/f", re.I)


def map_grid(grid: list[list], account_type: str, profiles: dict[str, dict] | None = None,
             mapping: dict | None = None) -> Statement:
    """`mapping`: {header_row, columns: {role: index}, date_format?, sign?: debit_positive|credit_positive}"""
    st = Statement(parser="columns", preview=[jsonable(r) for r in grid[:40]])
    if mapping is None:
        for i, row in enumerate(grid[:120]):
            saved = (profiles or {}).get(signature(row))
            if saved:
                mapping = {**saved, "header_row": i}
                st.parser = "saved profile"
                break
    if mapping is None:
        found = find_header(grid)
        if not found:
            st.needs_mapping = "Could not find the date, description and amount columns."
            return st
        mapping = {"header_row": found[0], "columns": found[1]}
    cols, hdr = mapping["columns"], mapping["header_row"]
    st.mapping = mapping
    st.signature = signature(grid[hdr]) if 0 <= hdr < len(grid) else ""
    if not usable(cols):
        st.needs_mapping = "Date, description and amount (or debit + credit) columns are required."
        return st
    header_cells = [clean_text(c).lower() for c in grid[hdr]] if hdr >= 0 else []
    signs, plain = set(), 0

    for row in grid[hdr + 1:]:
        if not any(clean_text(c) for c in row):
            continue
        if [clean_text(c).lower() for c in row] == header_cells:
            continue  # header repeated on each page
        first_text = next((clean_text(c) for c in row if isinstance(c, str) and c.strip()), "")
        narration = clean_text(_cell(row, cols["narration"]))
        d = parse_date(_cell(row, cols["date"]), mapping.get("date_format"))
        amounts, err = {}, ""
        for role in ("debit", "credit", "amount", "balance"):
            if role in cols:
                try:
                    amounts[role] = parse_amount(_cell(row, cols[role]))
                except ValueError as e:
                    amounts[role] = None
                    err = err or f"{role}: {e}"
        if _SUMMARY.search(narration) or _SUMMARY.search(first_text):
            bal = amounts.get("balance")
            label = f"{first_text} {narration}"
            if bal and re.search(r"open|b/?f|brought", label, re.I) and st.opening is None:
                st.opening = _signed_balance(bal)
            elif bal and re.search(r"clos", label, re.I):
                st.closing = _signed_balance(bal)
            continue
        money = [amounts.get(r) for r in ("debit", "credit", "amount") if amounts.get(r) and amounts[r][0] != 0]
        date_text = clean_text(_cell(row, cols["date"]))
        if d is None and not money:
            # A wrapped description continues on the next line, in the description column only.
            others = [c for i, c in enumerate(row) if i not in (cols["narration"], cols.get("ref")) and clean_text(c)]
            if narration and not others and st.rows and st.rows[-1].parsed:
                prev = st.rows[-1]
                prev.parsed["narration"] = clean_text(prev.parsed["narration"] + " " + narration)
                prev.raw = prev.raw + jsonable(row)
            continue
        raw = jsonable(row)
        if d is None:
            if not narration and not date_text:
                continue  # totals line without a label
            st.rows.append(Row(raw, None, f"Unreadable date {date_text!r}"))
            continue
        if err or not money:
            if not err and amounts.get("balance") and st.opening is None and not st.rows:
                st.opening = _signed_balance(amounts["balance"])  # an unlabelled opening line
                continue
            st.rows.append(Row(raw, None, err or "No amount on this line"))
            continue
        if len(money) > 1:
            st.rows.append(Row(raw, None, "Both a debit and a credit amount"))
            continue
        direction = None
        value, marker = money[0]
        if "debit" in cols and "credit" in cols and "amount" not in cols:
            direction = "debit" if amounts.get("debit") and amounts["debit"][0] else "credit"
            if value < 0:  # a negative withdrawal is money coming back
                direction = "credit" if direction == "debit" else "debit"
        else:
            mark = clean_text(_cell(row, cols.get("drcr"))).lower()
            if mark[:1] in ("d", "c") or mark in ("-", "+"):
                direction = "debit" if mark[:1] in ("d", "-") else "credit"
            elif marker:
                direction = marker
            else:
                plain += 1
                signs.add(value < 0)
                neg_is_debit = mapping.get("sign", "debit_positive" if account_type == "card" else "credit_positive") == "credit_positive"
                direction = "debit" if (value < 0) == neg_is_debit else "credit"
        bal = amounts.get("balance")
        st.rows.append(Row(raw, {
            "date": d.isoformat(), "narration": narration, "ref": clean_ref(_cell(row, cols.get("ref"))),
            "amount": abs(value), "direction": direction,
            "balance": _signed_balance(bal) if bal else None}))

    good = [r for r in st.rows if r.parsed]
    if not good:
        st.needs_mapping = "The columns were found but no transactions could be read below them."
    elif account_type != "card" and "sign" not in mapping and plain and signs == {False}:
        # Every amount positive with no Dr/Cr marker: we would be guessing which way money moved.
        st.needs_mapping = "Amounts have no debit/credit marker. Tell me which column or sign means money going out."
    _check_chain(st, good)
    dates = [r.parsed["date"] for r in good]
    if dates:
        st.period_start = st.period_start or date.fromisoformat(min(dates))
        st.period_end = st.period_end or date.fromisoformat(max(dates))
    return st


def _signed_balance(b) -> int:
    v, mark = b
    return -abs(v) if mark == "debit" else v


def _check_chain(st: Statement, good: list[Row]):
    """With a running balance on every line, each row must follow from the one before."""
    p = [r.parsed for r in good]
    if not p or any(x["balance"] is None for x in p):
        return

    def delta(x):
        return x["amount"] if x["direction"] == "credit" else -x["amount"]

    def breaks(seq):
        return [b for a, b in zip(seq, seq[1:]) if a["balance"] + delta(b) != b["balance"]]

    fwd, back = breaks(p), breaks(p[::-1])
    seq, bad = (p, fwd) if len(fwd) <= len(back) else (p[::-1], back)  # some exports are newest first
    first_open = seq[0]["balance"] - delta(seq[0])
    if st.opening is None:
        st.opening = first_open
    elif st.opening != first_open:
        bad = [seq[0]] + bad
    if st.closing is None:
        st.closing = seq[-1]["balance"]
    st.chain_ok = not bad
    if bad:
        st.chain_break = f"Running balance does not follow at {bad[0]['date']} ({len(bad)} place(s)); a row may be missing or misread."
