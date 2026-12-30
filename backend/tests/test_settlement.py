"""Any bank account paying any card: open the payment and see what it bought.

Most cases use one example pair; test_any_* prove nothing depends on which banks they are."""
import pytest
import samples as s

OCT = [("03/10/2026", "SWIGGY BANGALORE", -5000.0), ("08/10/2026", "AMAZON MUMBAI", -25000.0), ("15/10/2026", "INDIGO GURGAON", -20500.0),
       ("20/10/2026", "AMAZON MUMBAI", 500.0)]                       # ₹500 refund -> ₹50,000 due
NOV = [("05/11/2026", "NETBANKING TRANSFER", 50000.0), ("09/11/2026", "ZOMATO", -700.0)]
BANK = [("01/11/2026", "NEFT CR-HDFC0000001-ACME CORP-SALARY-HDFCN52026110112345", "", 150000.0),
        ("05/11/2026", "IB BILLPAY DR-HDFC4242 CREDIT CARD", "", -50000.0), ("06/11/2026", "UPI/BLINKIT/412345678901/x", "", -300.0)]


def load(api, kotak, hdfc, order="cob", bank=BANK, oct_=OCT, nov=NOV):
    files = {"c": (hdfc, "oct.csv", s.card_csv(oct_, 0)), "b": (kotak, "bank.csv", s.kotak_csv(bank)),
             "n": (hdfc, "nov.csv", s.card_csv(nov, -sum(r[2] for r in oct_), "20/12/2026", "30/11/2026"))}
    out = {}
    for k in order.replace("o", "n"):
        out[k] = api.upload(*files[k])[0]
        assert out[k]["status"] == "committed", out[k]
    return out


def payment(api, amount="50000.00"):
    return next(t for t in api.txns(direction="debit") if t["amount"] == amount and t["narration"].startswith(("IB", "UPI/CRED")))


def settle(api, t):
    return api("GET", f"/transactions/{t['id']}/settlement")


@pytest.mark.parametrize("order", ["cnb", "bcn", "ncb", "nbc"])
def test_full_payment_any_order(api, kotak, hdfc, order):
    load(api, kotak, hdfc, order)
    v = settle(api, payment(api))
    assert v["status"] == "complete" and v["allocated_paise"] == 5000000 and v["carried_forward_paise"] == 0
    paid = {i["transaction"]["merchant"]: i["paid_paise"] for i in v["items"]}
    assert paid == {"Swiggy": 500000, "Amazon": 2450000, "IndiGo": 2050000}
    assert sum(c["amount_paise"] for c in v["by_category"]) == 5000000
    assert {i["statement_end"] for i in v["items"]} == {"2026-10-31"}
    # Counted once, in both views.
    assert api.summary()["current"]["spend_paise"] == 5000000 + 70000 + 30000
    assert api.summary(basis="paid")["current"]["spend_paise"] == 5000000 + 30000  # Zomato is not paid yet
    assert api.summary()["unpaid_card_paise"] == 70000
    nov = api.summary("2026-11-01", "2026-11-30", "paid")["current"]
    assert nov["spend_paise"] == 5030000 and nov["net_paise"] == 15000000 - 5030000
    assert api.by_cat("2026-11-01", "2026-11-30", "paid") == {"Food & Dining": 500000, "Shopping": 2450000, "Travel": 2050000, "Groceries": 30000}
    st = {x["period_end"]: x for x in api("GET", "/card-statements")}
    assert st["2026-10-31"]["status"] == "paid" and st["2026-11-30"]["status"] == "unpaid" and st["2026-10-31"]["difference_paise"] == 0
    assert api("GET", "/reconciliation/issues") == []


def test_part_payment(api, kotak, hdfc):
    load(api, kotak, hdfc, bank=[("05/11/2026", "UPI/CRED Club/412345678909/cc", "", -20000.0)], nov=[("05/11/2026", "PAYMENT RECEIVED", 20000.0)])
    v = settle(api, payment(api, "20000.00"))
    assert {i["transaction"]["merchant"]: i["paid_paise"] for i in v["items"]} == {"Swiggy": 500000, "Amazon": 1500000}
    st = next(x for x in api("GET", "/card-statements") if x["period_end"] == "2026-10-31")
    assert st["status"] == "part_paid" and st["unpaid_paise"] == 3000000
    assert api.summary(basis="paid")["current"]["spend_paise"] == 2000000


def test_overpayment_carries_forward(api, kotak, hdfc):
    load(api, kotak, hdfc, bank=[("05/11/2026", "IB BILLPAY DR-HDFC4242 CREDIT CARD", "", -51000.0)],
         nov=[("05/11/2026", "NETBANKING TRANSFER", 51000.0), ("09/11/2026", "ZOMATO", -700.0)])
    v = settle(api, payment(api, "51000.00"))
    assert v["allocated_paise"] == 5070000 and v["carried_forward_paise"] == 30000
    assert v["items"][-1]["transaction"]["merchant"] == "Zomato" and v["items"][-1]["statement_end"] == "2026-11-30"


def test_two_accounts_one_bill(api, kotak, hdfc):
    icici = api.account("ICICI", "bank", "ICICI", "2222")
    load(api, kotak, hdfc, bank=[("04/11/2026", "IB BILLPAY DR-HDFC4242 CREDIT CARD", "", -30000.0)],
         nov=[("04/11/2026", "NETBANKING TRANSFER", 30000.0), ("06/11/2026", "PAYMENT RECEIVED", 20000.0)])
    b = api.txn(icici, "2026-11-06", 20000, "BILLPAY CREDIT CARD 4242")
    a, b = settle(api, payment(api, "30000.00")), settle(api, b)
    assert a["allocated_paise"] == 3000000 and b["allocated_paise"] == 2000000
    assert {i["transaction"]["merchant"] for i in a["items"]} == {"Swiggy", "Amazon", "IndiGo"} and [i["transaction"]["merchant"] for i in b["items"]] == ["IndiGo"]


def test_bank_side_only(api, kotak):
    api.upload(kotak, "b.csv", s.kotak_csv(BANK))
    assert settle(api, payment(api))["status"] == "breakdown_missing"
    sm = api.summary()
    assert sm["unexplained"]["card_payment_breakdown_missing_paise"] == 5000000 and sm["current"]["spend_paise"] == 30000
    assert [i["type"] for i in api("GET", "/reconciliation/issues")] == ["breakdown_missing"]


def test_card_side_only(api, hdfc):
    api.upload(hdfc, "o.csv", s.card_csv(OCT, 0))
    api.upload(hdfc, "n.csv", s.card_csv(NOV, 50000, "20/12/2026", "30/11/2026"))
    assert [i["type"] for i in api("GET", "/reconciliation/issues")] == ["payment_source_missing"]
    assert api.summary(basis="paid")["current"]["spend_paise"] == 5000000


def test_ambiguous_match_asks(api, kotak, hdfc):
    icici = api.account("ICICI", "bank", "ICICI", "2222")
    api.txn(icici, "2026-11-05", 50000, "CREDIT CARD PAYMENT")
    api.txn(kotak, "2026-11-05", 50000, "CREDIT CARD PAYMENT")
    c = api.txn(hdfc, "2026-11-05", 50000, "PAYMENT RECEIVED", "credit")
    assert api("GET", "/transfers") == []
    sug = api("GET", "/transfers/suggestions")
    assert len(sug) == 2
    api("POST", "/transfers", json={"from_transaction_id": sug[0]["from_transaction"]["id"], "to_transaction_id": c["id"]})
    assert api("GET", "/transfers/suggestions") == [] and api("GET", "/transfers")[0]["status"] == "manual"
    api("POST", "/transfers", 409, json={"from_transaction_id": sug[1]["from_transaction"]["id"], "to_transaction_id": c["id"]})


def test_unlink_is_remembered(api, kotak, hdfc):
    load(api, kotak, hdfc, "cnb")
    link = api("GET", "/transfers")[0]
    api("DELETE", f"/transfers/{link['id']}")
    api("POST", "/reconciliation/run")
    assert api("GET", "/transfers") == []


def test_revert_one_side(api, kotak, hdfc):
    ids = load(api, kotak, hdfc, "cnb")
    api("POST", f"/imports/{ids['n']['id']}/revert")
    assert settle(api, payment(api))["status"] == "breakdown_missing" and api.summary(basis="paid")["current"]["spend_paise"] == 30000
    assert api.upload(hdfc, "nov.csv", s.card_csv(NOV, 50000, "20/12/2026", "30/11/2026"))[0]["status"] == "committed"
    assert settle(api, payment(api))["status"] == "complete"


def test_opening_balance_is_not_hidden(api, kotak, hdfc):
    api.upload(hdfc, "n.csv", s.card_csv(NOV, 50000, "20/12/2026", "30/11/2026"))
    api.upload(kotak, "b.csv", s.kotak_csv(BANK))
    v = settle(api, payment(api))
    assert v["items"][0]["transaction"] is None and v["items"][0]["paid_paise"] == 5000000
    sm = api.summary(basis="paid")
    assert sm["unexplained"]["earlier_card_balance_paise"] == 5000000 and sm["current"]["spend_paise"] == 30000


def test_refund_keeps_categories_right_when_paid(api, kotak, hdfc):
    """A travel refund that ends up paying for food must still lower travel."""
    api.txn(hdfc, "2026-10-01", 1000, "INDIGO")
    api.txn(hdfc, "2026-10-05", 1000, "PAYMENT RECEIVED", "credit")
    api.txn(kotak, "2026-10-05", 1000, "CREDIT CARD PAYMENT")
    api.txn(hdfc, "2026-10-10", 400, "INDIGO", "credit")
    api.txn(hdfc, "2026-10-12", 400, "SWIGGY")
    for basis in ("spent", "paid"):
        assert api.by_cat(basis=basis) == {"Travel": 60000, "Food & Dining": 40000}, basis


def test_self_transfer(api, kotak):
    icici = api.account("ICICI", "bank", "ICICI", "2222")
    api.txn(kotak, "2026-10-01", 9000, "IMPS/P2A/412345678955/ME")
    assert api.summary()["current"]["spend_paise"] == 900000
    api.txn(icici, "2026-10-01", 9000, "IMPS/412345678955/ME", "credit")
    cur = api.summary()["current"]
    assert cur["spend_paise"] == 0 and cur["income_paise"] == 0


def test_emi_counts_once(api, kotak, hdfc):
    api.txn(hdfc, "2026-07-01", 12000, "CROMA MUMBAI")
    api.txn(hdfc, "2026-07-03", 12000, "SMARTEMI CONVERSION CROMA 3 MONTHS", "credit")
    for m in (8, 9):
        api.txn(hdfc, f"2026-{m:02d}-03", 4000, "EMI PRINCIPAL CROMA")
        api.txn(hdfc, f"2026-{m:02d}-03", 118, "EMI INTEREST CROMA")
        api.txn(hdfc, f"2026-{m:02d}-20", 4118, "PAYMENT RECEIVED", "credit")
        api.txn(kotak, f"2026-{m:02d}-20", 4118, "CREDIT CARD PAYMENT 4242")
    p = api("GET", "/emi-plans")[0]
    assert (p["months"], p["instalments_billed"], p["instalments_left"], p["remaining_paise"], p["interest_paise"]) == (3, 2, 1, 400000, 23600)
    assert api.by_cat() == {"Shopping": 1200000, "Fees & Interest": 23600}
    assert api.by_cat(basis="paid") == {"Shopping": 800000, "Fees & Interest": 23600}
    assert api.by_cat("2026-08-01", "2026-08-31", "paid") == {"Shopping": 400000, "Fees & Interest": 11800}


def test_emi_without_known_purchase_still_counts(api, hdfc):
    api.txn(hdfc, "2026-08-03", 4000, "EMI PRINCIPAL SOMETHING")
    assert api.by_cat() == {"EMI & Loans": 400000}


def test_cash_wallet(api, kotak):
    cash = next(a["id"] for a in api("GET", "/accounts") if a["type"] == "cash")
    api.txn(kotak, "2026-10-01", 5000, "ATM WDL MG ROAD")
    api.txn(cash, "2026-10-02", 1200, "vegetables", category_id=api.cat("groceries"))
    sm = api.summary()
    assert sm["current"]["spend_paise"] == 120000 and sm["cash"]["unlogged_paise"] == 380000


@pytest.mark.parametrize("bank,card,text", [
    ("ICICI", "SBI", "BIL/BPAY/SBI CARD PAYMENT/7777"), ("SBI", "Axis", "TO TRANSFER-UPI/DR/412345678909/CRED/YESB/cred.club@axisb/pay"),
    ("Axis", "Axis", "CREDIT CARD PAYMENT XX7777"), ("Some Co-op Bank", "New Fintech Card", "CC PAYMENT 7777"), ("HDFC", "ICICI", "AUTOPAY CC 7777")])
def test_any_bank_pays_any_card(api, bank, card, text):
    b, c = api.account("B", "bank", bank, "1234"), api.account("C", "card", card, "7777")
    api.txn(c, "2026-10-03", 800, "SWIGGY")
    api.txn(c, "2026-10-04", 200, "UBER")
    api.txn(c, "2026-11-06", 1000, "PAYMENT RECEIVED THANK YOU", "credit")
    v = settle(api, api.txn(b, "2026-11-05", 1000, text))
    assert v["status"] == "complete" and v["link_status"] == "auto"
    assert {i["transaction"]["merchant"]: i["paid_paise"] for i in v["items"]} == {"Swiggy": 80000, "Uber": 20000}
    assert api.summary()["current"]["spend_paise"] == api.summary(basis="paid")["current"]["spend_paise"] == 100000


def test_any_one_bank_several_cards_same_amount(api):
    """Same amount, same day, two cards: the card digits in the narration decide."""
    b = api.account("B", "bank", "ICICI", "1234")
    cards = {d: api.account(f"C{d}", "card", "SBI", d) for d in ("7777", "8888")}
    for (d, c), shop in zip(cards.items(), ("SWIGGY", "UBER")):
        api.txn(c, "2026-10-03", 1000, shop)
        api.txn(c, "2026-11-05", 1000, "PAYMENT RECEIVED", "credit")
    for d, shop in (("8888", "Uber"), ("7777", "Swiggy")):
        v = settle(api, api.txn(b, "2026-11-05", 1000, f"CREDIT CARD PAYMENT {d}"))
        assert v["status"] == "complete" and v["items"][0]["transaction"]["merchant"] == shop


def test_any_bank_to_bank_then_card(api):
    """Salary account -> second bank -> card: only the purchases count."""
    a, b, c = (api.account(n, t, i, d) for n, t, i, d in (("A", "bank", "Federal", "1"), ("B", "bank", "IDFC", "2"), ("C", "card", "Amex", "3003")))
    api.txn(c, "2026-10-03", 1000, "SWIGGY")
    api.txn(a, "2026-11-04", 1000, "NEFT/412345678955/MOVE")
    api.txn(b, "2026-11-04", 1000, "NEFT/412345678955/MOVE", "credit")
    api.txn(b, "2026-11-05", 1000, "CREDIT CARD BILL")
    api.txn(c, "2026-11-05", 1000, "PAYMENT RECEIVED", "credit")
    assert sorted(l["type"] for l in api("GET", "/transfers")) == ["card_payment", "self"]
    for basis in ("spent", "paid"):
        cur = api.summary(basis=basis)["current"]
        assert (cur["spend_paise"], cur["income_paise"]) == (100000, 0)
