"""
NCAAB season window plan tables (docs/ncaab_spec.md settled rule 5).

One window plan per NCAAB season, shared by every NCAAB league (28 windows by default).
A plan moves through ``draft`` -> ``published`` -> ``frozen``; once frozen, neither the plan
nor its window rows may be changed or deleted.
"""

from __future__ import annotations

import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    event,
    func,
    inspect as sa_inspect,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from fantasy_sports.platform.db.base import Base


class NcaabWindowPlan(Base):
    """One platform-wide window plan per NCAAB season (CBBD season year, e.g. 2026 = 2025-26)."""

    __tablename__ = "ncaab_window_plans"
    __table_args__ = (
        CheckConstraint("window_count >= 1", name="ck_ncaab_window_plan_window_count"),
        CheckConstraint(
            "status IN ('draft', 'published', 'frozen')",
            name="ck_ncaab_window_plan_status",
        ),
        CheckConstraint(
            "status <> 'frozen' OR frozen_at IS NOT NULL",
            name="ck_ncaab_window_plan_frozen_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    window_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    step_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=4, server_default="4"
    )
    min_hours: Mapped[float] = mapped_column(
        Float, nullable=False, default=24.0, server_default="24.0"
    )
    max_hours: Mapped[float] = mapped_column(
        Float, nullable=False, default=336.0, server_default="336.0"
    )
    expected_empty_slot_windows: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_surplus_games: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
    published_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    frozen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    windows: Mapped[list["NcaabWindow"]] = relationship(
        back_populates="plan",
        order_by="NcaabWindow.window_index",
        cascade="all, delete-orphan",
    )


class NcaabWindow(Base):
    """One window in an NCAAB season plan: half-open Eastern interval ``[starts_at_et, ends_at_et)``."""

    __tablename__ = "ncaab_windows"
    __table_args__ = (
        UniqueConstraint("plan_id", "window_index", name="uq_ncaab_window_plan_index"),
        CheckConstraint("window_index >= 1", name="ck_ncaab_window_index_positive"),
        CheckConstraint("ends_at_et > starts_at_et", name="ck_ncaab_window_time_order"),
        CheckConstraint("hours > 0", name="ck_ncaab_window_hours_positive"),
        Index("ix_ncaab_windows_plan_bounds", "plan_id", "starts_at_et", "ends_at_et"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("ncaab_window_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    window_index: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at_et: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    ends_at_et: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    hours: Mapped[float] = mapped_column(Float, nullable=False)
    coverage: Mapped[float | None] = mapped_column(Float, nullable=True)
    team_games: Mapped[float | None] = mapped_column(Float, nullable=True)
    surplus_per_team: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_empty: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_surplus: Mapped[float | None] = mapped_column(Float, nullable=True)

    plan: Mapped["NcaabWindowPlan"] = relationship(back_populates="windows")


@event.listens_for(NcaabWindowPlan, "before_update")
def _prevent_frozen_plan_update(_mapper, _connection, target: NcaabWindowPlan) -> None:
    hist = sa_inspect(target).attrs.status.history
    prev_status = hist.deleted[0] if hist.deleted else target.status
    if prev_status == "frozen":
        raise ValueError(
            f"NCAAB window plan for season {target.season} is frozen and cannot be modified"
        )


@event.listens_for(NcaabWindowPlan, "before_delete")
def _prevent_frozen_plan_delete(_mapper, _connection, target: NcaabWindowPlan) -> None:
    if target.status == "frozen":
        raise ValueError(
            f"NCAAB window plan for season {target.season} is frozen and cannot be deleted"
        )


def _check_parent_plan_not_frozen(_mapper, connection, target: NcaabWindow) -> None:
    if target.plan_id is None:
        return
    status = connection.execute(
        text("SELECT status FROM ncaab_window_plans WHERE id = :plan_id"),
        {"plan_id": target.plan_id},
    ).scalar_one_or_none()
    if status == "frozen":
        raise ValueError(
            f"Windows of frozen NCAAB window plan (plan_id={target.plan_id}) cannot be modified"
        )


event.listen(NcaabWindow, "before_insert", _check_parent_plan_not_frozen)
event.listen(NcaabWindow, "before_update", _check_parent_plan_not_frozen)
event.listen(NcaabWindow, "before_delete", _check_parent_plan_not_frozen)
