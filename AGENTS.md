# Guide for AI assistants (and new contributors)

Installing or operating the app? Follow [README.md](README.md). This file is about changing the code.

## Safety rules

- Never ask for, print, commit or upload real statements, SMS, `.env`, databases or backups. Test data is synthetic: `backend/tests/samples.py`.
- To debug a real PDF, ask for the output of the `inspect` command (README, *Troubleshooting*), which masks its contents.
- Never add a runtime call to the internet, a CDN or telemetry. `app` has no route out by design; do not attach it to the `outside` network.
- `docker compose down -v` deletes all data. Never run it on an installation in use.

## Commands

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                # all tests, a few seconds
.venv/bin/python -m pytest -q tests/test_settlement.py
cd frontend && npm ci && npm run build       # type check + build (Node 22)
```

After changing `models.py`, with `DATA_DIR`, `APP_PASSWORD` (10+ characters) and `SECRET_KEY` (32+) set to throwaway values:

```sh
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m alembic revision --autogenerate -m "what changed"
```

Never edit a migration that has been released; add a new one.

## Where things are

| Path | Job |
|---|---|
| `backend/app/service.py` | **The only place transactions are created or edited** |
| `backend/app/ingest/pipeline.py` | Upload → extract → dedupe → decide → commit → revert |
| `backend/app/ingest/grid.py` | Maps any table (Excel, HTML, PDF) to transactions; checks running balances |
| `backend/app/ingest/pdf/` | PDF extraction; one small template file per bank |
| `backend/app/ingest/normalize.py` | Amounts, dates, narrations, transaction kind |
| `backend/app/ingest/dedupe.py` | Duplicate detection by count |
| `backend/app/ingest/sms/` | SMS parsing and recording |
| `backend/app/reconcile/links.py` | Pairs transfers and card payments |
| `backend/app/reconcile/settlement.py` | Which purchases each payment paid for |
| `backend/app/categorize/` | Rules, merchant memory, classifier, Ollama queue, confidence values |
| `backend/app/planning/` | Recurring payments, budgets, bills, EMI, alerts |
| `backend/app/reports.py` | **Every total comes from `lines()`** |
| `backend/app/api/` | HTTP routes; `schemas.py` holds request bodies |
| `frontend/src/pages/` | One file per screen |

## Rules the code relies on

1. Money is integer **paise**. No floats. `amount` is positive; `direction` is `debit` or `credit`. On a card, a purchase is a debit.
2. Paying a card bill is a **transfer**. The purchases are the spending. Never count both.
3. Manual choices win over rules, memory, the classifier and the LLM, always.
4. `ImportRow.raw` never changes. Fixes go in `corrections`.
5. `fingerprint` and `ref_key` keep the bank's original identity even after a user edits the row. Do not recompute them on edit.
6. Two identical rows in one statement are both real. Duplicates are matched one to one, not by "seen before".
7. A PDF whose rows do not match its balances never commits by itself.
8. Links and allocations are derived. Call `reconcile.run(db)` after changing transactions; it must give the same result in any upload order.
9. OTP messages are dropped before anything is stored or logged. Keep request bodies out of logs.
10. The classifier learns from manual labels only, never from LLM output.
11. Hold no database session open during a network call. Writers use `BEGIN IMMEDIATE`.
12. No bank names in `reconcile/`. Bank specifics belong in templates and SMS senders.

## Common changes

- **New bank PDF:** add a `Template` in `ingest/pdf/<bank>.py`, list it in `ingest/pdf/parser.py`, add a synthetic layout to `tests/samples.py` and a test.
- **New SMS format:** add the sender to `SENDERS` and a case to `test_sms` in `tests/test_units.py`.
- **New known merchant:** add a line to `_RAW` in `categorize/seed_rules.py`, specific before general.
- **New endpoint:** put it on a module's `router`. Login is applied in `main.py`, and a test checks every route requires it.
