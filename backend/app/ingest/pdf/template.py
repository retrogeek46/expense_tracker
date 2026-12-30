"""A template is data: how to recognise a bank and which labels it prints. Parsing itself is shared."""
import re
from dataclasses import dataclass, field

from ..grid import Statement
from ..normalize import parse_amount, parse_date

AMT = r"((?:₹|Rs\.?|INR)?\s*[-+]?\s*\d[\d,]*\.\d{2}\s*(?:Cr|Dr)?\b\.?)"
DATE = r"(\d{1,2}[/\-. ](?:\d{1,2}|[A-Za-z]{3,9})[/\-., ]+\d{2,4}|[A-Za-z]{3,9} \d{1,2}, \d{4})"
GAP = r"[\s:₹]*(?:\(?(?:Rs\.?|INR|₹)\)?)?[\s:]*"


@dataclass
class Template:
    name: str
    account_type: str
    detect: list[str]                  # all must appear
    labels: dict[str, str] = field(default_factory=dict)  # overrides of COMMON
    credit_marker: str = r"\bCr\.?$|^\+"
    skip: str = r"$^"


COMMON = {
    "opening": r"Opening Balance" + GAP + AMT,
    "closing": r"(?:Closing Balance|Balance as on [\w/ -]+)" + GAP + AMT,
    "period": r"(?:Statement Period|Period|From)\s*:?\s*(?:From)?\s*:?\s*" + DATE + r"\s*(?:to|To|TO|-|–)\s*:?\s*" + DATE,
}
CARD = {
    "previous_balance": r"(?:Previous Balance|Opening Balance|Previous Statement Dues|Last Statement Balance)" + GAP + AMT,
    "total_due": r"(?:Total Amount Due|Total Payment Due|Total Dues|Total Outstanding|Total Amount Payable)" + GAP + AMT,
    "minimum_due": r"(?:Minimum Amount Due|Minimum Payment Due|Min(?:imum)? Amt\.? Due)" + GAP + AMT,
    "due_date": r"(?:Payment Due Date|Due Date|Pay By)\s*:?\s*" + DATE,
    "statement_date": r"(?:Statement Date|Statement Generation Date|Bill Date)\s*:?\s*" + DATE,
    "period": COMMON["period"].replace("Statement Period|", "Statement Period|Billing Period|Billing Cycle|"),
}


def read_labels(text: str, st: Statement, account_type: str, template: Template | None = None) -> None:
    """Fill totals, balances and dates printed around the table."""
    labels = {**(CARD if account_type == "card" else COMMON), **(template.labels if template else {})}
    text = re.sub(r"[ \t]+", " ", text)

    def find(name):
        return re.search(labels[name], text, re.I) if name in labels else None

    def amount(name):
        m = find(name)
        if not m:
            return None
        try:
            v, mark = parse_amount(m[1])
        except (ValueError, TypeError):
            return None
        if account_type == "card":
            return -abs(v) if mark == "credit" else v  # a card balance is what you owe
        return -abs(v) if mark == "debit" else v

    if m := find("period"):
        a, b = parse_date(m[1]), parse_date(m[2])
        if a and b and a <= b:
            st.period_start, st.period_end = a, b
    if account_type == "card":
        for name in ("previous_balance", "total_due", "minimum_due"):
            if (v := amount(name)) is not None:
                st.meta[name] = v
        for name in ("due_date", "statement_date"):
            if (m := find(name)) and (d := parse_date(m[1])):
                st.meta[name] = d.isoformat()
        st.opening, st.closing = st.meta.get("previous_balance"), st.meta.get("total_due")
    else:
        opening, closing = amount("opening"), amount("closing")
        st.opening = opening if opening is not None else st.opening
        st.closing = closing if closing is not None else st.closing
