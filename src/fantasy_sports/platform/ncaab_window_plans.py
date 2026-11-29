"""
Persistence and publishing lifecycle for platform-wide NCAAB season window plans.

Follows docs/ncaab_spec.md settled rule 5:
- Each NCAAB season has one window plan shared by every NCAAB league (28 windows by default).
- A draft plan is generated from the optimizer in ``platform/ncaab_windows.py`` and stored in
  ``ncaab_window_plans`` + ``ncaab_windows``.
- The plan is published and then frozen before the season's first lock.
- Once frozen, neither the plan nor its windows can be modified or replaced.
- A postponed (or newly added) game maps to whichever frozen window holds its new start time via
  the pure function :func:`fantasy_sports.platform.ncaab_windows.window_for_game`.
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable

from sqlalchemy.orm import Session, selectinload

from fantasy_sports.platform import ncaab_windows as nw
from fantasy_sports.platform.db.models.ncaab_windows import NcaabWindow, NcaabWindowPlan

STATUS_DRAFT = "draft"
STATUS_PUBLISHED = "published"
STATUS_FROZEN = "frozen"
VALID_STATUSES = (STATUS_DRAFT, STATUS_PUBLISHED, STATUS_FROZEN)

DEFAULT_WINDOW_COUNT = nw.DEFAULT_WINDOW_COUNT


class WindowPlanError(ValueError):
    """Base error for NCAAB window plan persistence and lifecycle rules."""


class FrozenPlanError(WindowPlanError):
    """Raised when an operation attempts to modify a frozen NCAAB window plan."""


class PlanStateError(WindowPlanError):
    """Raised when a lifecycle transition or operation is invalid for the plan's current status."""


def _utcnow(now: dt.datetime | None = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        return (now - now.utcoffset()).replace(tzinfo=None)
    return now


def _validate_optimizer_plan(plan: nw.WindowPlan) -> None:
    if not plan.per_window:
        raise WindowPlanError("WindowPlan must contain at least one window")
    if len(plan.boundaries) != len(plan.per_window) + 1:
        raise WindowPlanError("WindowPlan boundaries do not match per_window count")
    for prev, nxt in zip(plan.per_window, plan.per_window[1:]):
        if prev.end != nxt.start:
            raise WindowPlanError("WindowPlan windows must be contiguous")
    for w in plan.per_window:
        if w.start.tzinfo is not None or w.end.tzinfo is not None:
            raise WindowPlanError("WindowPlan boundaries must be naive US Eastern datetimes")
        if w.end <= w.start:
            raise WindowPlanError("Each window must have end > start")


def _validate_stored_windows(plan: NcaabWindowPlan) -> list[NcaabWindow]:
    windows = sorted(plan.windows, key=lambda w: w.window_index)
    if len(windows) != plan.window_count or not windows:
        raise WindowPlanError(
            f"Season {plan.season} plan has {len(windows)} windows, expected {plan.window_count}"
        )
    for expected_idx, w in enumerate(windows, start=1):
        if w.window_index != expected_idx:
            raise WindowPlanError(
                f"Season {plan.season} windows must be numbered 1..{plan.window_count}"
            )
        if w.ends_at_et <= w.starts_at_et:
            raise WindowPlanError(f"Window {w.window_index} has ends_at_et <= starts_at_et")
    for prev, nxt in zip(windows, windows[1:]):
        if prev.ends_at_et != nxt.starts_at_et:
            raise WindowPlanError(
                f"Windows {prev.window_index} and {nxt.window_index} are not contiguous"
            )
    return windows


def get_window_plan(db: Session, season: int) -> NcaabWindowPlan | None:
    """Return the stored window plan for ``season`` (with windows loaded in order), or ``None``."""
    return (
        db.query(NcaabWindowPlan)
        .options(selectinload(NcaabWindowPlan.windows))
        .filter(NcaabWindowPlan.season == season)
        .one_or_none()
    )


def save_draft_window_plan(
    db: Session,
    season: int,
    plan: nw.WindowPlan,
    *,
    step_hours: int = 4,
    min_hours: float = 24.0,
    max_hours: float = 336.0,
    now: dt.datetime | None = None,
) -> NcaabWindowPlan:
    """Create or replace the draft window plan for ``season`` from an optimizer :class:`WindowPlan`.

    Replaces an existing ``draft`` or ``published`` plan (resetting status to ``draft`` and clearing
    ``published_at`` so it must be explicitly published again).  Refuses to modify a ``frozen`` plan.
    """
    _validate_optimizer_plan(plan)
    ts = _utcnow(now)

    existing = get_window_plan(db, season)
    if existing is not None:
        if existing.status == STATUS_FROZEN:
            raise FrozenPlanError(
                f"NCAAB window plan for season {season} is frozen and cannot be modified"
            )
        existing.window_count = len(plan.per_window)
        existing.status = STATUS_DRAFT
        existing.step_hours = step_hours
        existing.min_hours = min_hours
        existing.max_hours = max_hours
        existing.expected_empty_slot_windows = plan.cost
        existing.expected_surplus_games = plan.surplus
        existing.published_at = None
        existing.frozen_at = None
        existing.updated_at = ts
        existing.windows.clear()
        db.flush()
        record = existing
    else:
        record = NcaabWindowPlan(
            season=season,
            window_count=len(plan.per_window),
            status=STATUS_DRAFT,
            step_hours=step_hours,
            min_hours=min_hours,
            max_hours=max_hours,
            expected_empty_slot_windows=plan.cost,
            expected_surplus_games=plan.surplus,
            created_at=ts,
            updated_at=ts,
            published_at=None,
            frozen_at=None,
        )
        db.add(record)
        db.flush()

    for idx, w in enumerate(plan.per_window, start=1):
        record.windows.append(
            NcaabWindow(
                window_index=idx,
                starts_at_et=w.start,
                ends_at_et=w.end,
                hours=w.hours,
                coverage=w.coverage,
                team_games=w.team_games,
                surplus_per_team=w.surplus_per_team,
                expected_empty=w.expected_empty,
                expected_surplus=w.expected_surplus,
            )
        )
    db.flush()
    return record


def build_draft_window_plan(
    db: Session,
    season: int,
    rows: Iterable[nw.GameRow],
    team_ids: Iterable[int],
    start_et: dt.datetime,
    end_et: dt.datetime,
    *,
    n_windows: int = DEFAULT_WINDOW_COUNT,
    step_hours: int = 4,
    min_hours: float = 24.0,
    max_hours: float = 336.0,
    starters: int = nw.STARTER_SLOTS,
    roster_size: int = nw.ROSTER_SIZE,
    now: dt.datetime | None = None,
) -> NcaabWindowPlan:
    """Run the optimizer for ``season`` (default 28 windows) and save the resulting draft plan."""
    existing = get_window_plan(db, season)
    if existing is not None and existing.status == STATUS_FROZEN:
        raise FrozenPlanError(
            f"NCAAB window plan for season {season} is frozen and cannot be regenerated"
        )
    grid = nw.build_grid(start_et, end_et, step_hours=step_hours)
    cov = nw.coverage_table(rows, team_ids, grid, max_hours=max_hours)
    plan = nw.optimize_windows(
        cov,
        n_windows,
        min_hours=min_hours,
        max_hours=max_hours,
        step_hours=step_hours,
        starters=starters,
        roster_size=roster_size,
    )
    return save_draft_window_plan(
        db,
        season,
        plan,
        step_hours=step_hours,
        min_hours=min_hours,
        max_hours=max_hours,
        now=now,
    )


def publish_window_plan(
    db: Session,
    season: int,
    *,
    now: dt.datetime | None = None,
) -> NcaabWindowPlan:
    """Publish a ``draft`` window plan so NCAAB leagues can inspect it before it is frozen."""
    record = get_window_plan(db, season)
    if record is None:
        raise WindowPlanError(f"No NCAAB window plan exists for season {season}")
    if record.status == STATUS_FROZEN:
        raise FrozenPlanError(
            f"NCAAB window plan for season {season} is frozen and cannot be modified"
        )
    if record.status != STATUS_DRAFT:
        raise PlanStateError(
            f"NCAAB window plan for season {season} is '{record.status}', expected 'draft'"
        )
    _validate_stored_windows(record)
    ts = _utcnow(now)
    record.status = STATUS_PUBLISHED
    record.published_at = ts
    record.updated_at = ts
    db.flush()
    return record


def freeze_window_plan(
    db: Session,
    season: int,
    *,
    now: dt.datetime | None = None,
) -> NcaabWindowPlan:
    """Freeze a ``published`` window plan before the season's first lock.

    Once frozen, boundaries are permanent and every subsequent edit attempt raises :class:`FrozenPlanError`.
    """
    record = get_window_plan(db, season)
    if record is None:
        raise WindowPlanError(f"No NCAAB window plan exists for season {season}")
    if record.status == STATUS_FROZEN:
        raise FrozenPlanError(
            f"NCAAB window plan for season {season} is already frozen and cannot be modified"
        )
    if record.status != STATUS_PUBLISHED:
        raise PlanStateError(
            f"NCAAB window plan for season {season} must be published before it can be frozen "
            f"(current status: '{record.status}')"
        )
    _validate_stored_windows(record)
    ts = _utcnow(now)
    record.status = STATUS_FROZEN
    record.frozen_at = ts
    record.updated_at = ts
    db.flush()
    return record


def to_frozen_plan(plan: NcaabWindowPlan) -> nw.FrozenWindowPlan:
    """Convert a persisted frozen :class:`NcaabWindowPlan` into a pure :class:`FrozenWindowPlan`."""
    if plan.status != STATUS_FROZEN or plan.frozen_at is None:
        raise PlanStateError(
            f"NCAAB window plan for season {plan.season} is '{plan.status}', not frozen"
        )
    windows = _validate_stored_windows(plan)
    return nw.FrozenWindowPlan(
        season=plan.season,
        frozen_at=plan.frozen_at,
        windows=tuple(
            nw.FrozenWindow(
                window_index=w.window_index,
                start_et=w.starts_at_et,
                end_et=w.ends_at_et,
            )
            for w in windows
        ),
    )


def get_frozen_window_plan(db: Session, season: int) -> nw.FrozenWindowPlan | None:
    """Return the pure :class:`FrozenWindowPlan` for ``season``, or ``None`` if none is frozen yet."""
    record = get_window_plan(db, season)
    if record is None or record.status != STATUS_FROZEN:
        return None
    return to_frozen_plan(record)


def map_game_to_frozen_window(
    db: Session,
    season: int,
    game_start: dt.datetime | str,
    *,
    is_utc: bool = True,
) -> nw.FrozenWindow | None:
    """Look up the frozen plan for ``season`` and map ``game_start`` to its frozen window (or ``None``)."""
    frozen = get_frozen_window_plan(db, season)
    if frozen is None:
        raise PlanStateError(f"No frozen NCAAB window plan exists for season {season}")
    return nw.window_for_game(frozen, game_start, is_utc=is_utc)
