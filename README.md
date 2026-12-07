# FantasyMotion

> **Your league. Your rules. Your universe.**

A single-site fantasy platform for major sports. Shared league mechanics live
once in the platform layer; each sport supplies only its provider integrations,
scoring rules, and sport-specific persistence.

Football (NCAAF first, NFL next) is the current working implementation.
Hockey (NHL) has a written scoring/roster spec and its data model stood up
(see below); the baseball, basketball, and hockey package boundaries are
otherwise ready for MLB, NBA, and further NHL work without duplicating site
infrastructure.

## Repository layout

```text
src/fantasy_sports/
  api/                     one API for the site
  platform/db/             shared users, leagues, drafts, rosters, and schedules
  sports/
    football/              shared football scoring plus college/pro adapters
    baseball/              MLB module boundary
    basketball/            NBA module boundary
    hockey/                NHL module boundary
web/static/                site assets served by the API
migrations/                one Alembic history for every sport
scripts/                   seeding and operational commands
docs/                      architecture and data contracts
```

See [docs/architecture.md](docs/architecture.md) for placement and branch rules,
[the football spec](src/fantasy_sports/sports/football/README.md) for EPA
scoring details, and [the hockey spec](src/fantasy_sports/sports/hockey/README.md)
for xG-based scoring and roster rules.

## Branch model

`main` is the single integration branch, the GitHub default branch, and the
branch Vercel deploys to Production. Sport work belongs in short-lived feature
branches and returns to `main`; sports do not get permanent branches.

## Setup

Create the API environment and install the application in editable mode:

```powershell
python -m venv .venv-api
.venv-api\Scripts\Activate.ps1
pip install -e .
alembic upgrade head
uvicorn fantasy_sports.api.main:app --reload
```

The API and web UI run in the same process. Open the API documentation at
`http://127.0.0.1:8000/docs` or the current draft board at
`http://127.0.0.1:8000/static/draft-board.html`.

## Vercel deployment

Vercel loads the root `app.py` entrypoint and serves the FastAPI application as
one Python function. The existing `web/static` mount remains part of that app.

Production requires a persistent Postgres database. Add `DATABASE_URL` (or
`POSTGRES_URL`) to the Vercel project for Production and Preview; the app
intentionally refuses to use SQLite when `VERCEL` is set because function-local
files are ephemeral. Before sending production traffic to a new database, run
the migrations from a trusted workstation. Do the same before deploying any change that adds a
migration, or the deployed app returns 500s on the missing columns (deploys do not run migrations):

```powershell
$env:DATABASE_URL = "<production-postgres-url>"
.venv-api\Scripts\python.exe -m alembic upgrade head
```

The bundled frontend is same-origin and needs no CORS configuration. If a
separate frontend must call the API, set `CORS_ALLOWED_ORIGINS` to a
comma-separated allowlist of exact origins.

If `DATABASE_URL` is missing on Vercel the site still starts: pages load, API
calls answer 503 with a plain message, and `/health/details` reports what is
wrong. After a deploy, open `/health/details` to check the database:

- `"database": "not_configured: ..."` - add `DATABASE_URL` in Vercel and redeploy.
- `"database": "unreachable (...)"` - the database is down, paused, or the URL is wrong.
- `"schema": "behind: ..."` or `"empty: ..."` - run `alembic upgrade head` against it.

Environment variables the deployed app reads (names only):

| Name | Needed | Purpose |
|---|---|---|
| `DATABASE_URL` (or `POSTGRES_URL`) | Yes | Postgres connection string |
| `CORS_ALLOWED_ORIGINS` | No | Only for a frontend on another origin |
| `FSC_SMTP_HOST`, `FSC_SMTP_PORT`, `FSC_SMTP_USER`, `FSC_SMTP_PASSWORD`, `FSC_SMTP_FROM`, `FSC_SMTP_STARTTLS` | No | Outgoing email; without `FSC_SMTP_HOST` emails are only recorded |
| `FSC_GRANT_ALL_PREMIUM` | No | `1` gives everyone premium; dev only, never in Production |
| `VERCEL` | Set by Vercel | Turns on the production guards |

`CFBD_API_KEY` is for the ingestion scripts on a workstation, not the website.

Then import the Git repository in Vercel or deploy it with Vercel CLI 48.1.8 or
newer. Confirm `/health`, `/static/index.html`, and one database-backed endpoint
after deployment. Do not run the data-ingestion scripts from a Vercel Function.

Football ingestion currently needs its separate legacy-compatible environment
because `cfbd` pins Pydantic below version 2:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:PYTHONPATH = "src"
```

Copy `.env.example` to `.env` and supply provider credentials before running
ingestion. Lookup data and Python packages are included by `pyproject.toml`.

## Free and Premium (Stripe Checkout, test mode)

Everything needed to play a season is free. Premium (per user, every sport) unlocks the features listed in
`PREMIUM_FEATURES` in `src/fantasy_sports/platform/entitlements.py`: Commissioner Mode and AI draft grades. Remove a
name from that tuple to make it free again. The pricing page is `/static/pricing.html`; display prices live in
`PLANS` in `src/fantasy_sports/platform/billing.py` and must match the Stripe prices.

Flow: `POST /billing/checkout` sends the user to Stripe's hosted checkout; Stripe calls `POST /billing/webhook`
(signature checked), which records the subscription in `user_subscriptions`; that row is what turns Premium on.
`POST /billing/portal` opens Stripe's page to cancel or change plan. Live keys are refused unless
`STRIPE_LIVE_MODE_APPROVED=yes`.

Settings (names only): `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_PREMIUM_MONTHLY`,
`STRIPE_PRICE_PREMIUM_YEARLY`, optional `FSC_PUBLIC_BASE_URL`. Run `alembic upgrade head` before deploying (adds
`user_subscriptions` and `billing_events`). Leave `FSC_GRANT_ALL_PREMIUM` unset in Production, or everyone is Premium.

Offline check: `.venv-api\Scripts\python.exe scripts/seed_billing_smoke_test.py`

## Local verification and demo data

Run the isolated API/database smoke test:

```powershell
.venv-api\Scripts\python.exe scripts/seed_smoke_test.py
```

Run the auction draft engine's smoke test (timed rounds, sealed bids, budget debits, tie-break):

```powershell
.venv-api\Scripts\python.exe scripts/seed_auction_smoke_test.py
```

Run the conference/program-size smoke test (baseline conferences, team placement, season goals, tier-balanced expansion):

```powershell
.venv-api\Scripts\python.exe scripts/seed_conference_smoke_test.py
```

Run the NHL stand-up smoke test (nhl universe, roster slot definitions, draft round-trip on the shared platform):

```powershell
.venv-api\Scripts\python.exe scripts/seed_hockey_smoke_test.py
```

Run the empty-database NHL league-creation smoke test (guest commissioner,
on-demand NHL reference data, six-position lineup, and team creation):

```powershell
.venv-api\Scripts\python.exe scripts/seed_hockey_league_creation_smoke_test.py
```

To reset and seed the local demo league with real CFBD roster and game data:

```powershell
.venv\Scripts\python.exe scripts/seed_demo_league.py
```

The demo seed intentionally drops and recreates the configured local database.
It creates a completed draft and a second open draft for the live draft board.
