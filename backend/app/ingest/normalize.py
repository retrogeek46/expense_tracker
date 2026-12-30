"""Turn bank text into typed values. Pure functions only."""
import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

MAX_PAISE = 10**13

_AMOUNT = re.compile(
    r"^(?P<open>\()?\s*(?P<sign>[+-])?\s*(?:₹|rs\.?|inr|`)?\s*(?P<sign2>[+-])?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d{1,2})?|\.\d{1,2})\s*(?P<close>\))?\s*(?P<trail>-)?\s*(?P<drcr>cr|dr|c|d)?\.?$",
    re.I,
)


def to_paise(value) -> int:
    """Rupees (str/int/Decimal/float) -> paise. Raises ValueError on anything unclear."""
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"not an amount: {value!r}") from None
    if not d.is_finite():
        raise ValueError(f"not an amount: {value!r}")
    p = d * 100
    if p != p.to_integral_value():
        raise ValueError("amount has more than 2 decimals")
    if abs(p) > MAX_PAISE:
        raise ValueError("amount is too large")
    return int(p)


def rupees(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    return f"{sign}{abs(paise) // 100}.{abs(paise) % 100:02d}"


def inr(paise: int) -> str:
    """₹1,23,456.00 with lakh grouping, for messages."""
    whole, dec = rupees(abs(paise)).split(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return f"{'-' if paise < 0 else ''}₹{head + ',' if head else ''}{tail}" + (f".{dec}" if dec != "00" else "")


def parse_amount(cell) -> tuple[int, str | None] | None:
    """-> (signed paise, 'debit'|'credit'|None from a Dr/Cr marker), or None if blank."""
    if cell is None or cell == "":
        return None
    if isinstance(cell, bool):
        raise ValueError("not an amount")
    if isinstance(cell, (int, float)):
        return round(Decimal(str(cell)) * 100), None  # spreadsheets carry float noise
    text = str(cell).strip()
    if text in {"", "-", "--", "—", "NA", "N/A", "nil"}:
        return None
    m = _AMOUNT.match(text)
    if not m:
        raise ValueError(f"not an amount: {text!r}")
    paise = to_paise(m["num"])
    if bool(m["open"]) != bool(m["close"]):
        raise ValueError(f"unbalanced bracket: {text!r}")
    if m["open"] or "-" in (m["sign"], m["sign2"]) or m["trail"]:
        paise = -paise
    mark = (m["drcr"] or "").lower()[:1]
    return paise, {"c": "credit", "d": "debit"}.get(mark)


_DATE_FORMATS = [
    "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%Y/%m/%d",
    "%d %b %Y", "%d %b %y", "%d-%b-%Y", "%d-%b-%y", "%d/%b/%Y", "%d/%b/%y", "%d %B %Y", "%d-%B-%Y",
    "%b %d, %Y", "%B %d, %Y", "%d %b, %Y", "%d %B, %Y",
]
_TIME = re.compile(r"[\s|,T]+\d{1,2}:\d{2}(:\d{2})?(\.\d+)?\s*([ap]m)?$", re.I)


def parse_date(cell, fmt: str | None = None) -> date | None:
    if isinstance(cell, datetime):
        return cell.date()
    if isinstance(cell, date):
        return cell
    text = re.sub(r"\s+", " ", str(cell or "")).strip()
    if not text:
        return None
    text = _TIME.sub("", text).strip(" |,")
    text = re.sub(r"\bSept\b", "Sep", text, flags=re.I)
    for f in [fmt] if fmt else _DATE_FORMATS:  # day first, always: Indian statements
        try:
            d = datetime.strptime(text, f).date()
        except ValueError:
            continue
        if 1990 <= d.year <= 2100:
            return d
    return None


# --- narration -----------------------------------------------------------------

_VPA = re.compile(r"[A-Za-z0-9._\-]{2,}@[A-Za-z][A-Za-z0-9]{1,}")
_RRN = re.compile(r"(?<!\d)\d{12}(?!\d)")
_UTR = re.compile(r"\b[A-Z]{4}[A-Z0-9]?\d{10,17}\b")
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$|^[A-Z]{4}0\w*$")
_NOISE = {
    "UPI", "DR", "CR", "NEFT", "IMPS", "RTGS", "P2A", "P2M", "P2P", "PAYMENT", "PAY", "PAYMENT FROM PHONE",
    "PAY TO", "SENT USING", "COLLECT", "TO TRANSFER", "BY TRANSFER", "TRANSFER", "INB", "MB", "IB", "NA", "NO REMARKS",
    "MOB", "REV", "UPI INTENT", "SENT", "PAID VIA", "FT", "ACH", "D", "C", "NACH", "ECOM", "PUR", "VPS", "OUT", "IN",
}
_BANKISH = re.compile(
    r"\bBANK\b|^(YESB|HDFC|ICIC|SBIN|UTIB|KKBK|AXIS|PYTM|YES|SBI|ICICI|KOTAK|IDFB|IDFC|PUNB|BARB|CNRB|UBIN|AIRP|INDB|FDRL|RATN)$"
)
_CITY = re.compile(
    r"\s+(BANGALORE|BENGALURU|MUMBAI|DELHI|NEW DELHI|GURGAON|GURUGRAM|NOIDA|PUNE|CHENNAI|HYDERABAD|KOLKATA|AHMEDABAD|"
    r"JAIPUR|KOCHI|GOA|INDIA|IN|KA|MH|DL|HR|UP|TN|TS|WB|GJ)$"
)


@dataclass
class Narration:
    text: str
    channel: str = ""
    payee: str = ""
    vpa: str = ""
    ref: str = ""


def clean_text(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def parse_narration(text: str, ref: str = "") -> Narration:
    text = clean_text(text)
    up = text.upper()
    n = Narration(text=text)
    m = re.search(r"\b(UPI|IMPS|NEFT|RTGS|POS|NACH|ACH|ATM|ATW|NWD|ECOM)\b", up)
    n.channel = m[1] if m else ""
    # An @ handle can contain '-', which HDFC also uses as a separator, so take the last piece.
    v = _VPA.search(text)
    if v:
        local, host = v[0].rsplit("@", 1)
        if up.startswith("UPI-") and "-" in local:
            local = local.rsplit("-", 1)[-1]
        n.vpa = f"{local}@{host}".lower()
    bank_ref = clean_ref(ref)
    if n.channel in {"UPI", "IMPS", "NEFT", "RTGS"}:
        r = _RRN.search(text) or _UTR.search(up)
        n.ref = r[0] if r else bank_ref
        sep = "/" if text.count("/") >= 2 else "-"
        for part in (p.strip() for p in text.split(sep)):
            key = re.sub(r"\s+(DR|CR)$", "", re.sub(r"[^A-Z0-9 &.']", " ", part.upper()).strip())
            if (not key or key in _NOISE or "@" in part or _IFSC.match(key) or _BANKISH.search(key)
                    or re.search(r"\d{5,}", key) or not re.search(r"[A-Z]{2}", key)
                    or re.match(r"^(TO|BY) TRANSFER", key)):
                continue
            n.payee = part
            break
        if not n.payee and n.vpa:
            local = n.vpa.split("@")[0]
            n.payee = "" if re.fullmatch(r"\+?\d+", local) else re.sub(r"[._\-\d]+", " ", local).strip()
    else:
        n.ref = bank_ref
        p = re.sub(r"^(POS|ECOM|PCD|VPS|PUR)[/\s-]*", "", up)
        p = re.sub(r"\b\d{4,6}[X*]+\d{4}\b", " ", p)
        n.payee = p
    return n


def clean_ref(ref) -> str:
    r = re.sub(r"\s+", "", str(ref or "")).strip("'-").upper()
    if r.endswith(".0"):
        r = r[:-2]
    r = re.sub(r"^(UPI|IMPS|NEFT)-", "", r)
    digits = r.lstrip("0")
    if len(digits) < 6 or not re.search(r"\d{4}", r):
        return ""  # 0, 000000, blank: not a usable identity
    # Some banks pad the 12 digit UPI reference with leading zeros.
    return digits if r.isdigit() and len(r) > 12 and len(digits) <= 12 else r


def merchant_key(name: str) -> str:
    k = re.sub(r"[^A-Z0-9& ]", " ", name.upper())
    k = re.sub(r"\b[A-Z]*\d{3,}[A-Z0-9]*\b", " ", k)
    k = re.sub(r"\b(PVT|PRIVATE|LTD|LIMITED|LLP|INC|TECHNOLOGIES|WWW|COM|HTTPS?)\b", " ", k)
    k = re.sub(r"\s+", " ", k).strip()
    for _ in range(2):
        k = _CITY.sub("", k)
    return k[:120]


def narration_key(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def fingerprint(d: date, amount: int, direction: str, narration: str) -> str:
    return hashlib.sha256(f"{d}|{amount}|{direction}|{narration_key(narration)}".encode()).hexdigest()


def ref_key(ref: str, amount: int, direction: str) -> str:
    return f"{ref}|{amount}|{direction}" if ref else ""


# --- kind ----------------------------------------------------------------------

_CARD_PAY_BANK = re.compile(
    r"\bCRED\b|\bCRED ?CLUB\b|CREDCLUB|CRED\.CLUB|\bCREDIT ?CARD\b|\bCC ?(PAYMENT|BILL|PMT|PAY|\d{4,})|\bCCPAY|"
    r"\bCARD ?(PAYMENT|BILL)\b|\bCC\b.*AUTOPAY|AUTOPAY.*\bCC\b|BILL ?PAY.*CARD|\bCRDT CARD\b", re.I)
_CARD_PAY_CARD = re.compile(
    r"\bPAYMENT\b|\bPYMT\b|AUTO ?PAY|\bAUTO ?DEBIT\b|\bNEFT\b|\bIMPS\b|\bBPPY\b|\bBBPS\b|NET ?BANKING|\bTHANK YOU\b", re.I)
_ATM = re.compile(r"\bATM\b.*\b(WDL|WITHDRAWAL|CASH|WD)\b|\bATW\b|\bNWD\b|\bEAW\b|\bCASH WITHDRAWAL\b|\bATM[ -/]|\bCASH WDL\b", re.I)
_INVEST = re.compile(
    r"\bZERODHA\b|\bGROWW\b|\bKUVERA\b|\bUPSTOX\b|\bMUTUAL FUND\b|\bBSE STAR\b|\bINDIAN CLEARING CORP|\bICCL\b|\bNPS\b|"
    r"\bPPF\b|\bSIP\b|\bFIXED DEPOSIT\b|\bFD BOOKED\b|\bTERM DEPOSIT\b|\bRD INSTAL|\bCAMS\b|\bNSE CLEARING\b|\bSMALLCASE\b", re.I)
_REFUND = re.compile(r"\bREFUND|\bREVERSAL\b|\bREVERSED\b|\bCASH ?BACK\b|\bREV-?UPI\b|\bCHARGEBACK\b|\bUPI-?REV", re.I)
_SELF = re.compile(r"\bSELF\b|\bOWN ACCOUNT\b|\bOWN A/?C\b", re.I)
_EMI = re.compile(r"\bEMI\b|\bSMART ?EMI\b|\bSMARTEMI\b", re.I)
_PRINCIPAL = re.compile(r"\bPRIN(CIPAL)?\b", re.I)
_INTEREST = re.compile(r"\bINT(EREST)?\b|\bGST\b|\bFEE\b|\bCHARGES?\b|\bPROC", re.I)


def classify_kind(account_type: str, direction: str, narration: str) -> tuple[str, str]:
    """-> (kind, transfer_type) from what the bank printed."""
    t = narration
    if account_type == "card":
        if direction == "debit":
            if _EMI.search(t) and _PRINCIPAL.search(t) and not _INTEREST.search(t):
                return "transfer", "emi_principal"
            return "expense", ""
        if _REFUND.search(t):
            return "refund", ""
        if _EMI.search(t):
            return "transfer", "emi_conversion"
        return ("transfer", "card_payment") if _CARD_PAY_CARD.search(t) else ("refund", "")
    if account_type == "cash":
        return ("expense", "") if direction == "debit" else ("income", "")
    if direction == "debit":
        if _ATM.search(t):
            return "transfer", "cash_withdrawal"
        if _CARD_PAY_BANK.search(t):
            return "transfer", "card_payment"
        if _INVEST.search(t):
            return "investment", ""
        if _SELF.search(t):
            return "transfer", "self"
        return "expense", ""
    if _REFUND.search(t):
        return "refund", ""
    if _INVEST.search(t):
        return "investment", ""
    if _SELF.search(t):
        return "transfer", "self"
    return "income", ""
