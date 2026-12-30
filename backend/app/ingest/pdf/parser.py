"""PDF statements. Three strategies feed the same column mapper; the one that reconciles best wins.

1. ruled tables   - real cell borders
2. word columns   - position words under the header they line up with
3. card lines     - "date description amount [Cr]" with no usable header
"""
import io
import re

import pdfplumber
import pikepdf

from ..detect import IngestError
from ..grid import Row, Statement, header_roles, map_grid, usable
from ..normalize import clean_text, parse_amount, parse_date
from . import axis, hdfc, icici, kotak, sbi
from .template import Template, read_labels

TEMPLATES: list[Template] = kotak.TEMPLATES + hdfc.TEMPLATES + icici.TEMPLATES + sbi.TEMPLATES + axis.TEMPLATES
MAX_PAGES = 200


class PasswordNeeded(IngestError):
    pass


def unlock(data: bytes, passwords: list[str]) -> bytes:
    for pw in ["", *[p for p in passwords if p]]:
        try:
            with pikepdf.open(io.BytesIO(data), password=pw) as pdf:
                if not pdf.is_encrypted:
                    return data
                out = io.BytesIO()
                pdf.save(out, encryption=False)
                return out.getvalue()
        except pikepdf.PasswordError:
            continue
        except pikepdf.PdfError as e:
            raise IngestError("This PDF is damaged and could not be opened.") from e
    raise PasswordNeeded("This PDF needs a password. Enter it, or save it on the account."
                         if not any(passwords) else "The PDF password is not correct.")


def pick_template(text: str, account_type: str) -> Template | None:
    for t in TEMPLATES:
        if t.account_type == account_type and all(re.search(rx, text, re.I) for rx in t.detect):
            return t
    return None


def parse(data: bytes, account_type: str, passwords: list[str], profiles: dict) -> Statement:
    data = unlock(data, passwords)
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                raise IngestError(f"This PDF has more than {MAX_PAGES} pages.")
            texts, ruled, lines = [], [], []
            for page in pdf.pages:
                texts.append(page.extract_text() or "")
                for table in page.extract_tables():
                    ruled += [[clean_text(c) for c in row] for row in table]
                lines += _lines(page)
                page.close()
    except IngestError:
        raise
    except Exception as e:
        raise IngestError(f"This PDF could not be read ({type(e).__name__}).") from e
    text = "\n".join(texts)
    if len(re.sub(r"\s", "", text)) < 40:
        raise IngestError("This PDF has no text, so it is probably a scan. Download the e-statement or an Excel export instead.")

    template = pick_template(text, account_type)
    candidates: list[Statement] = []
    for name, grid in (("ruled table", ruled), ("word columns", _word_grid(lines))):
        if grid:
            st = map_grid(grid, account_type, profiles)
            st.parser = name
            candidates.append(st)
    if account_type == "card":
        candidates.append(_card_lines(lines, template))
    for st in candidates:
        read_labels(text, st, account_type, template)

    def score(st):
        good = sum(1 for r in st.rows if r.parsed)
        return (not st.needs_mapping and good > 0, balances(st, account_type) == 0 or st.chain_ok,
                good - 2 * sum(1 for r in st.rows if r.error))

    best = max(candidates, key=score, default=None)
    if best is None or not any(r.parsed for r in best.rows):  # nothing usable
        raise IngestError("No transactions were found in this PDF. Try the bank's Excel export, or run the inspect "
                          "command to get a masked layout to share.")
    best.parser = f"{template.name if template else 'generic'} / {best.parser}"
    return best


def balances(st: Statement, account_type: str) -> int | None:
    """0 when opening + movements = closing; None when it cannot be checked."""
    if st.opening is None or st.closing is None:
        return None
    net = sum(r.parsed["amount"] * (1 if r.parsed["direction"] == "credit" else -1) for r in st.rows if r.parsed)
    return (st.opening - net - st.closing) if account_type == "card" else (st.opening + net - st.closing)


def _lines(page) -> list[list[dict]]:
    out: list[list[dict]] = []
    for w in sorted(page.extract_words(x_tolerance=1.5, keep_blank_chars=False), key=lambda w: (round(w["top"]), w["x0"])):
        if out and abs(out[-1][0]["top"] - w["top"]) < 3:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w["x0"]) for line in out]


def _phrases(line: list[dict], gap: float = 7) -> list[dict]:
    """Join words separated by an ordinary space into cells."""
    out: list[dict] = []
    for w in line:
        if out and w["x0"] - out[-1]["x1"] < gap:
            out[-1]["text"] += " " + w["text"]
            out[-1]["x1"] = w["x1"]
        else:
            out.append({k: w[k] for k in ("text", "x0", "x1", "top")})
    return out


def _word_grid(lines) -> list[list]:
    header = roles = None
    grid: list[list] = []
    for line in lines:
        cells = _phrases(line)
        r = header_roles([c["text"] for c in cells])
        if usable(r):
            header, roles = cells, r
            grid.append([c["text"] for c in cells])
            continue
        if not header:
            continue
        row = [""] * len(header)
        numeric = {i for role, i in roles.items() if role in ("debit", "credit", "amount", "balance")}
        narr = roles["narration"]
        for c in _split_leading_date(line):
            is_num = _is_amount(c["text"])
            if is_num:
                # Amounts are right aligned: compare right edges and centres with numeric headers only.
                i = min(numeric, key=lambda k: min(abs(header[k]["x1"] - c["x1"]),
                                                   abs((header[k]["x0"] + header[k]["x1"]) / 2 - (c["x0"] + c["x1"]) / 2)))
                right = max(header[narr]["x1"], header[narr]["x0"] + 20)
                if c["x1"] < min(header[k]["x0"] for k in numeric) - 60 and c["x0"] > header[narr]["x0"] - 5 and c["x0"] < right + 150:
                    i = narr  # a number inside the description
            else:
                left = [k for k in range(len(header)) if header[k]["x0"] <= c["x0"] + 4 and k not in numeric]
                i = max(left, key=lambda k: header[k]["x0"]) if left else 0
                if re.fullmatch(r"(cr|dr)\.?", c["text"], re.I) and numeric:
                    i = min(numeric, key=lambda k: abs(header[k]["x1"] - c["x1"]))
            row[i] = f"{row[i]} {c['text']}".strip()
        grid.append(row)
    return grid


def _split_leading_date(line) -> list[dict]:
    """Phrases, but keep a leading date and trailing amounts apart from the text beside them."""
    words, out = list(line), []
    for n in (4, 3, 2, 1):
        head = " ".join(w["text"] for w in words[:n])
        if len(words) >= n and parse_date(head):
            out.append({**words[0], "text": head, "x1": words[n - 1]["x1"]})
            words = words[n:]
            break
    run: list[dict] = []
    for w in words:
        if _is_amount(w["text"]):
            out += _phrases(run)
            run = []
            out.append(dict(w))
        else:
            run.append(w)
    return out + _phrases(run)


def _is_amount(text: str) -> bool:
    if not re.search(r"\d[\d,]*\.\d{2}", text):
        return False
    try:
        return parse_amount(text) is not None
    except ValueError:
        return False


_LINE_AMT = re.compile(r"(?P<amt>[-+]?\s*(?:₹|Rs\.?|`)?\s*\d[\d,]*\.\d{2})\s*(?P<mark>Cr|Dr|C|D|M)?\.?$", re.I)


def _card_lines(lines, template: Template | None) -> Statement:
    st = Statement(parser="card lines")
    credit = re.compile(template.credit_marker if template else r"\bCr\.?$|^\+", re.I)
    skip = re.compile(template.skip if template else r"$^", re.I)
    for line in lines:
        text = " ".join(w["text"] for w in line)
        if skip.search(text):
            continue
        words, d, used = [w["text"] for w in line], None, 0
        for n in (4, 3, 2, 1):
            if len(words) > n and (d := parse_date(" ".join(words[:n]))):
                used = n
                break
        if not d:
            continue
        rest = " ".join(words[used:])
        rest = re.sub(r"^[|\s]*\d{1,2}:\d{2}(:\d{2})?\s*", "", rest)
        m = _LINE_AMT.search(rest)
        if not m:
            continue
        desc = clean_text(rest[:m.start()].strip(" |"))
        desc = re.sub(r"\s[+-]?\s?\d{1,5}$", "", desc)  # reward points column
        if not desc or re.match(r"^(to|-)\s", desc, re.I):
            continue
        value, mark = parse_amount(m["amt"])
        tail = f"{m['amt'].strip()} {m['mark'] or ''}".strip()
        is_credit = bool(credit.search(tail)) or value < 0
        st.rows.append(Row([text], {"date": d.isoformat(), "narration": desc, "ref": "", "amount": abs(value),
                                    "direction": "credit" if is_credit else "debit", "balance": None}))
    dates = [r.parsed["date"] for r in st.rows]
    if dates:
        st.period_start, st.period_end = parse_date(min(dates)), parse_date(max(dates))
    return st


def inspect(data: bytes, passwords: list[str]) -> str:
    """Layout with contents masked: letters -> x, digits -> 9. Only layout vocabulary is kept."""
    keep = re.compile(r"^(date|narration|description|particulars|details|transaction|txn|value|chq|ref|no|debit|credit|"
                      r"withdrawal|deposit|amount|amt|balance|opening|closing|total|due|minimum|payment|statement|period|"
                      r"previous|purchase|purchases|dr|cr|from|to|page|of|rs|inr|limit|points)[.:/()]*$", re.I)
    out = []
    with pdfplumber.open(io.BytesIO(unlock(data, passwords))) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            out.append(f"--- page {i} ({page.width:.0f}x{page.height:.0f}, {len(page.extract_tables())} ruled tables)")
            for line in _lines(page):
                out.append("  ".join(
                    f"[{w['x0']:.0f}-{w['x1']:.0f}]" + (w["text"] if keep.match(w["text"]) else
                                                         re.sub(r"[^\W\d_]", "x", re.sub(r"\d", "9", w["text"])))
                    for w in line))
    return "\n".join(out)
