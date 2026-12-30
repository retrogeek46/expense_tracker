import samples as s

ROWS = [("01/10/2026", "NEFT CR-HDFC0000001-ACME CORP-SALARY-HDFCN52026100112345", "", 150000.0),
        ("02/10/2026", "UPI/SWIGGY/412345678901/Payment from phone", "UPI-412345678901", -450.0),
        ("03/10/2026", "POS CHAI POINT", "", -200.0), ("03/10/2026", "POS CHAI POINT", "", -200.0),
        ("05/10/2026", "UPI/RANDOM PERSON/412345678902/Payment with a long remark", "UPI-412345678902", -1234.56)]


def up(api, acc, name, data, **kw):
    return api.upload(acc, name, data, **kw)[0]


def test_csv_commits_when_it_balances(api, kotak):
    i = up(api, kotak, "k.csv", s.kotak_csv(ROWS))
    assert i["status"] == "committed" and i["reconciliation"] == "ok" and i["counts"] == {"new": 5}, i
    assert api.summary()["current"] == dict(spend_paise=208456, income_paise=15000000, investment_paise=0, net_paise=14791544)
    assert api.by_cat()["Food & Dining"] == 45000


def test_same_file_twice(api, kotak):
    a, b = up(api, kotak, "a.csv", s.kotak_csv(ROWS)), up(api, kotak, "b.csv", s.kotak_csv(ROWS))
    assert b["already_imported"] and a["id"] == b["id"] and len(api.txns()) == 5


def test_overlap_and_identical_purchases(api, kotak):
    up(api, kotak, "a.csv", s.kotak_csv(ROWS[:3]))
    i = up(api, kotak, "b.csv", s.kotak_csv(ROWS))  # has two coffees; one is already here
    assert i["status"] == "committed" and i["counts"] == {"duplicate": 3, "new": 2} and len(api.txns()) == 5


def test_edits_survive_reimport(api, kotak):
    up(api, kotak, "a.csv", s.kotak_csv(ROWS[:3]))
    t = api.txns(q="SWIGGY")[0]
    api("PATCH", f"/transactions/{t['id']}", json={"amount": "400", "date": "2026-10-04", "category_id": api.cat("travel")})
    gone = api.txns(q="CHAI")[0]
    api("DELETE", f"/transactions/{gone['id']}")
    up(api, kotak, "b.csv", s.kotak_csv(ROWS))
    assert [x["amount"] for x in api.txns(q="SWIGGY")] == ["400.00"] and api.txns(q="SWIGGY")[0]["category_id"] == api.cat("travel")
    assert len(api.txns(q="CHAI")) == 1  # the deleted one stays deleted, the second is new


def test_xlsx_html_and_tsv(api, kotak):
    head = ["Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"]
    x = [["HDFC BANK"], [], head, ["01/10/26", "UPI-ZOMATO-Z@YBL-YESB0000001-412345678903-X", "0000412345678903", "01/10/26", 300.1, None, 699.9],
         ["02/10/26", "INTEREST PAID", "000000", "02/10/26", None, 10, 709.9]]
    i = up(api, kotak, "h.xlsx", s.xlsx(x))
    assert i["status"] == "committed" and i["reconciliation"] == "ok", i
    rows = "".join("<tr>" + "".join(f"<td>{c if c is not None else ''}</td>" for c in r) + "</tr>" for r in [head, ["04/10/26", "SHOP", "", "04/10/26", "5.00", "", "704.90"]])
    i = up(api, kotak, "fake.xls", f"<html><table>{rows}</table></html>".encode())
    assert i["file_type"] == "html" and i["status"] == "committed", i
    tsv = "Txn Date\tDescription\tRef No./Cheque No.\tDebit\tCredit\tBalance\n5 Oct 2026\tCAFE\t\t10.00\t \t694.90\n"
    assert up(api, kotak, "sbi.xls", tsv.encode())["status"] == "committed"
    assert len(api.txns()) == 4


def test_broken_balance_waits(api, kotak):
    lines = s.kotak_csv(ROWS).decode().splitlines()
    del lines[5]  # the Swiggy row vanishes
    i = up(api, kotak, "k.csv", "\n".join(lines).encode())
    assert i["status"] == "needs_review" and i["reconciliation"] == "mismatch" and api.txns() == []
    api("POST", f"/imports/{i['id']}/commit", 409)
    assert api("POST", f"/imports/{i['id']}/commit", json={"accept_mismatch": True})["status"] == "committed"


def test_unreadable_row_can_be_fixed(api, kotak):
    data = s.kotak_csv(ROWS).replace(b'"450.00"', b'"4S0.00"')
    i = up(api, kotak, "k.csv", data)
    assert i["status"] == "needs_review" and i["counts"]["error"] == 1
    r = api("GET", f"/imports/{i['id']}/rows", params={"status": "error"})[0]
    fixed = api("PATCH", f"/imports/{i['id']}/rows/{r['id']}", json={"amount": "450", "direction": "debit", "date": "2026-10-02",
                                                                 "narration": "UPI/SWIGGY/412345678901/x"})
    assert fixed["reconciliation"] == "ok"
    assert api("GET", f"/imports/{i['id']}/rows")[r["row_no"] - 1]["raw"] == r["raw"]
    assert api("POST", f"/imports/{i['id']}/commit")["status"] == "committed" and len(api.txns()) == 5


def test_mapping_and_profile(api, kotak):
    csv = b"When,What,Money\n01/10/2026,TEA,10.00\n02/10/2026,BUS,20.00\n"
    i = up(api, kotak, "odd.csv", csv)
    assert i["status"] == "needs_mapping" and i["preview"]
    m = {"header_row": 0, "columns": {"date": 0, "narration": 1, "amount": 2}, "sign": "debit_positive", "save_as": "Odd bank"}
    assert api("PUT", f"/imports/{i['id']}/mapping", json=m)["status"] == "committed"
    assert api.summary()["current"]["spend_paise"] == 3000
    again = up(api, kotak, "odd2.csv", b"When,What,Money\n03/10/2026,CAB,30.00\n")
    assert again["status"] == "committed" and again["parser"] == "saved profile" and again["reconciliation"] == "unverified"


def test_direction_is_never_guessed(api, kotak):
    assert up(api, kotak, "x.csv", b"Date,Description,Amount\n01/10/2026,TEA,10.00\n")["status"] == "needs_mapping"


def test_manual_entry_is_flagged_then_merged(api, kotak):
    t = api.txn(kotak, "2026-10-02", 450, "dinner", category_id=api.cat("entertainment"), tags=["date"])
    i = up(api, kotak, "k.csv", s.kotak_csv(ROWS))
    assert i["status"] == "needs_review" and i["counts"]["flagged"] == 1
    r = api("GET", f"/imports/{i['id']}/rows", params={"status": "flagged"})[0]
    assert r["target_transaction_id"] == t["id"]
    api("PATCH", f"/imports/{i['id']}/rows/{r['id']}", json={"decision": "merge"})
    api("POST", f"/imports/{i['id']}/commit")
    m = api("GET", f"/transactions/{t['id']}")
    assert m["ref"] == "412345678901" and m["tags"] == ["date"] and m["category_id"] == api.cat("entertainment") and len(api.txns()) == 5
    api("POST", f"/imports/{i['id']}/revert")
    left = api.txns()
    assert len(left) == 1 and left[0]["narration"] == "dinner" and left[0]["import_id"] is None


def test_revert(api, kotak):
    i = up(api, kotak, "k.csv", s.kotak_csv(ROWS))
    api("PATCH", f"/transactions/{api.txns()[1]['id']}", json={"notes": "mine"})
    assert api("POST", f"/imports/{i['id']}/revert", 409)["detail"]["edited"] == 1
    api("POST", f"/imports/{i['id']}/revert", json={"force": True})
    assert api.txns() == []
    assert up(api, kotak, "k.csv", s.kotak_csv(ROWS))["status"] == "committed" and len(api.txns()) == 5


LONG = [(f"{d:02d}/10/2026", f"UPI/SHOP NUMBER {chr(64 + d)}/4123456780{d:02d}/a remark long enough to wrap", f"UPI-4123456780{d:02d}", -100.0 - d)
        for d in range(1, 28)]


def test_bank_pdf_multi_page_wrapped_encrypted(api, kotak):
    data = s.bank_pdf(LONG, 50000.0, password="KOTAK123")
    i = up(api, kotak, "s.pdf", data)
    assert i["status"] == "failed" and "password" in i["message"]
    assert "not correct" in up(api, kotak, "s.pdf", data, password="bad")["message"]
    api("PUT", f"/accounts/{kotak}", json={"name": "K", "type": "bank", "institution": "Kotak", "pdf_password": "KOTAK123"})
    i = up(api, kotak, "s.pdf", data)
    assert i["status"] == "committed" and i["reconciliation"] == "ok" and i["counts"] == {"new": 27}, i
    assert i["parser"].startswith("Kotak bank")
    assert all("aremarklongenoughtowrap" in t["narration"].replace(" ", "") for t in api.txns())


def test_pdf_that_does_not_add_up_waits(api, kotak):
    i = up(api, kotak, "s.pdf", s.bank_pdf(LONG[:5], 50000.0, closing=49000.0))
    assert i["status"] == "needs_review" and i["reconciliation"] == "mismatch"


def test_scan_and_junk(api, kotak):
    assert "scan" in up(api, kotak, "scan.pdf", s.pdf(lambda c: c.rect(10, 10, 100, 100)))["message"]
    for name, data in (("a.pdf", b"%PDF-1.4 broken"), ("a.bin", b"\x00\x01\x02\x03"), ("empty.csv", b""), ("bad.xlsx", b"PK\x03\x04zz")):
        assert up(api, kotak, name, data)["status"] == "failed", name
    assert api.txns() == []


def test_card_pdf(api, hdfc):
    i = up(api, hdfc, "c.pdf", s.card_pdf([("03/10/2026", "SWIGGY BANGALORE", -450.0), ("05/10/2026", "AMAZON MUMBAI", -2000.0),
                                           ("10/10/2026", "NETBANKING TRANSFER", 1000.0)], prev=1000.0))
    assert i["status"] == "committed" and i["reconciliation"] == "ok" and i["parser"].startswith("HDFC card"), i
    st = api("GET", "/card-statements")[0]
    assert (st["total_due_paise"], st["purchases_paise"], st["credits_paise"], st["difference_paise"]) == (245000, 245000, 100000, 0)
    assert st["due_date"] == "2026-11-20" and st["minimum_due_paise"] == 250000


def test_inspect_masks_content():
    from app.ingest.pdf.parser import inspect
    text = inspect(s.card_pdf([("03/10/2026", "SWIGGY BANGALORE", -450.0)], prev=0.0), [])
    assert "SWIGGY" not in text and "450" not in text and "99/99/9999" in text and "Statement" in text
