# Expense Tracker

A private, self-hosted expense tracker for Indian bank accounts and credit cards. Import statements (PDF, Excel, CSV),
forward bank SMS from your phone, and see where your money goes. At runtime the app has **no internet access**.

![Dashboard](docs/screenshots/dashboard.png)

*Screenshots use made-up data.*

**What it does**

- Imports PDF (including password-protected), Excel and CSV statements, checks them against their own balances, and skips duplicates
- Opens a credit card bill payment to show **the purchases it paid for**, and never counts both
- Categorizes by rules, your past choices, a small local model and, optionally, your own Ollama server
- Gives every category and tag a confidence score, with a Review page for the uncertain ones
- Records bank SMS from Android through Tasker, then matches them to the statement
- Tracks budgets, bills, subscriptions, EMIs, cash and tags, with phone notifications
- Has a full REST API

**Status:** built and tested with synthetic data. Bank templates (Kotak, HDFC, ICICI, SBI, Axis) and SMS formats may need tuning
on real ones. Scanned PDFs, multiple users and currency conversion are not supported.

**Contents:** [Install](#install) · [First use](#first-use) · [Everyday use](#everyday-use) · [Phone](#phone) · [Ollama](#ollama-optional) ·
[Configuration](#configuration) · [API](#api) · [Backup](#backup-restore-update) · [Security](#security) · [Troubleshooting](#troubleshooting) · [Development](#development)

---

## Install

> **AI assistants:** run these steps in order on the server and check each expected result before going on. Ask the user for
> the bind address. Do not print `.env`, do not ask for statements, and never run `docker compose down -v` on an existing
> installation, because it deletes all data. To change code, read [AGENTS.md](AGENTS.md).

### You need

- A Linux machine that stays on. A laptop is fine; see [below](#running-on-a-laptop)
- [Docker Engine](https://docs.docker.com/engine/install/) with Compose v2: `docker compose version` must print a version
- About 3 GB of disk for building, plus `git` and `openssl`
- Internet for the build only

### 1. Get the code

```sh
git clone <this-repository-url> expense-tracker
cd expense-tracker
```

### 2. Create the configuration

This makes `.env` with three random secrets:

```sh
cp .env.example .env
chmod 600 .env
for k in APP_PASSWORD SECRET_KEY NTFY_PASSWORD; do
  sed -i.bak "s/^$k=.*/$k=$(openssl rand -hex 24)/" .env
done
rm .env.bak
```

To choose your own `APP_PASSWORD` (10+ characters), edit `.env`. Put single quotes around values containing `$`, `#` or spaces.

### 3. Choose who can reach it

Set `BIND_ADDRESS` in `.env`:

| Value | Reachable from |
|---|---|
| `127.0.0.1` (default) | This machine only |
| The server's LAN IP, such as `192.168.1.20` | Your home network |
| The server's Tailscale IP (`tailscale ip -4`) | Your Tailscale devices, anywhere |
| `0.0.0.0` | Every network the server is on |

Do not use `0.0.0.0` on a machine with a public IP. Docker publishes ports past `ufw`, so a firewall rule there will not protect you.

### 4. Start

```sh
docker compose up -d --build
```

The first build downloads its dependencies and takes a few minutes.

### 5. Check

```sh
docker compose ps
curl http://<BIND_ADDRESS>:8080/healthz
docker compose exec app python -c "import socket; socket.create_connection(('1.1.1.1', 443), 3)"
```

| Expected | |
|---|---|
| `docker compose ps` | `app`, `gateway` and `ntfy` are up; `app` becomes `healthy` within about 30 seconds |
| `curl` | `{"status":"ok"}` |
| Last command | **Fails** with a network error. That is the proof the app is offline |

Open `http://<BIND_ADDRESS>:8080` and log in with `APP_PASSWORD`. Database setup and upgrades happen on start.

### Running on a laptop

Stop it sleeping when the lid closes: set `HandleLidSwitch=ignore` in `/etc/systemd/logind.conf` and restart. Containers start
again after a reboot if Docker does: `sudo systemctl enable docker`.

---

## First use

1. **Settings → Accounts.** Add every bank account and credit card. Fill in the **bank** and **last 4 digits**: SMS and bill
   payments are matched with them. You can save the PDF password too; it is stored encrypted.
2. **Import.** Choose the account and drop in its statements. Import **both** bank and card statements, in any order.
   Prefer Excel or CSV when the bank offers it.
3. **Resolve what is flagged.** Clean files import by themselves. Others wait for you:

   | You see | Do |
   |---|---|
   | Needs columns | Say which column is which. The layout is remembered |
   | Possible duplicate | *Same: match* or *Different: add* |
   | Could not be read | *Fix* the row, or mark it as not a transaction |
   | Balances do not match | A row is missing or misread. Look before accepting |

4. **Review.** Categorize what the app was unsure about. A group is one merchant, so one decision can settle many transactions.

Imported to the wrong account? **Import → Undo** removes everything that file added.

---

## Everyday use

### How money is counted

| Movement | Counts as |
|---|---|
| Card purchase | Spending, once |
| Card bill payment from a bank account | Transfer, not spending |
| Refund | Less spending |
| Transfer between your accounts | Nothing |
| ATM withdrawal | Transfer to cash. Add cash purchases to the Cash account; the rest shows as unlogged |
| EMI on a card | The purchase once, plus interest and fees when billed |
| Zerodha, Groww, SIP, NPS and similar | Investment, shown separately |

### What did that card payment pay for?

![Card payment breakdown](docs/screenshots/card-payment.png)

**Card payments → See purchases.** This works between any bank account and any card. The bank row itself never changes; the
breakdown is linked to it. Payments cover the oldest purchases first. For part payments that is a convention, because banks do not say.

The dashboard's **When spent / When paid** switch counts card purchases on the day you bought them, or the day the bill was paid.

If the card statement is missing, the payment is listed as unexplained until you import it.

### Categories, tags and confidence

![Review page](docs/screenshots/review.png)

There are 24 starting categories. Rename, add or nest them in Settings. A transaction can have any number of tags. It can also have
several categories, which share its amount so totals stay correct.

| Category or tag set by | Confidence |
|---|---|
| You, or a rule you wrote | 100% |
| Your earlier choice for that merchant, or a known merchant | 95% |
| A keyword such as RENT or MEDICAL | 70% |
| The local model, after about 50 of your own choices | Its own estimate, 75% or more |
| Ollama | 75% at most, so you always see it |
| A tag you often use for that merchant | How often you used it, 80% or more |

Anything below 85% goes to Review. Your own choices are never overwritten.

---

## Phone

### Notifications

1. In `.env`, set `NTFY_BASE_URL=http://<BIND_ADDRESS>:8090`, then run `docker compose up -d`.
2. Install the [ntfy](https://ntfy.sh) Android app and add your server at that same address.
3. Log in as `expenses` with your `NTFY_PASSWORD`, and subscribe to the topic `expenses`.

You get due dates, budget warnings, new subscriptions, possible double charges, unusual spending and imports needing review.
Nothing is sent from 22:00 to 08:00 unless you change `QUIET_START` and `QUIET_END`.

### Bank SMS

Follow [docs/tasker.md](docs/tasker.md) (Android). Messages queue on the phone while the server is unreachable. OTPs are dropped, never stored.

---

## Ollama (optional)

Without it, unknown merchants simply wait on the Review page. With it, another computer on your network suggests categories.
That computer may sleep: work queues until it is awake.

1. On that computer: install [Ollama](https://ollama.com), run `ollama pull qwen3:8b`, and start it with `OLLAMA_HOST=0.0.0.0`.
2. Let its firewall accept port 11434 **from the server only**. Ollama has no password.
3. In `.env`: `OLLAMA_UPSTREAM=<its-ip>:11434` with no `http://`, and `OLLAMA_MODEL=qwen3:8b`. Run `docker compose up -d`.
4. **Settings → AI categorization → Try now** should show *Online*.

Only the merchant name, whole-rupee amount and direction are sent. The server checks every 5 minutes while something is waiting.

---

## Configuration

All settings are in `.env`. Run `docker compose up -d` after a change.

| Name | Default | Meaning |
|---|---|---|
| `APP_PASSWORD` | required | Login password, 10+ characters |
| `SECRET_KEY` | required | 32+ characters. Encrypts saved PDF passwords; changing it makes them unreadable |
| `NTFY_PASSWORD` | required | Password for phone notifications |
| `NTFY_USER` | `expenses` | User name for phone notifications |
| `BIND_ADDRESS` | `127.0.0.1` | Address to listen on |
| `APP_PORT`, `NTFY_PORT` | `8080`, `8090` | Ports for the app and notifications |
| `NTFY_BASE_URL` | `http://localhost:8090` | Address your phone uses for notifications |
| `OLLAMA_UPSTREAM` | empty (off) | `host:port` of Ollama |
| `OLLAMA_MODEL` | `qwen3:8b` | Model name exactly as `ollama list` shows it |
| `REVIEW_BELOW` | `0.85` | Less certain than this goes to Review |
| `TIMEZONE` | `Asia/Kolkata` | Used for dates and quiet hours |
| `QUIET_START`, `QUIET_END` | `22`, `8` | Hours without notifications. Set both to the same hour to turn this off |
| `COOKIE_SECURE` | `false` | Set to `true` once you use https |

---

## API

Interactive reference: `http://<BIND_ADDRESS>:8080/docs` after logging in. Create a token under **Settings → API tokens**:
*Everything* for scripts, *Only submit SMS* for phones.

```sh
API=http://<BIND_ADDRESS>:8080/api/v1
AUTH="Authorization: Bearer <token>"

curl -H "$AUTH" $API/accounts                                              # find account ids: 1 is the cash wallet, 2 your first account

curl -H "$AUTH" -H "Content-Type: application/json" -H "Idempotency-Key: lunch-1" $API/transactions \
  -d '{"account_id": 2, "date": "2026-10-05", "amount": "450.50", "merchant": "Swiggy", "tags": ["office"]}'

curl -H "$AUTH" -H "Content-Type: application/json" $API/transactions/bulk \
  -d '{"mode": "partial", "dry_run": true, "transactions": [{"account_id": 2, "date": "2026-10-05", "amount": "20", "narration": "Tea"}]}'

curl -H "$AUTH" -F account_id=2 -F files=@statement.xlsx $API/imports        # add -F password=... for a locked PDF

curl -H "$AUTH" "$API/reports/by-category?start=2026-10-01&end=2026-10-31&basis=paid"
```

| Area | Endpoints under `/api/v1` |
|---|---|
| Transactions | `GET POST /transactions` · `GET PATCH DELETE /transactions/{id}` · `POST PATCH /transactions/bulk` · `POST /transactions/bulk-delete` |
| One transaction | `POST …/{id}/restore` · `PUT …/{id}/splits` · `POST …/{id}/merge` · `POST …/{id}/confirm-category` · `GET …/{id}/history` · `GET …/{id}/settlement` |
| Review | `GET /review` |
| Imports | `GET POST /imports` · `GET /imports/{id}` · `GET /imports/{id}/rows` · `PATCH /imports/{id}/rows/{row}` · `PUT …/mapping` · `POST …/commit`, `…/discard`, `…/revert` |
| SMS | `POST /ingest/sms` · `POST /ingest/sms/batch` · `GET /ingest/sms` · `POST /ingest/sms/{id}/resolve` |
| Cards and transfers | `GET /card-statements` · `GET /card-statements/{id}` · `GET POST /transfers` · `GET /transfers/suggestions` · `DELETE /transfers/{id}` · `GET /reconciliation/issues` · `POST /reconciliation/run` |
| Reports | `GET /reports/summary`, `by-category`, `by-merchant`, `by-tag`, `trend`, `recurring` · `GET /export.csv` |
| Planning | `/budgets` · `/emi-plans` · `/bills/upcoming` · `/recurring` · `/alerts` |
| Setup | `/accounts` · `/categories` · `/tags` · `/rules` · `/rules/preview` · `/rules/apply` · `/import-profiles` · `/tokens` · `/llm/status` · `/llm/run` |

Good to know:

- Send `amount` in rupees (`"450.50"`). Fields ending in `_paise` are whole paise.
- `direction` is `debit` (money out, the default) or `credit`.
- Bulk create is all-or-nothing by default. `"mode": "partial"` saves the good rows and reports the rest. Existing transactions are skipped unless `"on_duplicate": "create"`.
- Repeating a create with the same `Idempotency-Key` returns the first result. Keys last 7 days.
- Send the `version` you loaded when editing. If someone changed it since, you get `409`.

---

## Backup, restore, update

**Back up** (safe while running), then copy it off the machine:

```sh
docker compose exec app python -m app.cli backup
docker compose cp app:/data/backups ./backups
```

A backup holds your full history and the original statements, **unencrypted**, so store it somewhere encrypted. Keep a copy of `.env`
separately. Old backups are not deleted for you.

**Restore** from a file inside `/data/backups`. Current data is moved aside, not deleted:

```sh
docker compose stop app
docker compose run --rm app python -m app.cli restore /data/backups/<file>.tar.gz --yes
docker compose up -d
```

On a new machine, install first with your old `.env`, then `docker compose cp ./backups app:/data/` before restoring.

**Update:** back up, then `git pull && docker compose up -d --build`.

**Uninstall:** `docker compose down` keeps your data. `docker compose down -v` **permanently deletes it**.

---

## Security

```
browser / phone ──> gateway (Caddy) ──> app (API, web UI, worker) ──> SQLite volume
                       │    └─────────> ntfy
                       └── only way out: the one Ollama address you set
```

- `app` and `ntfy` are on a Docker network with no internet route. The gateway forwards only two Ollama calls.
- Containers run read-only, without extra privileges. Login attempts are rate limited.
- The database is **not** encrypted. Use full-disk encryption such as LUKS.
- Plain `http` on a LAN exposes your password to others on that network. Tailscale encrypts traffic for you. For a real https address, keep
  `BIND_ADDRESS=127.0.0.1`, run `tailscale serve --bg 8080`, and set `COOKIE_SECURE=true`.
- Do not publish the dashboard to the internet. A domain can point at the Tailscale address. To accept only SMS from outside, see the disabled block in the [Caddyfile](Caddyfile).

---

## Troubleshooting

Start with `docker compose ps` and `docker compose logs --tail 50 app`.

| Problem | Fix |
|---|---|
| `set APP_PASSWORD in .env` | `.env` is missing or incomplete: [step 2](#2-create-the-configuration) |
| `app` keeps restarting with a validation error | `APP_PASSWORD` needs 10+ characters and `SECRET_KEY` 32+ |
| `cannot assign requested address` | `BIND_ADDRESS` is not an address of this machine. After a reboot, Tailscale may have started after Docker: run `docker compose up -d` again |
| `port is already allocated` | Change `APP_PORT` or `NTFY_PORT` |
| Cannot open it from another device | Check `BIND_ADDRESS`, and that both devices are on that network or Tailscale |
| You log in and are asked again | `COOKIE_SECURE=true` works only over https |
| "Too many failed logins" | Wait 15 minutes, or `docker compose restart app` |
| PDF "needs a password" | Often part of your name plus date of birth or card digits; your bank's email says |
| PDF "is probably a scan" | Download the e-statement or an Excel export |
| Card payment has no breakdown | Import that card's statement. Check the last 4 digits in Settings, and **Card payments** for suggested links |
| SMS says `review` | No single account matches its bank and last digits |
| Ollama stays offline | From the server, `curl http://<its-ip>:11434/api/tags` must answer |

**A PDF that will not import.** This prints its layout with letters replaced by `x` and digits by `9`, so you can share it. Read it through first.

```sh
docker compose exec -T app python -m app.cli inspect - < statement.pdf
docker compose exec -T -e PDF_PASSWORD='...' app python -m app.cli inspect - < locked.pdf
```

---

## Development

Python 3.13, FastAPI, SQLAlchemy and SQLite; React, TypeScript, Vite and ECharts. Read [AGENTS.md](AGENTS.md) for the code map and
the rules the code relies on.

```sh
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

```sh
cd frontend        # Node 22
npm ci
npm run build
```

GitHub Actions runs the tests, checks migrations, starts the full stack, and confirms the app cannot reach the internet.

**Never attach real statements, SMS, `.env` files or backups to an issue or commit.** Tests use synthetic data only.
