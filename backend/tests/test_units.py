from datetime import date

import pytest

from app.ingest.normalize import (classify_kind, clean_ref, inr, merchant_key, parse_amount, parse_date, parse_narration, to_paise)
from app.ingest.sms.parser import classify


@pytest.mark.parametrize("text,want", [
    ("1,23,456.78", (12345678, None)), ("500.00 Cr", (50000, "credit")), ("₹ 20.5Dr", (2050, "debit")), ("(1,000)", (-100000, None)),
    ("-450", (-45000, None)), ("450.00-", (-45000, None)), ("+ ₹ 99.00", (9900, None)), (12.1, (1210, None)), ("", None), ("-", None)])
def test_amounts(text, want):
    assert parse_amount(text) == want


@pytest.mark.parametrize("bad", ["12/10/2026", "abc", "1.234", "(500", "12 34"])
def test_bad_amounts(bad):
    with pytest.raises(ValueError):
        parse_amount(bad)


def test_money_is_exact():
    assert to_paise("0.29") == 29 and to_paise(1.1) == 110
    assert inr(12345678) == "₹1,23,456.78" and inr(100) == "₹1" and inr(100000000) == "₹10,00,000"
    for bad in ("nan", "inf", "1.999", "x"):
        with pytest.raises(ValueError):
            to_paise(bad)


def test_dates_are_day_first():
    assert parse_date("03/04/2026") == date(2026, 4, 3)
    assert parse_date("3 Sept 2026") == date(2026, 9, 3)
    assert parse_date("01/10/2026 13:22:05") == date(2026, 10, 1)
    assert parse_date("31/02/2026") is None and parse_date("Total") is None


@pytest.mark.parametrize("text,payee,ref", [
    ("UPI/SWIGGY/412345678901/Payment", "SWIGGY", "412345678901"),
    ("UPI-RAVI KUMAR-RAVI@OKAXIS-UTIB0000001-412345678901-PAYMENT", "RAVI KUMAR", "412345678901"),
    ("UPI/412345678901/Payment/swiggy@ybl/YES BANK", "SWIGGY", "412345678901"),
    ("TO TRANSFER-UPI/DR/412345678901/SWIGGY/YESB/swiggy@ybl/Pay", "SWIGGY", "412345678901"),
    ("NEFT CR-HDFC0000001-ACME CORP-SALARY-HDFCN52026100112345", "ACME CORP", "HDFCN52026100112345"),
    ("POS 416021XXXXXX1234 AMAZON BANGALORE", "AMAZON", "")])
def test_narrations(text, payee, ref):
    n = parse_narration(text)
    assert merchant_key(n.payee) == payee and n.ref == ref


def test_refs():
    assert clean_ref("0000412345678901") == "412345678901" and clean_ref("000000") == "" and clean_ref("UPI-412345678901") == "412345678901"


@pytest.mark.parametrize("acc,direction,text,want", [
    ("bank", "debit", "UPI/CRED Club/412345678901/payment", ("transfer", "card_payment")),
    ("bank", "debit", "IB BILLPAY DR-HDFC4242 CREDIT CARD", ("transfer", "card_payment")),
    ("bank", "debit", "ATM WDL 1234 MG ROAD", ("transfer", "cash_withdrawal")),
    ("bank", "debit", "UPI/ZERODHA BROKING/412345678901", ("investment", "")),
    ("bank", "debit", "UPI/SACRED GAMES CAFE/412345678901", ("expense", "")),
    ("bank", "credit", "NEFT CR ACME SALARY", ("income", "")), ("bank", "credit", "REV-UPI/412345678901 refund", ("refund", "")),
    ("card", "credit", "NETBANKING TRANSFER 123", ("transfer", "card_payment")), ("card", "credit", "AMAZON MUMBAI", ("refund", "")),
    ("card", "debit", "EMI PRINCIPAL 02/12 CROMA", ("transfer", "emi_principal")), ("card", "debit", "EMI INTEREST 02/12", ("expense", "")),
    ("card", "credit", "SMARTEMI CONVERSION 12 MONTHS", ("transfer", "emi_conversion"))])
def test_kinds(acc, direction, text, want):
    assert classify_kind(acc, direction, text) == want


D = date(2026, 10, 5)


@pytest.mark.parametrize("sender,text,want", [
    ("VM-HDFCBK-S", "Spent Rs.450.00 On HDFC Bank Card 4242 At SWIGGY On 2026-10-05:20:11:00. Not You? Call 18002586161",
     dict(status="transaction", direction="debit", amount=45000, tail="4242", is_card=True, payee="SWIGGY")),
    ("AD-KOTAKB-S", "Sent Rs.200.00 from Kotak Bank AC X1111 to chaipoint@ybl on 05-10-26.UPI Ref 412345678901. Not you, kotak.com/fraud",
     dict(status="transaction", direction="debit", amount=20000, tail="1111", ref="412345678901", is_card=False)),
    ("JD-KOTAKB", "Received Rs.500.00 in your Kotak Bank AC X1111 from ravi@okaxis on 05-10-26.UPI Ref:412345678902.",
     dict(status="transaction", direction="credit", amount=50000)),
    ("VK-ICICIT-S", "ICICI Bank Acct XX789 debited for Rs 240.00 on 05-Oct-26; ZEPTO credited. UPI:412345678903. Call 18002662 for dispute.",
     dict(status="transaction", direction="debit", amount=24000, payee="ZEPTO", ref="412345678903")),
    ("AX-ATMSBI", "Dear Customer, Rs.2000 withdrawn at ATM S1BW from A/cX5678 on 05Oct26. Avl Bal Rs.12,345.67.",
     dict(status="transaction", direction="debit", amount=200000, balance=1234567, date=D)),
    ("VM-HDFCBK", "Txn of Rs.999 on HDFC Bank Card 4242 at NETFLIX declined due to insufficient limit.", dict(status="declined")),
    ("VM-HDFCBK", "Rs.649.00 will be debited from HDFC Bank Card 4242 on 08/10/26 for NETFLIX mandate.", dict(status="reminder", amount=64900, due_date=date(2026, 10, 8))),
    ("VM-HDFCBK", "HDFC Bank Credit Card XX4242 Statement: Total due: Rs.50,000.00 Min.due: Rs.2,500.00 Due date: 20-11-2026",
     dict(status="bill", amount=5000000, minimum_due=250000, due_date=date(2026, 11, 20)))])
def test_sms(sender, text, want):
    got = classify(sender, text, D)
    assert got and {k: getattr(got, k) for k in want} == want, got


@pytest.mark.parametrize("sender,text", [
    ("VM-HDFCBK", "123456 is your OTP for txn of Rs 450 on card 4242. Do not share it."),
    ("VM-HDFCBK", "OTP is 998877 for Rs.5000 at AMAZON on HDFC Bank card 4242"),
    ("VM-HDFCBK", "Congratulations! Pre-approved loan of Rs 5,00,000. Apply now!"),
    ("+919812345678", "I sent Rs 500 to your a/c X1111"), ("AD-SWIGGY", "Flat Rs 100 off! Order now")])
def test_sms_dropped(sender, text):
    assert classify(sender, text, D) is None
