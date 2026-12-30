"""Bank SMS -> facts. Text only; no database access here.

`classify` returns None for anything that must be dropped unseen (OTPs, promos,
non-bank senders), so callers never store or log it.
"""
import re
from dataclasses import dataclass
from datetime import date as Date

from ..normalize import clean_text, parse_date, to_paise

SENDERS = {  # sender id fragment -> institution
    r"HDFC": "HDFC", r"KOTAK": "Kotak", r"ICICI": "ICICI", r"SBI(CRD|CARD)?|ATMSBI|CBSSBI": "SBI", r"AXIS": "Axis",
    r"IDFC": "IDFC", r"INDUS": "IndusInd", r"YESB": "Yes", r"FEDB|FEDBNK": "Federal", r"PNB": "PNB", r"BOBTXN|BOBSMS|BOBCRD": "BOB",
    r"CANBNK": "Canara", r"AMEX": "Amex", r"RBL": "RBL", r"AUBANK": "AU", r"ONECRD": "OneCard",
}
_OTP = re.compile(r"\bOTP\b|one[- ]?time[- ]?pass|verification code|\bdo not share\b.*\bcode\b|\bCVV\b|\bPIN is\b|"
                  r"\bpassword\b.*\b(is|for)\b.*\d{4}|\b\d{4,8} is (your|the)\b", re.I)
_AMT = r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d{1,2})?)"
_TAIL = re.compile(r"(?:a/?c|acct|account|card|ac)\b\.?\s*(?:no\.?|number|ending(?: with| in)?|linked to)?\s*[:.]?\s*[X*x.]*\s*(\d{3,6})\b"
                   r"|[X*x]{1,}(\d{3,6})\b|ending\s*(?:with|in)?\s*(\d{4})", re.I)
_DEBIT = re.compile(r"\b(debited|spent|withdrawn|sent|paid|deducted|purchase|txn of|transaction of|used for|charged)\b", re.I)
_CREDIT = re.compile(r"\b(credited|received|deposited|refund(ed)?|reversed)\b", re.I)
_DECLINED = re.compile(r"\b(declined|failed|unsuccessful|could not be (processed|completed)|not (been )?(processed|completed)|insufficient)\b", re.I)
_FUTURE = re.compile(r"\b(will be|to be|is due|scheduled|upcoming|would be)\b.{0,40}\b(debited|deducted|charged|paid|presented|processed)?\b|"
                     r"\b(mandate|autopay|e-?mandate)\b.*\b(due|will be|on \d)|\bplease (pay|maintain|ensure)\b", re.I)
_REQUEST = re.compile(r"\b(has )?requested\b.*\b(money|payment|Rs|INR)|\bcollect request\b", re.I)
_BILL = re.compile(r"\b(statement|bill)\b.*\b(total|amount|amt|due)\b|\btotal (amt|amount)? ?due\b", re.I)
_BAL = re.compile(r"(?:avl\.?|avail(?:able)?|a/c|clear|updated|closing)?\s*\b(?:bal(?:ance)?)\b\.?\s*(?:is|:|-|in a/c \S+)?\s*(?:as on \S+\s*)?(?:is)?\s*"
                  + _AMT, re.I)
_LIMIT = re.compile(r"(?:avl|avail\w*)\.?\s*(?:credit)?\s*(?:lmt|limit)\D{0,6}" + _AMT, re.I)
_DATE = re.compile(r"\b(\d{1,2}[-/.](?:\d{1,2}|[A-Za-z]{3})[-/.]\d{2,4}|\d{1,2}[A-Za-z]{3}\d{2,4}|\d{4}-\d{2}-\d{2})\b")
_REF = re.compile(r"(?:ref(?:erence)?|UPI|RRN|UTR|IMPS|NEFT)\s*(?:ref)?\s*(?:no|id|number)?\.?\s*[:#-]?\s*([A-Z]{0,5}\d{9,18})", re.I)
_PAYEE = [
    re.compile(r"\bat\s+(.+?)(?=\s+on\s|\s+dt\s|\.\s|\.$|\s*[-(]|\s+avl|\s+not you|\s+using|\n|$)", re.I),
    re.compile(r"\b(?:to|towards|trf to|transfer to|paid to)\s+(?!your\b|a/?c\b|block\b|\d)(.+?)(?=\s+on\s|\s+via\s|\s+from\s|\s+ref|\s*[(.]|\s+UPI|\s+not you|\n|$)", re.I),
    re.compile(r"\b(?:from|by)\s+(?!your\b|a/?c\b|hdfc bank\b|kotak\b|icici bank\b|sbi\b|axis bank\b|\d)(.+?)(?=\s+on\s|\s+via\s|\s+ref|\s*[(.]|\s+UPI|\n|$)", re.I),
    re.compile(r";\s*([A-Za-z][^;.]+?)\s+credited", re.I),  # ICICI: "debited for Rs X on D; NAME credited."
    re.compile(r"\binfo\s*:?\s*(.+?)(?=\.\s|\.$|\n|$)", re.I),
]


@dataclass
class Sms:
    status: str               # transaction | declined | reminder | bill | review
    institution: str
    message: str = ""
    tail: str = ""
    amount: int | None = None
    direction: str = ""
    date: Date | None = None
    payee: str = ""
    ref: str = ""
    balance: int | None = None
    is_card: bool = False
    due_date: Date | None = None
    minimum_due: int | None = None


def institution(sender: str) -> str | None:
    core = re.sub(r"^[A-Z]{2}-|-[A-Z]$", "", sender.upper().strip())
    return next((name for rx, name in SENDERS.items() if re.search(rx, core)), None)


def is_secret(text: str) -> bool:
    return bool(_OTP.search(text))


def _date(s: str) -> Date | None:
    m = re.fullmatch(r"(\d{1,2})([A-Za-z]{3})(\d{2,4})", s)
    return parse_date(f"{m[1]}-{m[2]}-{m[3]}" if m else s)


def classify(sender: str, text: str, received: Date) -> Sms | None:
    bank = institution(sender)
    text = text.strip()
    if not bank or is_secret(text):
        return None
    flat = clean_text(text)
    tail = _TAIL.search(flat)
    tail_digits = next((g for g in tail.groups() if g), "") if tail else ""
    body = _LIMIT.sub(" ", _BAL.sub(" ", flat))
    amounts = re.findall(_AMT, body, re.I)
    verb = _DEBIT.search(body) or _CREDIT.search(body)
    if not amounts or not (tail_digits or verb):
        return None
    if not tail_digits and not re.search(r"\b(UPI|debited|credited|spent|due)\b", flat, re.I):
        return None  # "Loan of Rs 5,00,000 approved": an amount, but nothing happened to an account
    sms = Sms("review", bank, tail=tail_digits)
    sms.is_card = bool(re.search(r"\bcredit card\b|\bcard\b(?!.*\ba/?c\b)", flat, re.I)) and not re.search(r"\bdebit card\b", flat, re.I)
    if m := _BAL.search(flat):
        sms.balance = to_paise(m[1])
    try:
        sms.amount = to_paise(amounts[0])
    except ValueError:
        sms.amount = None
    found = [d for d in map(_date, _DATE.findall(flat)) if d]
    if _DECLINED.search(flat):
        sms.status, sms.message = "declined", "Payment did not go through"
        return sms
    if _BILL.search(flat) and re.search(r"\bdue\b", flat, re.I) and not re.search(r"\b(debited|spent|received)\b", flat, re.I):
        sms.status, sms.is_card = "bill", True
        if m := re.search(r"total[^₹]{0,25}?" + _AMT, flat, re.I):
            sms.amount = to_paise(m[1])
        if m := re.search(r"min[^₹]{0,25}?" + _AMT, flat, re.I):
            sms.minimum_due = to_paise(m[1])
        sms.due_date = max(found, default=None)
        return sms
    if _REQUEST.search(flat) or _FUTURE.search(flat) and not re.search(r"\b(has been|have been|was|is) (debited|credited)\b", flat, re.I):
        sms.status, sms.due_date = "reminder", max(found, default=None)
        sms.payee = _payee(body)
        return sms
    d, c = _DEBIT.search(body), _CREDIT.search(body)
    if not (d or c) or not sms.amount:
        sms.message = "Could not tell what happened"
        return sms
    # The verb nearest the start describes your account; a later one describes the other side.
    sms.direction = "debit" if d and (not c or d.start() < c.start()) else "credit"
    sms.date = min((x for x in found if abs((x - received).days) <= 7), key=lambda x: abs((x - received).days), default=received)
    if m := _REF.search(flat):
        sms.ref = m[1].upper()
    sms.payee = _payee(body)
    sms.status = "transaction"
    return sms


def _payee(body: str) -> str:
    for rx in _PAYEE:
        if m := rx.search(body):
            p = clean_text(m[1]).strip(" .,-:;")
            if p and re.search(r"[A-Za-z]{2}", p) and not re.match(r"^(rs|inr)\b", p, re.I):
                return p[:80]
    return ""
