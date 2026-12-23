"""League tables. League rows live in schema `league`.

`public.users` is a one-column stub on this metadata so `players.user_id` can
reference it. The league Alembic env ignores every object outside schema
`league`, so that stub is never migrated.

`agent_config_history.id` is a UUID primary key. `seasons.starting_cash` is
NUMERIC(14,4). `bars.v` is NUMERIC(20,6).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class LeagueBase(DeclarativeBase):
    metadata = MetaData(schema="league")


# Same MetaData so the foreign key resolves. schema="public" keeps it out of league.
public_users = Table(
    "users",
    LeagueBase.metadata,
    Column("id", Integer, primary_key=True),
    schema="public",
)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _text_array() -> Mapped[List[str]]:
    return mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )


class Player(LeagueBase):
    __tablename__ = "players"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("public.users.id", name="fk_players_user_id"),
        unique=True,
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    avatar_id: Mapped[str] = mapped_column(Text, nullable=False)
    xp: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _ts()


class League(LeagueBase):
    __tablename__ = "leagues"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False)
    invite_code: Mapped[Optional[str]] = mapped_column(Text, unique=True, nullable=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("players.id"), nullable=False)
    max_members: Mapped[int] = mapped_column(Integer, nullable=False, server_default="50")
    created_at: Mapped[datetime] = _ts()


class Season(LeagueBase):
    __tablename__ = "seasons"
    __table_args__ = (
        CheckConstraint(
            "status IN ('upcoming', 'active', 'finished')",
            name="ck_seasons_status",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    league_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leagues.id"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    starting_cash: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False, server_default="1000"
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)


class LeagueMember(LeagueBase):
    __tablename__ = "league_members"

    league_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leagues.id"), primary_key=True
    )
    player_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("players.id"), primary_key=True
    )
    joined_at: Mapped[datetime] = _ts()


_EXPERIMENT_ID = "experiment_id ~ '^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$'"


class Agent(LeagueBase):
    __tablename__ = "agents"
    __table_args__ = (
        UniqueConstraint(
            "league_id", "experiment_id", "name", name="uq_agents_league_experiment_name"
        ),
        CheckConstraint("mode IN ('autopilot', 'approve')", name="ck_agents_mode"),
        CheckConstraint(_EXPERIMENT_ID, name="ck_agents_experiment_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    player_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("players.id"), nullable=False)
    league_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("leagues.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(Text, nullable=False)
    style: Mapped[str] = mapped_column(Text, nullable=False)
    llm_model: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'unconfigured'")
    )
    grounding_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    interests: Mapped[List[str]] = _text_array()
    excluded_tickers: Mapped[List[str]] = _text_array()
    excluded_sectors: Mapped[List[str]] = _text_array()
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    config_version: Mapped[int] = mapped_column(Integer, nullable=False)
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )
    created_at: Mapped[datetime] = _ts()


class AgentConfigHistory(LeagueBase):
    __tablename__ = "agent_config_history"

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("agents.id"), nullable=False)
    config: Mapped[Any] = mapped_column(JSONB, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Portfolio(LeagueBase):
    __tablename__ = "portfolios"
    __table_args__ = (
        UniqueConstraint("agent_id", "season_id", "kind", name="uq_portfolios_agent_season_kind"),
        CheckConstraint("kind IN ('actual', 'ghost')", name="ck_portfolios_kind"),
        CheckConstraint("cash >= 0", name="ck_portfolios_cash_nonnegative"),
        CheckConstraint(_EXPERIMENT_ID, name="ck_portfolios_experiment_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("agents.id"), nullable=False)
    season_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("seasons.id"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    cash: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )
    created_at: Mapped[datetime] = _ts()


class Position(LeagueBase):
    __tablename__ = "positions"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_positions_qty_positive"),
        CheckConstraint("avg_cost >= 0", name="ck_positions_avg_cost_nonnegative"),
        CheckConstraint("cost_basis >= 0", name="ck_positions_cost_basis_nonnegative"),
    )

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("portfolios.id"), primary_key=True
    )
    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    cost_basis: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    updated_at: Mapped[datetime] = _ts()


class Order(LeagueBase):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="ck_orders_side"),
        CheckConstraint("source IN ('agent', 'player')", name="ck_orders_source"),
        CheckConstraint(
            "status IN ('pending_approval', 'accepted', 'rejected', 'queued', 'filled', 'expired', 'cancelled')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "(notional_usd IS NULL OR notional_usd > 0)"
            " AND (qty IS NULL OR qty > 0)"
            " AND (notional_usd IS NOT NULL OR qty IS NOT NULL)",
            name="ck_orders_size_positive",
        ),
        CheckConstraint(
            "source <> 'agent' OR rationale_id IS NOT NULL",
            name="ck_orders_agent_rationale",
        ),
        CheckConstraint(_EXPERIMENT_ID, name="ck_orders_experiment_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("portfolios.id"), nullable=False
    )
    ticker: Mapped[str] = mapped_column(Text, nullable=False)
    side: Mapped[str] = mapped_column(Text, nullable=False)
    notional_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    qty: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 6), nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reject_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rationale_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid, ForeignKey("rationales.id", name="fk_orders_rationale_id"), nullable=True
    )
    cycle_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = _ts()
    game_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kafka_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )


class Fill(LeagueBase):
    __tablename__ = "fills"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_fills_price_positive"),
        CheckConstraint("qty > 0", name="ck_fills_qty_positive"),
        CheckConstraint(_EXPERIMENT_ID, name="ck_fills_experiment_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("orders.id"), unique=True, nullable=False
    )
    price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    slippage_bps: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    bar_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    filled_at: Mapped[datetime] = _ts()
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )


class Rationale(LeagueBase):
    __tablename__ = "rationales"
    __table_args__ = (
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_rationales_confidence",
        ),
        CheckConstraint(
            "system OR (cardinality(news_ids) > 0"
            " AND array_position(news_ids, NULL) IS NULL"
            " AND NOT ('' = ANY(news_ids)))",
            name="ck_rationales_news_or_system",
        ),
        CheckConstraint(
            "system OR (grounding = false AND grounding_kind IS NULL)"
            " OR (grounding = true AND grounding_kind IS NOT NULL"
            " AND ((grounding_kind = 'direct' AND jsonb_array_length(graph_path) = 0)"
            " OR (grounding_kind = 'path' AND jsonb_array_length(graph_path) > 0)))",
            name="ck_rationales_graph_or_system",
        ),
        CheckConstraint(
            "grounding_kind IS NULL OR grounding_kind IN ('direct', 'path')",
            name="ck_rationales_grounding_kind",
        ),
        CheckConstraint(
            "system = true OR cycle_id IS NOT NULL",
            name="ck_rationales_cycle_or_system",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    cycle_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(3, 2), nullable=False)
    news_ids: Mapped[List[str]] = _text_array()
    graph_path: Mapped[Any] = mapped_column(JSONB, nullable=False)
    validated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    grounding: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    grounding_kind: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts()


class AgentCycle(LeagueBase):
    __tablename__ = "agent_cycles"
    __table_args__ = (
        CheckConstraint(
            "cost_status IN ('reported', 'priced', 'unknown')",
            name="ck_agent_cycles_cost_status",
        ),
        CheckConstraint(
            "(cost_status = 'unknown' AND cost_usd IS NULL)"
            " OR (cost_status IN ('reported', 'priced') AND cost_usd IS NOT NULL)",
            name="ck_agent_cycles_cost_known",
        ),
        CheckConstraint(
            "cost_usd IS NULL OR cost_usd >= 0",
            name="ck_agent_cycles_cost_nonnegative",
        ),
        CheckConstraint(
            "attempts >= 0 AND attempts <= 2",
            name="ck_agent_cycles_attempts",
        ),
        CheckConstraint(
            "cutoff_flag IS NULL OR cutoff_flag IN "
            "('ok', 'window_before_cutoff', 'not_documented')",
            name="ck_agent_cycles_cutoff_flag",
        ),
        CheckConstraint(
            "jsonb_typeof(shadow_results) = 'array'",
            name="ck_agent_cycles_shadow_results_array",
        ),
        CheckConstraint(
            "jsonb_typeof(first_attempt_rejects) = 'array'",
            name="ck_agent_cycles_first_rejects_array",
        ),
        CheckConstraint(
            "jsonb_typeof(attempts_raw) = 'array'",
            name="ck_agent_cycles_attempts_raw_array",
        ),
        CheckConstraint(
            "slot_key IS NULL OR (event_id IS NULL AND char_length(slot_key) > 0)",
            name="ck_agent_cycles_slot_key",
        ),
        CheckConstraint(
            "run_mode IN ('live', 'replay_t1')",
            name="ck_agent_cycles_run_mode",
        ),
        CheckConstraint(_EXPERIMENT_ID, name="ck_agent_cycles_experiment_id"),
        Index(
            "uq_agent_cycles_agent_event",
            "agent_id",
            "event_id",
            unique=True,
            postgresql_where=text("event_id IS NOT NULL"),
        ),
        Index(
            "uq_agent_cycles_agent_slot",
            "agent_id",
            "slot_key",
            unique=True,
            postgresql_where=text("slot_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("agents.id"), nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    cost_status: Mapped[str] = mapped_column(
        Text, nullable=False, default="unknown", server_default=text("'unknown'")
    )
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    proposals_made: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    proposals_rejected: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    proposals_dropped: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rejection_reasons: Mapped[Any] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    drop_reasons: Mapped[Any] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    prompt_version: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    cutoff_flag: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    shadow_results: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    first_attempt_rejects: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    is_hold: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    slot_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    run_mode: Mapped[str] = mapped_column(
        Text, nullable=False, default="live", server_default=text("'live'")
    )
    style_dropped: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempts_raw: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )


class ImpactEvent(LeagueBase):
    """One publication-time impact row. `id` is UUID5 of `news_article_id`."""

    __tablename__ = "impact_events"
    __table_args__ = (
        UniqueConstraint("news_article_id", name="uq_impact_events_news_article_id"),
        CheckConstraint(
            "char_length(news_article_id) > 0",
            name="ck_impact_events_news_article_id_present",
        ),
        CheckConstraint(
            "char_length(root_ticker) > 0",
            name="ck_impact_events_root_ticker_present",
        ),
        CheckConstraint(
            "score >= 0 AND score <= 1",
            name="ck_impact_events_score",
        ),
        CheckConstraint(
            "jsonb_typeof(affected) = 'array'",
            name="ck_impact_events_affected_array",
        ),
        Index("ix_impact_events_root_published", "root_ticker", "published_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    news_article_id: Mapped[str] = mapped_column(Text, nullable=False)
    root_ticker: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    affected: Mapped[Any] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kafka_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class EquitySnapshot(LeagueBase):
    __tablename__ = "equity_snapshots"
    __table_args__ = (
        CheckConstraint("cash >= 0", name="ck_equity_snapshots_cash_nonnegative"),
        CheckConstraint("equity >= 0", name="ck_equity_snapshots_equity_nonnegative"),
        CheckConstraint(_EXPERIMENT_ID, name="ck_equity_snapshots_experiment_id"),
    )

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("portfolios.id"), primary_key=True
    )
    t: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    equity: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    cash: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    experiment_id: Mapped[str] = mapped_column(
        Text, nullable=False, default="legacy", server_default=text("'legacy'")
    )


class Achievement(LeagueBase):
    __tablename__ = "achievements"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    xp: Mapped[int] = mapped_column(Integer, nullable=False)
    icon: Mapped[str] = mapped_column(Text, nullable=False)


class UserAchievement(LeagueBase):
    __tablename__ = "user_achievements"
    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "achievement_id",
            "season_id",
            name="uq_user_achievements_player_achievement_season",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    player_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("players.id"), nullable=False)
    achievement_id: Mapped[str] = mapped_column(
        Text, ForeignKey("achievements.id"), nullable=False
    )
    season_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid, ForeignKey("seasons.id"), nullable=True
    )
    unlocked_at: Mapped[datetime] = _ts()


class DailyClose(LeagueBase):
    """Unadjusted session close. Style returns read this table, not minute bars."""

    __tablename__ = "daily_closes"
    __table_args__ = (
        CheckConstraint("c > 0", name="ck_daily_closes_close_positive"),
        CheckConstraint("char_length(ticker) > 0", name="ck_daily_closes_ticker"),
        CheckConstraint("char_length(feed) > 0", name="ck_daily_closes_feed"),
    )

    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    session_date: Mapped[date] = mapped_column(Date, primary_key=True)
    c: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    feed: Mapped[str] = mapped_column(Text, nullable=False)


class Split(LeagueBase):
    """One split. ``split_to`` / ``split_from`` is the share multiplier (3-for-1 is 3 and 1)."""

    __tablename__ = "splits"
    __table_args__ = (
        CheckConstraint("split_from > 0", name="ck_splits_from_positive"),
        CheckConstraint("split_to > 0", name="ck_splits_to_positive"),
        CheckConstraint("char_length(ticker) > 0", name="ck_splits_ticker"),
    )

    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    execution_date: Mapped[date] = mapped_column(Date, primary_key=True)
    split_from: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    split_to: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)


class SplitStatus(LeagueBase):
    """Whether the split fetch for this ticker is usable. Missing means unknown."""

    __tablename__ = "split_status"
    __table_args__ = (
        CheckConstraint(
            "status IN ('complete', 'ambiguous')",
            name="ck_split_status_value",
        ),
        CheckConstraint("char_length(ticker) > 0", name="ck_split_status_ticker"),
    )

    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    refreshed_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class AppliedSplit(LeagueBase):
    """A split whose positions were adjusted. A second run finds this row and stops."""

    __tablename__ = "applied_splits"
    __table_args__ = (
        CheckConstraint("char_length(ticker) > 0", name="ck_applied_splits_ticker"),
    )

    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    execution_date: Mapped[date] = mapped_column(Date, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Bar(LeagueBase):
    __tablename__ = "bars"

    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    t: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    o: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    h: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    l: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    c: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    v: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    feed: Mapped[str] = mapped_column(Text, nullable=False)
