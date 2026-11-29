"""Smoke test for NCAAB window plans persistence, migration, lifecycle, and postponed-game mapping.

Tests on a fresh throwaway SQLite database inside a temporary directory (never touches fantasy.db):
  1. Alembic migration ``b7e4c1a9d3f6`` upgrades cleanly from scratch, downgrades one step, and re-upgrades.
  2. Offline ``alembic upgrade head --sql`` renders cleanly.
  3. Draft plan creation from the optimizer (default 28 windows) on real 2025-26 NCAAB schedule data.
  4. Draft replacement, publish transition, re-drafting a published plan, and freeze transition.
  5. Refusal to edit, re-draft, re-publish, re-freeze, or delete a frozen plan (service layer + ORM guards)
     and database constraints (unique season, frozen_at required when frozen).
  6. Pure ``window_for_game`` and DB ``map_game_to_frozen_window`` mapping: normal games, postponed games
     moving to a later window, games exactly on window boundaries, and games outside the season span.

Run from the repository root:
    .\\.venv-api\\Scripts\\python.exe scripts/seed_ncaab_window_plans_smoke_test.py
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import ncaab_window_curve as curve  # noqa: E402
from fantasy_sports.platform import ncaab_window_plans as nwp  # noqa: E402
from fantasy_sports.platform import ncaab_windows as nw  # noqa: E402
from fantasy_sports.platform.db.models.ncaab_windows import NcaabWindow, NcaabWindowPlan  # noqa: E402

checks = 0


def check(cond: bool, msg: str) -> None:
    global checks
    checks += 1
    assert cond, msg


def run_alembic(args: list[str], db_url: str) -> str:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"alembic {' '.join(args)} failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ncaab_window_plans_test_") as tmp:
        db_file = Path(tmp) / "ncaab_window_plans_test.db"
        db_url = f"sqlite:///{db_file.as_posix()}"

        # 1. Alembic migration applies cleanly to a fresh DB, downgrades one step, and re-upgrades.
        run_alembic(["upgrade", "head"], db_url)
        engine = sa.create_engine(db_url, connect_args={"check_same_thread": False})
        insp = sa.inspect(engine)
        tables = set(insp.get_table_names())
        check("ncaab_window_plans" in tables and "ncaab_windows" in tables, "migration created both NCAAB window tables")
        engine.dispose()

        run_alembic(["downgrade", "-1"], db_url)
        engine = sa.create_engine(db_url, connect_args={"check_same_thread": False})
        tables_after_down = set(sa.inspect(engine).get_table_names())
        check(
            "ncaab_window_plans" not in tables_after_down and "ncaab_windows" not in tables_after_down,
            "downgrade dropped both NCAAB window tables",
        )
        engine.dispose()

        run_alembic(["upgrade", "head"], db_url)
        sql_out = run_alembic(["upgrade", "a3c7e1f5d9b2:b7e4c1a9d3f6", "--sql"], db_url)
        check("CREATE TABLE ncaab_window_plans" in sql_out and "CREATE TABLE ncaab_windows" in sql_out, "offline SQL ok")
        print("1. Alembic upgrade/downgrade/upgrade + offline SQL on fresh DB: ok")

        engine = sa.create_engine(db_url, connect_args={"check_same_thread": False})
        Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        db = Session()

        try:
            # Load real 2025-26 NCAAB schedule from analysis/
            rows_26, teams_26, start_26, end_26 = curve.load_season(2026)

            # 2. Build default 28-window draft plan from the optimizer.
            t_draft = dt.datetime(2025, 10, 15, 14, 0, 0)
            plan = nwp.build_draft_window_plan(
                db, 2026, rows_26, teams_26, start_26, end_26, now=t_draft
            )
            db.commit()

            loaded = nwp.get_window_plan(db, 2026)
            check(loaded is not None, "draft plan stored")
            check(loaded.season == 2026, "season stored")
            check(loaded.window_count == 28, f"default window count is 28, got {loaded.window_count}")
            check(loaded.status == nwp.STATUS_DRAFT, f"initial status is draft, got {loaded.status}")
            check(loaded.published_at is None and loaded.frozen_at is None, "not published or frozen yet")
            check(len(loaded.windows) == 28, f"28 window rows stored, got {len(loaded.windows)}")
            check(loaded.windows[0].window_index == 1 and loaded.windows[-1].window_index == 28, "1..28 indexing")
            check(loaded.windows[0].starts_at_et == start_26 and loaded.windows[-1].ends_at_et == end_26, "exact span")
            check(
                all(a.ends_at_et == b.starts_at_et for a, b in zip(loaded.windows, loaded.windows[1:])),
                "stored windows are contiguous",
            )
            check(nwp.get_frozen_window_plan(db, 2026) is None, "draft plan is not returned as frozen")

            # Cannot freeze a draft before publishing.
            try:
                nwp.freeze_window_plan(db, 2026)
                check(False, "freezing a draft must raise PlanStateError")
            except nwp.PlanStateError:
                check(True, "cannot freeze draft without publishing first")

            # Cannot map games before the plan is frozen.
            try:
                nwp.to_frozen_plan(loaded)
                check(False, "to_frozen_plan must refuse draft")
            except nwp.PlanStateError:
                check(True, "to_frozen_plan refuses draft")
            print("2. Default 28-window draft creation and draft guards: ok")

            # 3. Draft can be replaced, published, and even re-drafted before freezing.
            plan_31 = nwp.build_draft_window_plan(
                db, 2026, rows_26, teams_26, start_26, end_26, n_windows=31, now=dt.datetime(2025, 10, 16, 12, 0)
            )
            db.commit()
            check(plan_31.window_count == 31 and len(plan_31.windows) == 31, "draft replaced with 31 windows")

            t_pub1 = dt.datetime(2025, 10, 20, 12, 0, 0)
            pub = nwp.publish_window_plan(db, 2026, now=t_pub1)
            db.commit()
            check(pub.status == nwp.STATUS_PUBLISHED and pub.published_at == t_pub1 and pub.frozen_at is None, "published")

            # Publishing an already-published plan raises PlanStateError.
            try:
                nwp.publish_window_plan(db, 2026)
                check(False, "re-publishing must raise PlanStateError")
            except nwp.PlanStateError:
                check(True, "re-publishing raises PlanStateError")

            # Before freezing, a published plan can still be replaced by a new draft (resets to draft).
            redraft = nwp.build_draft_window_plan(
                db, 2026, rows_26, teams_26, start_26, end_26, now=dt.datetime(2025, 10, 25, 12, 0)
            )
            db.commit()
            check(
                redraft.status == nwp.STATUS_DRAFT
                and redraft.window_count == 28
                and len(redraft.windows) == 28
                and redraft.published_at is None,
                "replacing a published plan resets to 28-window draft",
            )

            # Publish and then freeze before the season's first lock.
            t_pub2 = dt.datetime(2025, 10, 28, 12, 0, 0)
            t_freeze = dt.datetime(2025, 11, 2, 18, 0, 0)
            nwp.publish_window_plan(db, 2026, now=t_pub2)
            frozen_row = nwp.freeze_window_plan(db, 2026, now=t_freeze)
            db.commit()
            check(
                frozen_row.status == nwp.STATUS_FROZEN
                and frozen_row.published_at == t_pub2
                and frozen_row.frozen_at == t_freeze,
                "plan is published then frozen with timestamps",
            )
            print("3. Draft -> replace -> publish -> re-draft -> publish -> freeze lifecycle: ok")

            # 4. Frozen plan refuses every edit attempt (service layer + ORM guards + DB constraints).
            try:
                nwp.build_draft_window_plan(db, 2026, rows_26, teams_26, start_26, end_26, n_windows=24)
                check(False, "build_draft_window_plan must refuse frozen plan")
            except nwp.FrozenPlanError:
                check(True, "build_draft_window_plan refuses frozen plan")

            grid_26 = nw.build_grid(start_26, end_26, 4)
            cov_26 = nw.coverage_table(rows_26, teams_26, grid_26, max_hours=336)
            alt_plan = nw.optimize_windows(cov_26, 24, min_hours=24, max_hours=336, step_hours=4)
            try:
                nwp.save_draft_window_plan(db, 2026, alt_plan)
                check(False, "save_draft_window_plan must refuse frozen plan")
            except nwp.FrozenPlanError:
                check(True, "save_draft_window_plan refuses frozen plan")

            try:
                nwp.publish_window_plan(db, 2026)
                check(False, "publish_window_plan must refuse frozen plan")
            except nwp.FrozenPlanError:
                check(True, "publish_window_plan refuses frozen plan")

            try:
                nwp.freeze_window_plan(db, 2026)
                check(False, "freeze_window_plan must refuse already-frozen plan")
            except nwp.FrozenPlanError:
                check(True, "freeze_window_plan refuses already-frozen plan")

            # Direct ORM mutation of frozen plan status or window row must fail.
            frozen_row.status = nwp.STATUS_DRAFT
            try:
                db.flush()
                check(False, "ORM update on frozen NcaabWindowPlan must fail")
            except ValueError:
                db.rollback()
                check(True, "ORM update on frozen NcaabWindowPlan blocked")

            frozen_row = nwp.get_window_plan(db, 2026)
            assert frozen_row is not None
            frozen_row.windows[0].ends_at_et = frozen_row.windows[0].ends_at_et + dt.timedelta(hours=4)
            try:
                db.flush()
                check(False, "ORM update on frozen NcaabWindow must fail")
            except ValueError:
                db.rollback()
                check(True, "ORM update on frozen NcaabWindow blocked")

            frozen_row = nwp.get_window_plan(db, 2026)
            assert frozen_row is not None
            db.delete(frozen_row)
            try:
                db.flush()
                check(False, "ORM delete on frozen NcaabWindowPlan must fail")
            except ValueError:
                db.rollback()
                check(True, "ORM delete on frozen NcaabWindowPlan blocked")

            # DB unique constraint: only one plan per season.
            db.add(NcaabWindowPlan(season=2026, window_count=28, status="draft"))
            try:
                db.flush()
                check(False, "second plan for same season must fail unique constraint")
            except IntegrityError:
                db.rollback()
                check(True, "DB enforces one plan per season")

            # DB check constraint: frozen plan requires frozen_at.
            db.add(NcaabWindowPlan(season=2027, window_count=28, status="frozen", frozen_at=None))
            try:
                db.flush()
                check(False, "frozen plan with NULL frozen_at must fail check constraint")
            except IntegrityError:
                db.rollback()
                check(True, "DB enforces frozen_at IS NOT NULL when frozen")
            print("4. Frozen immutability (service + ORM + DB constraints): ok")

            # 5. Postponed-game mapping and exact boundary behavior against the frozen plan.
            frozen_plan = nwp.get_frozen_window_plan(db, 2026)
            check(frozen_plan is not None and frozen_plan.window_count == 28, "loaded FrozenWindowPlan")
            assert frozen_plan is not None

            w1 = frozen_plan.windows[0]
            w4 = frozen_plan.windows[3]
            w10 = frozen_plan.windows[9]
            w11 = frozen_plan.windows[10]
            w28 = frozen_plan.windows[-1]

            # Original tip in window 4, postponed to window 10 (both in EST = UTC-5 -> UTC = ET + 5h).
            H = dt.timedelta(hours=1)
            orig_utc = w4.start_et + dt.timedelta(hours=15) + 5 * H
            postponed_utc = w10.start_et + dt.timedelta(hours=15) + 5 * H
            check(nw.window_for_game(frozen_plan, orig_utc) == w4, "original game -> window 4")
            check(nw.window_for_game(frozen_plan, postponed_utc) == w10, "postponed game -> window 10")
            check(nwp.map_game_to_frozen_window(db, 2026, postponed_utc) == w10, "DB helper maps postponed game")

            # Postponed game landing EXACTLY on the boundary between window 10 and window 11 -> window 11.
            boundary_et = w10.end_et
            check(boundary_et == w11.start_et, "contiguous boundary 10/11")
            boundary_utc = boundary_et + 5 * H
            check(nw.window_for_game(frozen_plan, boundary_utc) == w11, "exact boundary 10/11 -> window 11 (UTC)")
            check(
                nw.window_for_game(frozen_plan, boundary_utc - dt.timedelta(seconds=1)) == w10,
                "1s before boundary 10/11 -> window 10 (UTC)",
            )
            check(nw.window_for_game(frozen_plan, boundary_et, is_utc=False) == w11, "exact boundary 10/11 -> window 11 (ET)")

            # First boundary, last boundary, before season, postponed past season end.
            check(nw.window_for_game(frozen_plan, w1.start_et, is_utc=False) == w1, "exact season start -> window 1")
            check(
                nw.window_for_game(frozen_plan, w1.start_et - dt.timedelta(seconds=1), is_utc=False) is None,
                "1s before season start -> None",
            )
            check(nw.window_for_game(frozen_plan, w28.end_et, is_utc=False) is None, "exact season end -> None")
            check(
                nw.window_for_game(frozen_plan, w28.end_et + dt.timedelta(days=5), is_utc=False) is None,
                "postponed past season end -> None",
            )

            # Separate season (2025) works independently.
            rows_25, teams_25, start_25, end_25 = curve.load_season(2025)
            plan_25 = nwp.build_draft_window_plan(db, 2025, rows_25, teams_25, start_25, end_25)
            db.commit()
            check(plan_25.season == 2025 and plan_25.window_count == 28 and plan_25.status == "draft", "2025 plan independent")
            print("5. Postponed-game mapping, exact boundaries, outside-season None, multi-season isolation: ok")
        finally:
            db.close()
            engine.dispose()

    print(f"\nall {checks} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
