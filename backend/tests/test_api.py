from conftest import V


def test_auth(anon):
    assert anon.get(V + "/transactions").status_code == 401
    assert anon.get("/openapi.json").status_code == 401 and anon.get("/healthz").status_code == 200
    r = anon.post(V + "/login", json={"password": "correct-horse-battery"})
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=strict" in r.headers["set-cookie"]
    assert anon.get(V + "/transactions").status_code == 200
    assert anon.post(V + "/tags", json={"name": "x"}).status_code == 403  # no CSRF header
    h = {"X-CSRF-Token": r.json()["csrf"]}
    assert anon.post(V + "/tags", json={"name": "x"}, headers=h).status_code == 201
    anon.post(V + "/logout", headers=h)
    assert anon.get(V + "/transactions").status_code == 401


def test_every_route_needs_login(anon):
    from app.main import app
    paths = app.openapi()["paths"]
    assert len(paths) > 50
    for path, ops in paths.items():
        for m in ops:
            if path != V + "/login":
                assert anon.request(m, path.replace("{", "").replace("}", "")).status_code == 401, (m, path)


def test_login_rate_limit(anon):
    codes = [anon.post(V + "/login", json={"password": "nope"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_sms_token_is_limited(api, anon):
    tok = api("POST", "/tokens", json={"name": "phone", "scope": "sms"})
    anon.cookies.clear()
    h = {"Authorization": "Bearer " + tok["token"]}
    body = {"sender": "VM-HDFCBK", "text": "hello", "received_at": 1790000000}
    assert anon.post(V + "/ingest/sms", json=body, headers=h).json() == {"status": "ignored"}
    for m, p in (("GET", "/transactions"), ("GET", "/ingest/sms"), ("POST", "/transactions"), ("GET", "/tokens")):
        assert anon.request(m, V + p, headers=h).status_code == 403
    full = {"Authorization": "Bearer bad"}
    assert anon.get(V + "/transactions", headers=full).status_code == 401


def test_revoked_token(api, anon):
    tok = api("POST", "/tokens", json={"name": "script", "scope": "full"})
    h = {"Authorization": "Bearer " + tok["token"]}
    api("DELETE", f"/tokens/{tok['id']}")
    anon.cookies.clear()
    assert anon.get(V + "/transactions", headers=h).status_code == 401


def test_single_entry_edit_history(api, kotak):
    t = api.txn(kotak, "2026-10-01", "450.50", "UPI/SWIGGY/412345678901/Payment", notes="lunch", tags=["office"])
    assert t["amount"] == "450.50" and t["merchant"] == "Swiggy" and t["category_id"] == api.cat("food") and t["tags"] == ["office"]
    e = api("PATCH", f"/transactions/{t['id']}", json={"version": t["version"], "amount": "460", "category_id": api.cat("travel")})
    assert e["amount_paise"] == 46000 and e["category_source"] == "manual"
    stale = api("PATCH", f"/transactions/{t['id']}", 409, json={"version": t["version"], "notes": "x"})
    assert stale["detail"]["current_version"] == e["version"]
    assert [h["action"] for h in api("GET", f"/transactions/{t['id']}/history")] == ["created", "edited"]
    api("DELETE", f"/transactions/{t['id']}")
    assert api.txns() == [] and api.summary()["current"]["spend_paise"] == 0
    api("POST", f"/transactions/{t['id']}/restore")
    assert len(api.txns()) == 1


def test_bad_input(api, kotak):
    for bad in ({"amount": "0"}, {"amount": "-5"}, {"amount": "1.234"}, {"date": "2026-13-01"}, {"account_id": 999}, {"category_id": 999}, {"junk": 1}):
        api("POST", "/transactions", 422, json={"account_id": kotak, "date": "2026-10-01", "amount": "5", **bad})
    assert api.txns() == []


def row(acc, i, **kw):
    return {"account_id": acc, "date": f"2026-10-{i:02d}", "amount": str(100 + i), "narration": f"SHOP {i}", **kw}


def test_bulk_atomic_and_partial(api, kotak):
    rows = [row(kotak, 1), row(kotak, 2, amount="oops"), row(kotak, 3, account_id=999)]
    r = api("POST", "/transactions/bulk", 422, json={"transactions": rows})
    assert [x["index"] for x in r["detail"]["results"]] == [1, 2] and api.txns() == []
    r = api("POST", "/transactions/bulk", json={"transactions": rows, "mode": "partial", "dry_run": True})
    assert (r["created"], r["errors"]) == (1, 2) and api.txns() == []
    r = api("POST", "/transactions/bulk", json={"transactions": rows, "mode": "partial"})
    assert (r["created"], r["errors"]) == (1, 2) and len(api.txns()) == 1


def test_bulk_duplicates_by_count(api, kotak):
    twice = [row(kotak, 1), row(kotak, 1)]
    assert api("POST", "/transactions/bulk", json={"transactions": twice})["created"] == 2  # both real
    r = api("POST", "/transactions/bulk", json={"transactions": twice + [row(kotak, 1)]})
    assert (r["created"], r["duplicates"]) == (1, 2)


def test_idempotency(api, kotak):
    h = {"Idempotency-Key": "abc"}
    a = api("POST", "/transactions", json=row(kotak, 1), headers=h)
    b = api("POST", "/transactions", json=row(kotak, 1), headers=h)
    assert a["id"] == b["id"] and len(api.txns()) == 1
    api("POST", "/transactions", 422, json=row(kotak, 2), headers=h)


def test_bulk_edit_delete(api, kotak):
    ids = [api.txn(kotak, "2026-10-01", 10 + i, f"THING {i}")["id"] for i in range(3)]
    api("PATCH", "/transactions/bulk", json={"ids": ids[:2], "set": {"category_id": api.cat("travel")}, "add_tags": ["Goa"]})
    assert [t["tags"] for t in api.txns()] == [["Goa"], ["Goa"], []]
    api("PATCH", "/transactions/bulk", json={"filter": {"q": "THING 2"}, "set": {"notes": "n"}})
    assert api.txns()[2]["notes"] == "n"
    api("PATCH", "/transactions/bulk", 422, json={"filter": {}, "set": {"notes": "n"}})
    api("POST", "/transactions/bulk-delete", 404, json={"ids": [ids[0], 12345]})
    assert len(api.txns()) == 3
    assert api("POST", "/transactions/bulk-delete", json={"ids": ids[:2]})["deleted"] == 2 and len(api.txns()) == 1


def test_splits(api, kotak):
    t = api.txn(kotak, "2026-10-01", "100", "DMART")
    food, shop = api.cat("groceries"), api.cat("shopping")
    api("PUT", f"/transactions/{t['id']}/splits", 422, json={"splits": [{"category_id": food, "amount": "60"}]})
    api("PUT", f"/transactions/{t['id']}/splits", json={"splits": [{"category_id": food, "amount": "60"}, {"category_id": shop, "amount": "40"}]})
    assert api.by_cat() == {"Groceries": 6000, "Shopping": 4000}
    api("PATCH", f"/transactions/{t['id']}", 422, json={"amount": "90"})
    api("PUT", f"/transactions/{t['id']}/splits", json={"splits": []})
    assert api.by_cat() == {"Groceries": 10000}


def test_merge(api, kotak):
    a, b = api.txn(kotak, "2026-10-01", 50, "tea", tags=["x"]), api.txn(kotak, "2026-10-01", 50, "TEA STALL", notes="n")
    m = api("POST", f"/transactions/{a['id']}/merge", json={"duplicate_id": b["id"]})
    assert m["tags"] == ["x"] and m["notes"] == "n" and len(api.txns()) == 1
    c = api.txn(kotak, "2026-10-01", 51)
    api("POST", f"/transactions/{a['id']}/merge", 422, json={"duplicate_id": c["id"]})


def test_filters_and_export(api, kotak):
    api.txn(kotak, "2026-10-01", 50, "=cmd()")
    api.txn(kotak, "2026-10-02", 500, "100% legit")
    assert len(api.txns(q="100%")) == 1 and len(api.txns(q="%")) == 1 and len(api.txns(min_amount="100")) == 1
    assert len(api.txns(category_id=0)) == 2
    csv = api("GET", "/export.csv").text
    assert "'=cmd()" in csv and "500.00" in csv


def test_setup_crud(api, kotak):
    c = api("POST", "/categories", json={"name": "Pets"})
    api("POST", "/categories", 409, json={"name": "Pets"})
    child = api("POST", "/categories", json={"name": "Vet", "parent_id": c["id"]})
    api("POST", "/categories", 422, json={"name": "Deep", "parent_id": child["id"]})
    t = api.txn(kotak, "2026-10-01", 50, "PETSHOP", category_id=c["id"])
    api("DELETE", f"/categories/{c['id']}", params={"move_to": api.cat("other")})
    assert api("GET", f"/transactions/{t['id']}")["category_id"] == api.cat("other")
    api("DELETE", f"/accounts/{kotak}", 409)
    a = api("PUT", f"/accounts/{kotak}", json={"name": "K", "type": "bank", "pdf_password": "s3cret"})
    assert a["has_pdf_password"] and "s3cret" not in str(a)
    api("PUT", f"/accounts/{kotak}", 409, json={"name": "K", "type": "card"})
