import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from fantasy_sports.api.routers import (
    auction, banking, billing, chat, commissioner, draft, draft_broadcast, draft_grades, draft_reset, entitlements, league_home, league_leaders, leagues, media, mock_drafts, offline_draft, offline_phone, pecking_order, pickups, player_card, predraft_hub, recruiting, rosters, schedule, scoring, series_schedule, series_standings, sessions, simulator, teams, trades, watchlist, weekly_redraft,
)
from fantasy_sports.platform.db.models.core import League
from fantasy_sports.platform.db import session as db_session
from fantasy_sports.platform.db.session import DatabaseNotConfigured, get_db

FRONTEND_DIR = Path(__file__).resolve().parents[3] / "web" / "static"

app = FastAPI(
    title="FantasyMotion API",
    description=(
        "Your league. Your rules. Your universe. "
        "Shared API for the FantasyMotion multi-sport platform. See "
        "docs/data_contract.md for the plain-English schema summary."
    ),
    version="0.1.0",
)

cors_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(sessions.router)
app.include_router(entitlements.router)
app.include_router(billing.router)
app.include_router(league_home.router)
app.include_router(leagues.router)
app.include_router(teams.router)
app.include_router(draft.router)
app.include_router(draft_broadcast.router)
app.include_router(draft_grades.router)
app.include_router(draft_reset.router)
app.include_router(predraft_hub.router)
app.include_router(media.router)
app.include_router(weekly_redraft.router)
app.include_router(auction.router)
app.include_router(recruiting.router)
app.include_router(rosters.router)
app.include_router(scoring.router)
app.include_router(schedule.router)
app.include_router(series_schedule.router)
app.include_router(series_standings.router)
app.include_router(league_leaders.router)
app.include_router(player_card.router)
app.include_router(watchlist.router)
app.include_router(pickups.router)
app.include_router(pecking_order.router)
app.include_router(simulator.router)
app.include_router(banking.router)
app.include_router(trades.router)
app.include_router(commissioner.router)
app.include_router(mock_drafts.router)
app.include_router(offline_draft.router)
app.include_router(offline_phone.router)
app.include_router(chat.router)


@app.on_event("startup")
def close_lots_that_ended_while_down():
    """Offline auctions: a lot whose time ran out during a restart closes on its last accepted bid."""
    try:
        from fantasy_sports.platform import offline_live
        from fantasy_sports.platform.db.session import SessionLocal
        offline_live.close_expired_on_boot(SessionLocal)
    except Exception:
        pass


@app.middleware("http")
async def revalidate_static(request, call_next):
    """The pages and their scripts/styles change with every deploy: have browsers check (a cheap 304) instead of
    reusing a stale copy, so a fix like a missing CSS token shows up straight away."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.exception_handler(DatabaseNotConfigured)
def database_not_configured(request, exc):
    """No database setting on this deployment: say so plainly instead of crashing the whole function."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.get("/health")
def health():
    return {"status": "ok"}


REPO_ROOT = Path(__file__).resolve().parents[3]


def _schema_state() -> str:
    """Compare the database's migration revision with the newest one in this build (names only, no secrets)."""
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    heads = set(ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini"))).get_heads())
    with db_session.engine.connect() as conn:
        current = set(MigrationContext.configure(conn).get_current_heads())
    if not current:
        return "empty: run alembic upgrade head"
    return "up_to_date" if current == heads else "behind: run alembic upgrade head"


@app.get("/health/details", include_in_schema=False)
def health_details():
    """Deploy check: is a database configured, reachable, and migrated? Never shows the address or any secret."""
    if not db_session.DATABASE_CONFIGURED:
        return {"status": "degraded", "database": "not_configured: set DATABASE_URL (or POSTGRES_URL)",
                "schema": "unknown"}
    try:
        schema = _schema_state()
    except Exception as exc:  # noqa: BLE001 - report the kind of failure, never the connection string
        return {"status": "degraded", "database": f"unreachable ({type(exc).__name__})", "schema": "unknown"}
    status = "ok" if schema == "up_to_date" else "degraded"
    return {"status": status, "database": "reachable", "schema": schema}


@app.get("/l/{slug}", include_in_schema=False)
def league_by_slug(slug: str, db: Session = Depends(get_db)):
    """A league's custom URL: sends people to the league page."""
    row = db.query(League.id).filter(League.slug == slug.strip().lower()).first()
    if row is None:
        raise HTTPException(404, "League not found")
    return RedirectResponse(f"/static/league.html?league_id={row[0]}")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/static/index.html")


# Serves the single-site frontend (web/static/draft-board.html etc.) at
# /static/... - a real, working page hitting the API above, not a static
# mockup. One process (uvicorn) hosts both, so there's nothing else to run.
app.mount("/static", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")
