"""Confidence scores, the Review queue, and several tags or categories on one transaction."""
from app.categorize import classifier
from app.db import read_session


def test_confidence_by_source(api, kotak):
    known = api.txn(kotak, "2026-10-01", 10, "SWIGGY")
    keyword = api.txn(kotak, "2026-10-01", 20, "SRI SAI MEDICAL STORES")
    nothing = api.txn(kotak, "2026-10-01", 30, "XYZZY")
    mine = api.txn(kotak, "2026-10-01", 40, "PLUGH", category_id=api.cat("other"))
    assert [(t["confidence"], t["needs_review"]) for t in (known, keyword, nothing, mine)] == [(.95, False), (.7, True), (0, True), (1, False)]
    move = api.txn(kotak, "2026-10-01", 50, "CREDIT CARD PAYMENT")
    assert move["confidence"] is None and not move["needs_review"]
    assert {t["id"] for t in api.txns(needs_review=True)} == {keyword["id"], nothing["id"]}


def test_review_groups_and_one_decision(api, kotak):
    ids = {api.txn(kotak, f"2026-10-0{i}", 100 * i, f"UPI/RAMESH STORES/41234567890{i}/x")["id"] for i in (1, 2, 3)}
    api.txn(kotak, "2026-10-01", 50, "SRI SAI MEDICAL STORES")
    r = api("GET", "/review")
    assert (r["total"], r["groups_total"]) == (4, 2)
    big, small = r["groups"]
    assert big["merchant"] == "Ramesh Stores" and big["count"] == 3 and big["amount_paise"] == 60000 and {t["id"] for t in big["transactions"]} == ids
    assert small["category_suggestions"] == [{"category_id": api.cat("health"), "confidence": .7, "source": "seed"}]
    api("PATCH", "/transactions/bulk", json={"ids": sorted(ids), "set": {"category_ids": [api.cat("groceries")]}, "add_tags": ["home", "weekly"]})
    left = api("GET", "/review")
    assert left["total"] == 1
    api("POST", f"/transactions/{left['groups'][0]['transactions'][0]['id']}/confirm-category")
    assert api("GET", "/review")["total"] == 0
    # The decision is remembered for next time.
    nxt = api.txn(kotak, "2026-10-09", 70, "UPI/RAMESH STORES/412345678999/x")
    assert nxt["category_source"] == "memory" and nxt["confidence"] == .95


def test_many_tags_and_categories(api, kotak):
    f, g, h = api.cat("food"), api.cat("groceries"), api.cat("health")
    t = api.txn(kotak, "2026-10-01", "100.00", "DMART", category_ids=[f, g, h], tags=["a", "b", "c"])
    assert [(s["category_id"], s["amount_paise"]) for s in t["splits"]] == [(f, 3334), (g, 3333), (h, 3333)]
    assert t["tags"] == ["a", "b", "c"] and t["confidence"] == 1 and not t["needs_review"]
    assert sum(api.by_cat().values()) == 10000 == api.summary()["current"]["spend_paise"]
    for c in (f, g, h):
        assert [x["id"] for x in api.txns(category_id=c)] == [t["id"]]
    t = api("PATCH", f"/transactions/{t['id']}", json={"category_ids": [g]})
    assert t["splits"] == [] and t["category_id"] == g and api.by_cat() == {"Groceries": 10000}
    t = api("PATCH", f"/transactions/{t['id']}", json={"category_ids": []})
    assert t["category_source"] == "seed"  # back to automatic
    assert "splits" in api("GET", f"/transactions/{t['id']}/history")[1]["changes"]


def test_tags_learned_with_confidence(api, kotak):
    for i in range(1, 6):
        api.txn(kotak, f"2026-10-0{i}", i, "GYM CLUB", category_id=api.cat("health"), tags=["fitness"])
    t = api.txn(kotak, "2026-10-08", 9, "GYM CLUB")
    assert t["tag_details"] == [{"name": "fitness", "source": "memory", "confidence": .83}]
    assert t["confidence"] == .83 and t["needs_review"]
    ok = api("POST", f"/transactions/{t['id']}/confirm-category")
    assert ok["tag_details"][0] == {"name": "fitness", "source": "manual", "confidence": 1} and not ok["needs_review"]
    api("PATCH", f"/transactions/{t['id']}", json={"tags": []})
    api("POST", "/rules/apply")
    assert api("GET", f"/transactions/{t['id']}")["tags"] == []  # a removed tag stays removed


def test_weak_tag_history_only_suggests(api, kotak):
    api.txn(kotak, "2026-10-01", 1, "UDUPI CORNER", tags=["Goa"])
    t = api.txn(kotak, "2026-10-02", 2, "UDUPI CORNER")
    assert t["tags"] == []
    g = api("GET", "/review")["groups"][0]
    assert g["count"] == 2 and g["tag_suggestions"] == [{"name": "Goa", "confidence": .5}]


def test_classifier_suggestions_below_threshold(api, kotak):
    for i in range(30):
        api.txn(kotak, "2026-10-01", 10 + i, f"KUMAR TIFFIN {chr(65 + i % 26)}{i}", category_id=api.cat("food"))
        api.txn(kotak, "2026-10-01", 50 + i, f"SHARMA DENTAL {chr(65 + i % 26)}{i}", category_id=api.cat("health"))
    with read_session() as db:
        classifier.train(db)
    api.txn(kotak, "2026-10-02", 99, "QWOP")
    g = next(x for x in api("GET", "/review")["groups"] if x["merchant"] == "Qwop")
    assert {s["source"] for s in g["category_suggestions"]} == {"classifier"} and all(s["confidence"] < .85 for s in g["category_suggestions"])
