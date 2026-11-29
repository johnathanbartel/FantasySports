"""ncaab_window_plans

Adds ncaab_window_plans and ncaab_windows tables for platform-wide NCAAB season
window plans (docs/ncaab_spec.md settled rule 5: one plan per season, shared by
every NCAAB league, published and frozen before the season's first lock).

Revision ID: b7e4c1a9d3f6
Revises: a3c7e1f5d9b2
Create Date: 2026-11-29 11:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7e4c1a9d3f6"
down_revision: Union[str, Sequence[str], None] = "a3c7e1f5d9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "ncaab_window_plans" not in tables:
        op.create_table(
            "ncaab_window_plans",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("season", sa.Integer(), nullable=False),
            sa.Column("window_count", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
            sa.Column("step_hours", sa.Integer(), nullable=False, server_default="4"),
            sa.Column("min_hours", sa.Float(), nullable=False, server_default="24.0"),
            sa.Column("max_hours", sa.Float(), nullable=False, server_default="336.0"),
            sa.Column("expected_empty_slot_windows", sa.Float(), nullable=True),
            sa.Column("expected_surplus_games", sa.Float(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
            sa.Column("published_at", sa.DateTime(), nullable=True),
            sa.Column("frozen_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint("window_count >= 1", name="ck_ncaab_window_plan_window_count"),
            sa.CheckConstraint(
                "status IN ('draft', 'published', 'frozen')",
                name="ck_ncaab_window_plan_status",
            ),
            sa.CheckConstraint(
                "status <> 'frozen' OR frozen_at IS NOT NULL",
                name="ck_ncaab_window_plan_frozen_at",
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("season", name="uq_ncaab_window_plans_season"),
        )

    if "ncaab_windows" not in tables:
        op.create_table(
            "ncaab_windows",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("plan_id", sa.Integer(), nullable=False),
            sa.Column("window_index", sa.Integer(), nullable=False),
            sa.Column("starts_at_et", sa.DateTime(), nullable=False),
            sa.Column("ends_at_et", sa.DateTime(), nullable=False),
            sa.Column("hours", sa.Float(), nullable=False),
            sa.Column("coverage", sa.Float(), nullable=True),
            sa.Column("team_games", sa.Float(), nullable=True),
            sa.Column("surplus_per_team", sa.Float(), nullable=True),
            sa.Column("expected_empty", sa.Float(), nullable=True),
            sa.Column("expected_surplus", sa.Float(), nullable=True),
            sa.CheckConstraint("window_index >= 1", name="ck_ncaab_window_index_positive"),
            sa.CheckConstraint("ends_at_et > starts_at_et", name="ck_ncaab_window_time_order"),
            sa.CheckConstraint("hours > 0", name="ck_ncaab_window_hours_positive"),
            sa.ForeignKeyConstraint(
                ["plan_id"],
                ["ncaab_window_plans.id"],
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("plan_id", "window_index", name="uq_ncaab_window_plan_index"),
        )
        op.create_index("ix_ncaab_windows_plan_id", "ncaab_windows", ["plan_id"])
        op.create_index(
            "ix_ncaab_windows_plan_bounds",
            "ncaab_windows",
            ["plan_id", "starts_at_et", "ends_at_et"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "ncaab_windows" in tables:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("ncaab_windows")}
        if "ix_ncaab_windows_plan_bounds" in existing_indexes:
            op.drop_index("ix_ncaab_windows_plan_bounds", table_name="ncaab_windows")
        if "ix_ncaab_windows_plan_id" in existing_indexes:
            op.drop_index("ix_ncaab_windows_plan_id", table_name="ncaab_windows")
        op.drop_table("ncaab_windows")

    if "ncaab_window_plans" in tables:
        op.drop_table("ncaab_window_plans")
