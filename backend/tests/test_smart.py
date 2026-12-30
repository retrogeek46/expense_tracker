"""Categorization, Ollama queue, SMS flow, planning and notifications."""
import json
import logging
from datetime import date, timedelta

import httpx
import pytest
import samples as s

from app.categorize import classifier, ollama
from app.db import read_session, write_session
from app.planning import alerts, budgets
from app.models import Alert


def test_category_precedence(api, kotak):
    n = "UPI/SWIGGY/4123456789{:02d}/x"
    assert api.txn(kotak, "2026-10-01", 1, n.format(1))["category_source"] == "seed"
    first = api.txn(kotak, "2026-10-01", 2, n.format(2))
    api("PATCH", f"/transactions/{first['id']}", json={"category_id": api.cat("gifts-people")})
    m = api.txn(kotak, "2026-10-01", 3, n.format(3))
    assert (m["category_source"], m["category_id"]) == ("memory", api.cat("gifts-people"))
    rule = dict(pattern="swiggy", category_id=api.cat("travel"), min_amount="3")
    assert api("POST", "/rules/preview", json=rule)["matched"] == 1
    api("POST", "/rules", json=rule)
    api("POST", "/rules/apply")
    got = {t["amount"]: t["category_source"] for t in api.txns()}
    assert got == {"1.00": "memory", "2.00": "manual", "3.00": "rule"}
    api("POST", "/rules", 422, json=dict(pattern="(a+)+b", match_type="regex", category_id=1))
    api("POST", "/rules", 422, json=dict(pattern="(oops", match_type="regex", category_id=1))


def test_rule_sets_kind_and_tag(api, kotak):
    tag = api("POST", "/tags", json={"name": "home"})
    api("POST", "/rules", json=dict(pattern="LANDLORD", set_kind="transfer", tag_id=tag["id"]))
    t = api.txn(kotak, "2026-10-01", 10, "UPI/LANDLORD/412345678901")
    assert t["kind"] == "transfer" and t["tags"] == ["home"] and api.summary()["current"]["spend_paise"] == 0


def test_classifier_learns_from_manual_only(api, kotak):
    a, b = api.cat("food"), api.cat("health")
    for i in range(30):
        api.txn(kotak, "2026-10-01", 10 + i, f"KUMAR TIFFIN CENTRE {chr(65 + i % 26)}{i}", category_id=a)
        api.txn(kotak, "2026-10-01", 50 + i, f"SHARMA DENTAL CARE {chr(65 + i % 26)}{i}", category_id=b)
    with read_session() as db:
        assert classifier.train(db) and not classifier.train(db)
    t = api.txn(kotak, "2026-10-02", 99, "ANNA TIFFIN CENTRE")
    assert t["category_source"] == "classifier" and t["category_id"] == a
    assert api("POST", f"/transactions/{t['id']}/confirm-category")["category_source"] == "manual"


class FakeOllama:
    def __init__(self, monkeypatch, answer):
        self.online, self.answer, self.prompts = True, answer, []
        monkeypatch.setattr(httpx, "get", self.get)
        monkeypatch.setattr(httpx, "post", self.post)

    def get(self, url, **_):
        if not self.online:
            raise httpx.ConnectError("asleep")
        return httpx.Response(200, json={"models": [{"name": "m:latest"}]}, request=httpx.Request("GET", url))

    def post(self, url, json=None, **_):
        if not self.online:
            raise httpx.ConnectError("asleep")
        self.prompts.append(json["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": self.answer(self, json)}}, request=httpx.Request("POST", url))


def reply(cat):
    def f(_, body):
        items = json.loads(body["messages"][0]["content"].split("Transactions (JSON):\n")[1])
        return json.dumps({"results": [{"n": i["n"], "category": cat, "confidence": .8} for i in items]})
    return f


def test_ollama_deferred(api, kotak, monkeypatch):
    for i in range(12):
        api.txn(kotak, "2026-10-01", 10 + i, f"UPI/OBSCURE PLACE {chr(65 + i)}/4123456789{i:02d}/9876543210@ybl")
    assert api.summary()["uncategorized_count"] == 12 and api("GET", "/llm/status")["queued"] == 12
    f = FakeOllama(monkeypatch, reply("food"))
    f.online = False
    assert ollama.drain() == 0 and api("GET", "/llm/status")["queued"] == 12
    f.online = True

    def drops_after_one(self, body):
        if len(self.prompts) == 2:
            raise httpx.ReadError("went to sleep")
        return reply("food")(self, body)
    f.answer = drops_after_one
    assert ollama.drain() == 10
    st = api("GET", "/llm/status")
    assert (st["queued"], st["done"], st["failed"]) == (2, 10, 0)
    waiting = next(t for t in api.txns() if t["category_id"] is None)
    api("PATCH", f"/transactions/{waiting['id']}", json={"category_id": api.cat("travel")})
    f.answer = reply("health")
    assert ollama.drain() == 1
    got = api("GET", f"/transactions/{waiting['id']}")
    assert got["category_source"] == "manual" and got["category_id"] == api.cat("travel")
    assert sum(t["category_source"] == "llm" for t in api.txns()) == 11
    assert not any("41234567" in p or "@ybl" in p or "9876543210" in p for p in f.prompts)


def test_ollama_invalid_answers_stop_after_three(api, kotak, monkeypatch):
    api.txn(kotak, "2026-10-01", 10, "MYSTERY SHOP")
    f = FakeOllama(monkeypatch, lambda *_: '{"results":[{"n":1,"category":"hacked","confidence":1}]}')
    ollama.drain()
    assert len(f.prompts) == 3 and api("GET", "/llm/status")["failed"] == 1 and api.txns()[0]["category_id"] is None


def sms(api, text, at="2026-10-05T20:11:00", sender="VM-HDFCBK-S"):
    return api("POST", "/ingest/sms", json={"sender": sender, "text": text, "received_at": at})


SPENT = "Spent Rs.450.00 On HDFC Bank Card 4242 At SWIGGY On 2026-10-05:20:11:00."


def test_sms_then_statement_counts_once(api, hdfc):
    r = sms(api, SPENT)
    assert r["status"] == "transaction"
    assert sms(api, SPENT)["status"] == "duplicate"
    t = api.txns()[0]
    assert t["provisional"] and t["merchant"] == "Swiggy" and t["category_id"] == api.cat("food")
    api("PATCH", f"/transactions/{t['id']}", json={"category_id": api.cat("entertainment"), "notes": "party", "tags": ["team"]})
    i = api.upload(hdfc, "o.csv", s.card_csv([("06/10/2026", "SWIGGY BANGALORE IN", -450.0)], 0))[0]
    assert i["status"] == "committed" and i["counts"] == {"merge": 1}
    t2, = api.txns()
    assert t2["id"] == t["id"] and not t2["provisional"] and t2["date"] == "2026-10-06" and t2["notes"] == "party"
    assert t2["tags"] == ["team"] and t2["category_id"] == api.cat("entertainment")
    api("POST", f"/imports/{i['id']}/revert", json={"force": True})
    t3, = api.txns()
    assert t3["provisional"] and t3["date"] == "2026-10-05" and t3["notes"] == "party"


def test_statement_then_sms_counts_once(api, hdfc):
    api.upload(hdfc, "o.csv", s.card_csv([("05/10/2026", "SWIGGY BANGALORE IN", -450.0)], 0))
    assert sms(api, SPENT)["transaction_id"] == api.txns()[0]["id"] and len(api.txns()) == 1
    sms(api, SPENT, "2026-10-05T21:30:00")  # a second, real order for the same amount
    assert len(api.txns()) == 2


def test_otp_leaves_no_trace(api, hdfc, caplog):
    caplog.set_level(logging.DEBUG)
    assert sms(api, "774411 is your OTP for Rs.450 on HDFC Bank Card 4242") == {"status": "ignored"}
    assert api("GET", "/ingest/sms", params={"status": "all"}) == [] and "774411" not in caplog.text


def test_sms_declined_reminder_review(api, hdfc):
    assert sms(api, "Txn of Rs.999 on HDFC Bank Card 4242 at NETFLIX declined.")["status"] == "declined"
    assert sms(api, "Rs.649.00 will be debited from HDFC Bank Card 4242 on 08/10/26 for NETFLIX mandate.")["status"] == "reminder"
    r = sms(api, "Spent Rs.10.00 On HDFC Bank Card 9999 At TEA On 2026-10-05.")
    assert r["status"] == "review" and api.txns() == []
    api("POST", f"/ingest/sms/{r['id']}/resolve", json={"action": "create", "account_id": hdfc})
    assert api.txns()[0]["amount"] == "10.00"
    api("POST", f"/ingest/sms/{r['id']}/resolve", 409, json={"action": "ignore"})


def test_sms_batch_and_epoch(api, kotak):
    m = [{"sender": "AD-KOTAKB-S", "text": f"Sent Rs.{n}.00 from Kotak Bank AC X1111 to shop@ybl on 05-10-26.UPI Ref 41234567890{n}.",
          "received_at": str(1791210000 + n)} for n in (1, 2, 3)]
    r = api("POST", "/ingest/sms/batch", json={"messages": m + m[:1]})
    assert [x["status"] for x in r["results"]] == ["transaction"] * 3 + ["duplicate"] and len(api.txns()) == 3
    api("POST", "/ingest/sms", 422, json={**m[0], "received_at": "yesterday"})


def test_sms_atm_and_card_payment(api, kotak, hdfc):
    sms(api, "Rs.2000 withdrawn at ATM MG ROAD from Kotak Bank A/c X1111 on 05-10-26. Avl Bal Rs.10,000.00", sender="AD-KOTAKB")
    sms(api, "Payment of Rs.500.00 received on your HDFC Bank Credit Card XX4242 on 05-10-26. Thank you.")
    assert {t["transfer_type"] for t in api.txns()} == {"cash_withdrawal", "card_payment"}


def test_sms_checks(api, kotak):
    def spend(n, bal, at):
        sms(api, f"Rs.{n} debited from Kotak Bank A/c X1111 to SHOP on 0{at}-10-26. Avl Bal Rs.{bal}", f"2026-10-0{at}T10:00:00", "AD-KOTAKB")
    spend(100, 900, 1)
    spend(100, 800, 2)
    assert api("GET", "/reconciliation/issues") == []
    spend(100, 650, 3)  # ₹50 went somewhere
    assert [(i["type"], i["gap_paise"]) for i in api("GET", "/reconciliation/issues")] == [("sms_balance_gap", -5000)]
    api.txn(kotak, "2026-10-03", 50, "missed")
    assert api("GET", "/reconciliation/issues") == []
    api.upload(kotak, "k.csv", s.kotak_csv([("01/10/2026", "OTHER", "", -5.0), ("20/10/2026", "OTHER", "", -6.0)]))
    assert {i["type"] for i in api("GET", "/reconciliation/issues")} == {"sms_not_on_statement"}


@pytest.fixture
def now(monkeypatch):
    d = date(2026, 10, 15)
    for mod in (alerts, budgets):
        monkeypatch.setattr(mod, "today", lambda: d)
    from app.planning import bills, recurring
    monkeypatch.setattr(bills, "today", lambda: d)
    monkeypatch.setattr(recurring, "today", lambda: d)
    return d


def refresh():
    with write_session() as db:
        alerts.refresh(db)


def test_subscriptions(api, hdfc, now):
    for m, amt in ((7, 499), (8, 499), (9, 499), (10, 649)):
        api.txn(hdfc, f"2026-{m:02d}-10", amt, "NETFLIX")
    refresh()
    refresh()
    r, = api("GET", "/recurring")
    assert (r["interval_days"], r["amount_paise"], r["next_date"], r["yearly_paise"]) == (30, 64900, "2026-11-10", 64900 * 12)
    assert sorted(a["type"] for a in api("GET", "/alerts")) == ["new_subscription", "price_increase"]
    assert [b["name"] for b in api("GET", "/bills/upcoming")] == ["Netflix"]
    api("PATCH", f"/recurring/{r['id']}", json={"status": "ignored"})
    refresh()
    assert api("GET", "/recurring")[0]["status"] == "ignored" and api("GET", "/bills/upcoming") == []


def test_double_and_unusual_and_mute(api, kotak, now):
    for i in range(6):
        api.txn(kotak, f"2026-0{i + 1}-0{i + 1}", 500 + i, "GADGET WORLD")
    api.txn(kotak, "2026-10-14", 9000, "GADGET WORLD")
    api.txn(kotak, "2026-10-14", 9000, "GADGET WORLD")
    refresh()
    al = {a["type"]: a for a in api("GET", "/alerts")}
    assert set(al) == {"double_charge", "unusual_spend"}
    api("POST", f"/alerts/{al['double_charge']['id']}/dismiss", json={"mute_merchant": True})
    api.txn(kotak, "2026-10-15", 9000, "GADGET WORLD")
    refresh()
    assert len(api("GET", "/alerts")) == 1


def test_old_imports_raise_nothing(api, kotak, now):
    for _ in range(2):
        api.txn(kotak, "2026-03-01", 9000, "GADGET WORLD")
    refresh()
    assert api("GET", "/alerts") == []


def test_budget_projection(api, hdfc, now):
    for m in (7, 8, 9):
        api.txn(hdfc, f"2026-{m:02d}-20", 500, "NETFLIX", category_id=api.cat("entertainment"))
    api.txn(hdfc, "2026-10-03", 1500, "FUN PARK", category_id=api.cat("entertainment"))
    api("POST", "/budgets", json={"category_id": api.cat("entertainment"), "monthly_limit": "1800"})
    refresh()
    b, = api("GET", "/budgets")
    # ₹1,500 in 15 days -> ₹1,600 more over 16 days, plus the ₹500 bill due on the 20th
    assert (b["spent_paise"], b["upcoming_bills_paise"], b["projected_paise"], b["percent"]) == (150000, 50000, 150000 + 50000 + 160000, 83)
    api.txn(hdfc, "2026-10-04", 400, "FUN PARK 2", category_id=api.cat("entertainment"))
    refresh()
    refresh()
    assert sorted(a["title"] for a in api("GET", "/alerts") if a["type"] == "budget") == ["Entertainment budget at 83%", "Entertainment budget used up"]


def test_card_bill_alerts(api, hdfc, now):
    api.upload(hdfc, "o.csv", s.card_csv([("03/09/2026", "SWIGGY", -900.0)], 0, due_date="17/10/2026", stmt_date="30/09/2026"))
    refresh()
    b, = api("GET", "/bills/upcoming")
    assert b["amount_paise"] == 90000 and b["due_date"] == "2026-10-17"
    assert [a["type"] for a in api("GET", "/alerts")] == ["bill"]
    api.txn(hdfc, "2026-10-14", 900, "PAYMENT RECEIVED", "credit")
    assert api("GET", "/bills/upcoming") == []
    refresh()
    assert api("GET", "/alerts") == []  # paid, so it clears itself


def test_notifications_once_with_quiet_hours(api, monkeypatch):
    with write_session() as db:
        db.add_all([Alert(key=str(i), type="x", title=f"t{i}") for i in range(3)])
    sent, up = [], [False]

    def post(url, json=None, **_):
        if not up[0]:
            raise httpx.ConnectError("down")
        sent.append(json["title"])
        return httpx.Response(200, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(alerts, "quiet", lambda: True)
    up[0] = True
    assert alerts.deliver() == 0
    monkeypatch.setattr(alerts, "quiet", lambda: False)
    up[0] = False
    assert alerts.deliver() == 0
    up[0] = True
    assert alerts.deliver() == 3 and alerts.deliver() == 0 and sent == ["t0", "t1", "t2"]


def test_backup_restore(api, kotak, tmp_path, monkeypatch):
    import tarfile
    from app import cli
    api.txn(kotak, "2026-10-01", 5, "keep me")
    api.upload(kotak, "k.csv", s.kotak_csv([("01/10/2026", "X", "", -5.0)]))
    f = cli.backup(str(tmp_path))
    with tarfile.open(f) as t:
        assert any(n.startswith("originals/") for n in t.getnames())
    from app.config import Settings
    target = tmp_path / "new"
    target.mkdir()
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(data_dir=target))
    cli.restore(str(f), yes=True)
    import sqlite3
    assert sqlite3.connect(target / "expenses.sqlite3").execute("select count(*) from transactions where narration='keep me'").fetchone() == (1,)
