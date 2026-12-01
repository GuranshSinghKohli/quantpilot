"""League migrations against local Compose Postgres.

The default URL is 127.0.0.1:5433/quantpilot_test. The dev database quantpilot
is not a test target. Set LEAGUE_TEST_DATABASE_URL to override the default.
The override must still be localhost, and the database name must be
quantpilot_test. A URL pointed at quantpilot is refused.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import IntegrityError, OperationalError

from app.league.local_url import (
    LeagueDatabaseRefused,
    assert_league_database,
    assert_localhost_database_url,
)
from app.league.schema_lock import ENV_HELD, lock_for_migration, schema_lock_held_by_this_process, try_schema_lock
from app.league.models import LeagueBase

INI = Path(__file__).resolve().parents[3] / "alembic_league.ini"
MIGRATION_0001 = INI.parent / "alembic_league" / "versions" / "0001_league_schema.py"
# Frozen at aa9dd95. A schema change is a new revision. Do not update this hash to match an edit of 0001.
MIGRATION_0001_SHA256 = "0efb5bf5f093cbd68427cb8e78aa4c03bd1ec6fff4b4cc5b5eec96bab508fd73"
DEFAULT_URL = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test"
TEST_DATABASE = "quantpilot_test"
LEAGUE_TABLES = {
    "players",
    "leagues",
    "seasons",
    "league_members",
    "agents",
    "agent_config_history",
    "portfolios",
    "positions",
    "orders",
    "fills",
    "rationales",
    "agent_cycles",
    "impact_events",
    "equity_snapshots",
    "achievements",
    "user_achievements",
    "bars",
    "daily_closes",
    "splits",
    "split_status",
    "applied_splits",
}


def _url() -> str:
    """The league suite's database. quantpilot is refused even if the env var names it."""
    raw = os.environ.get("LEAGUE_TEST_DATABASE_URL", DEFAULT_URL)
    url = assert_localhost_database_url(raw)
    name = make_url(url).database
    if name != TEST_DATABASE:
        raise LeagueDatabaseRefused(
            f"League tests refuse database {name!r}. The suite uses quantpilot_test only."
        )
    return url


def _config(url: str) -> Config:
    cfg = Config(str(INI))
    cfg.attributes["configure_logger"] = False
    cfg.attributes["database_url"] = assert_localhost_database_url(url)
    return cfg


def _engine(url: str) -> Engine:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.skip(f"local Compose Postgres is not reachable: {exc}")
    return engine


def _fingerprint(engine: Engine) -> dict:
    with engine.connect() as conn:
        columns = conn.execute(
            text(
                """
                SELECT table_name, ordinal_position, column_name, udt_name,
                       is_nullable, column_default, character_maximum_length,
                       numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position
                """
            )
        ).all()
        constraints = conn.execute(
            text(
                """
                SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE connamespace = 'public'::regnamespace
                ORDER BY 1, 2
                """
            )
        ).all()
        indexes = conn.execute(
            text(
                """
                SELECT tablename, indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public'
                ORDER BY 1, 2
                """
            )
        ).all()
        tables = conn.execute(
            text(
                """
                SELECT c.relname
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                ORDER BY 1
                """
            )
        ).scalars().all()
        version = conn.execute(
            text("SELECT version_num FROM public.alembic_version ORDER BY 1")
        ).scalars().all()
    return {
        "tables": tuple(tables),
        "columns": tuple(columns),
        "constraints": tuple(constraints),
        "indexes": tuple(indexes),
        "alembic_version": tuple(version),
    }


def _columns_for(fingerprint: dict, table: str) -> list[str]:
    lines = []
    for row in fingerprint["columns"]:
        if row[0] != table:
            continue
        nullable = "NULL" if row[4] == "YES" else "NOT NULL"
        default = f" default {row[5]}" if row[5] else ""
        lines.append(f"{row[2]} {row[3]} {nullable}{default}")
    return lines


def _league_tables(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT c.relname
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'league' AND c.relkind = 'r'
                ORDER BY 1
                """
            )
        ).scalars().all()
    return set(rows)


def _print_public(label: str, fingerprint: dict) -> None:
    print(f"\n== {label} ==")
    print(f"public tables: {len(fingerprint['tables'])}")
    print(f"public.alembic_version: {list(fingerprint['alembic_version'])}")
    print("public.users columns:")
    for line in _columns_for(fingerprint, "users"):
        print(f"  {line}")
    print("public.portfolios columns:")
    for line in _columns_for(fingerprint, "portfolios"):
        print(f"  {line}")


def test_metadata_contains_only_league_tables() -> None:
    by_schema: dict[str, set[str]] = {}
    for table in LeagueBase.metadata.tables.values():
        by_schema.setdefault(table.schema or "", set()).add(table.name)
    assert by_schema["league"] == LEAGUE_TABLES
    assert by_schema["public"] == {"users"}
    stub = LeagueBase.metadata.tables["public.users"]
    assert [column.name for column in stub.columns] == ["id"]


@contextmanager
def _restored_schema(engine: Engine, cfg: Config):
    """Upgrade back to head even when the body fails after downgrade.

    A failed assertion used to leave league.bars missing for every later test
    in the same process.
    """
    try:
        yield
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            engine.dispose()


def test_public_tables_unchanged_across_upgrade_downgrade_upgrade() -> None:
    url = _url()
    assert_localhost_database_url(url)
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        with engine.connect() as conn:
            server_version = conn.execute(text("SHOW server_version")).scalar()
            database = conn.execute(text("SELECT current_database()")).scalar()
        print(f"\nserver_version: {server_version}")
        print(f"database: {database}")
        assert str(server_version).startswith("16."), server_version
        assert database == "quantpilot_test"
        with engine.connect() as conn:
            assert_league_database(conn)

        before = _fingerprint(engine)
        _print_public("before", before)
        assert _columns_for(before, "users")
        assert _columns_for(before, "portfolios")
        assert before["alembic_version"] == ("0013",)

        command.upgrade(cfg, "head")
        upgraded = _fingerprint(engine)
        _print_public("after upgrade", upgraded)
        assert upgraded == before
        assert _league_tables(engine) == LEAGUE_TABLES | {"alembic_version"}
        with engine.connect() as conn:
            indexdef = conn.execute(
                text(
                    """
                    SELECT indexdef
                    FROM pg_indexes
                    WHERE schemaname = 'league'
                      AND indexname = 'uq_user_achievements_player_achievement_season'
                    """
                )
            ).scalar()
        print(f"user_achievements unique index: {indexdef}")
        assert indexdef is not None
        assert "NULLS NOT DISTINCT" in indexdef

        command.downgrade(cfg, "base")
        downgraded = _fingerprint(engine)
        _print_public("after downgrade base", downgraded)
        assert downgraded == before
        assert _league_tables(engine) == {"alembic_version"}

        command.upgrade(cfg, "head")
        again = _fingerprint(engine)
        _print_public("after upgrade again", again)
        assert again == before
        assert _league_tables(engine) == LEAGUE_TABLES | {"alembic_version"}
        print("\npublic fingerprint identical at every stage")
        print("public.alembic_version stayed at 0013")


def test_bars_volume_column_is_numeric_20_6() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT data_type, numeric_precision, numeric_scale
                    FROM information_schema.columns
                    WHERE table_schema = 'league'
                      AND table_name = 'bars'
                      AND column_name = 'v'
                    """
                )
            ).one()
        assert row.data_type == "numeric"
        assert row.numeric_precision == 20
        assert row.numeric_scale == 6


def test_downgrade_body_failure_still_restores_league_bars() -> None:
    """A crash after downgrade base must not leave league.bars missing."""
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with pytest.raises(RuntimeError, match="boom"):
        with _restored_schema(engine, cfg):
            command.downgrade(cfg, "base")
            assert _league_tables(engine) == {"alembic_version"}
            raise RuntimeError("boom")
    check = _engine(url)
    try:
        assert "bars" in _league_tables(check)
    finally:
        check.dispose()


def test_suite_holds_the_schema_lock() -> None:
    """A second connection cannot take the lock the session fixture holds."""
    assert schema_lock_held_by_this_process()
    engine = _engine(_url())
    try:
        with engine.connect() as conn:
            assert try_schema_lock(conn) is False
    finally:
        engine.dispose()


def test_migration_without_the_suite_flag_cannot_take_the_lock() -> None:
    """Alembic in another process waits on the same key. Here the wait times out."""
    engine = _engine(_url())
    held = os.environ.pop(ENV_HELD, None)
    try:
        with engine.connect() as conn:
            conn.execute(text("SET lock_timeout = '300ms'"))
            conn.commit()
            with pytest.raises(OperationalError, match="lock timeout"):
                lock_for_migration(conn)
    finally:
        if held is not None:
            os.environ[ENV_HELD] = held
        engine.dispose()


def test_migration_0001_file_is_frozen() -> None:
    """A byte change in 0001 fails. The next schema change is a new revision."""
    digest = hashlib.sha256(MIGRATION_0001.read_bytes()).hexdigest()
    assert digest == MIGRATION_0001_SHA256, (
        "0001 is frozen. Add the next revision with a working downgrade. "
        "Do not edit 0001_league_schema.py and do not replace this hash."
    )


def test_alembic_check_reports_no_drift() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    try:
        with engine.connect() as conn:
            assert_league_database(conn)
        command.upgrade(cfg, "head")
        command.check(cfg)
    finally:
        engine.dispose()


def test_other_local_database_is_refused_and_has_no_league_schema() -> None:
    quantpilot = make_url(_url())
    assert quantpilot.host in {"localhost", "127.0.0.1", "::1"}
    assert quantpilot.database == "quantpilot_test"
    other_url = quantpilot.set(database="roadsafety").render_as_string(hide_password=False)
    admin = create_engine(_url(), isolation_level="AUTOCOMMIT")
    other = create_engine(other_url)
    try:
        with admin.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS roadsafety"))
            conn.execute(text("CREATE DATABASE roadsafety"))
        with other.connect() as conn:
            with pytest.raises(LeagueDatabaseRefused, match="roadsafety"):
                assert_league_database(conn)
        with pytest.raises(LeagueDatabaseRefused, match="roadsafety"):
            command.upgrade(_config(other_url), "head")
        with other.connect() as conn:
            schema = conn.execute(
                text(
                    """
                    SELECT 1
                    FROM information_schema.schemata
                    WHERE schema_name = 'league'
                    """
                )
            ).scalar()
        assert schema is None
        print("roadsafety: migration refused, schema league absent")
    finally:
        other.dispose()
        with admin.connect() as conn:
            conn.execute(
                text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = 'roadsafety' AND pid <> pg_backend_pid()
                    """
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS roadsafety"))
        admin.dispose()


def test_0004_rejects_a_non_positive_split_and_downgrades() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            trans = conn.begin()
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.splits
                            (ticker, execution_date, split_from, split_to)
                        VALUES ('QQA', '2026-11-10', 0, 3)
                        """
                    )
                )
            trans.rollback()
        command.downgrade(cfg, "0003")
        with engine.connect() as conn:
            tables = set(
                conn.execute(
                    text(
                        """
                        SELECT table_name FROM information_schema.tables
                        WHERE table_schema = 'league'
                        """
                    )
                ).scalars()
            )
            columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agent_cycles'
                        """
                    )
                ).scalars()
            )
        assert "daily_closes" not in tables
        assert "splits" not in tables
        assert "split_status" not in tables
        assert "slot_key" not in columns


def test_0005_run_mode_defaults_to_live_and_downgrades() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            trans = conn.begin()
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.applied_splits (ticker, execution_date, applied_at)
                        VALUES ('', '2026-11-20', TIMESTAMPTZ '2026-11-20 14:30:00+00')
                        """
                    )
                )
            trans.rollback()
            default = conn.execute(
                text(
                    """
                    SELECT column_default FROM information_schema.columns
                    WHERE table_schema = 'league'
                      AND table_name = 'agent_cycles'
                      AND column_name = 'run_mode'
                    """
                )
            ).scalar()
            definition = conn.execute(
                text(
                    """
                    SELECT pg_get_constraintdef(oid) FROM pg_constraint
                    WHERE conname = 'ck_agent_cycles_run_mode'
                    """
                )
            ).scalar()
        assert default == "'live'::text"
        assert "live" in definition
        assert "replay_t1" in definition
        command.downgrade(cfg, "0004")
        with engine.connect() as conn:
            tables = set(
                conn.execute(
                    text(
                        """
                        SELECT table_name FROM information_schema.tables
                        WHERE table_schema = 'league'
                        """
                    )
                ).scalars()
            )
            columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agent_cycles'
                        """
                    )
                ).scalars()
            )
        assert "applied_splits" not in tables
        assert "daily_closes" in tables
        assert "run_mode" not in columns


def test_0006_direct_grounding_downgrades_and_a_path_kind_cannot_be_empty() -> None:
    import uuid

    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        direct_id = str(uuid.uuid4())
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO league.rationales
                        (id, cycle_id, summary, confidence, news_ids, graph_path,
                         validated, system, grounding, grounding_kind)
                    VALUES
                        (:id, :cycle_id, 'because', 0.5, ARRAY['n1'], '[]'::jsonb,
                         true, false, true, 'direct')
                    """
                ),
                {"id": direct_id, "cycle_id": str(uuid.uuid4())},
            )
        with engine.connect() as conn:
            trans = conn.begin()
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.rationales
                            (id, cycle_id, summary, confidence, news_ids, graph_path,
                             validated, system, grounding, grounding_kind)
                        VALUES
                            (:id, :cycle_id, 'because', 0.5, ARRAY['n1'], '[]'::jsonb,
                             true, false, true, 'path')
                        """
                    ),
                    {"id": str(uuid.uuid4()), "cycle_id": str(uuid.uuid4())},
                )
            trans.rollback()
        command.downgrade(cfg, "0005")
        with engine.connect() as conn:
            rationale_columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'rationales'
                        """
                    )
                ).scalars()
            )
            cycle_columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agent_cycles'
                        """
                    )
                ).scalars()
            )
            left = conn.execute(
                text("SELECT count(*) FROM league.rationales WHERE id = :id"),
                {"id": direct_id},
            ).scalar()
        assert "grounding_kind" not in rationale_columns
        assert "style_dropped" not in cycle_columns
        assert left == 0


def test_0007_attempts_raw_is_an_array_and_downgrades() -> None:
    import uuid

    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        agent_id = str(uuid.uuid4())
        with engine.begin() as conn:
            user_id = conn.execute(
                text(
                    """
                    INSERT INTO public.users (email, hashed_password, created_at)
                    VALUES (:email, 'not-a-login', now())
                    RETURNING id
                    """
                ),
                {"email": f"league-0007-{uuid.uuid4()}@local.quantpilot"},
            ).scalar_one()
            player_id = str(uuid.uuid4())
            league_id = str(uuid.uuid4())
            conn.execute(
                text(
                    """
                    INSERT INTO league.players (id, user_id, display_name, avatar_id)
                    VALUES (:player, :user_id, 'Raw', 'avatar')
                    """
                ),
                {"player": player_id, "user_id": user_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.leagues (id, name, is_public, owner_id)
                    VALUES (:league, :name, false, :player)
                    """
                ),
                {"league": league_id, "name": f"raw-{uuid.uuid4()}", "player": player_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.agents
                        (id, player_id, league_id, name, risk_level, style, mode, config_version)
                    VALUES
                        (:agent, :player, :league, 'Raw', 'balanced', 'momentum', 'autopilot', 1)
                    """
                ),
                {"agent": agent_id, "player": player_id, "league": league_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.agent_cycles
                        (id, agent_id, trigger, started_at, status, attempts_raw)
                    VALUES
                        (:cycle, :agent, 'event', now(), 'running',
                         '[{"attempt": 1, "output": "hold", "normalized": []}]'::jsonb)
                    """
                ),
                {"cycle": str(uuid.uuid4()), "agent": agent_id},
            )
        with engine.connect() as conn:
            trans = conn.begin()
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agent_cycles
                            (id, agent_id, trigger, started_at, status, attempts_raw)
                        VALUES
                            (:cycle, :agent, 'event', now(), 'running', '{}'::jsonb)
                        """
                    ),
                    {"cycle": str(uuid.uuid4()), "agent": agent_id},
                )
            trans.rollback()
        command.downgrade(cfg, "0006")
        with engine.connect() as conn:
            columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agent_cycles'
                        """
                    )
                ).scalars()
            )
        assert "attempts_raw" not in columns
        assert "style_dropped" in columns


def test_0008_experiments_are_separate_and_downgrade_keeps_legacy() -> None:
    import uuid

    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        legacy_id = str(uuid.uuid4())
        cloud_id = str(uuid.uuid4())
        with engine.begin() as conn:
            user_id = conn.execute(
                text(
                    """
                    INSERT INTO public.users (email, hashed_password, created_at)
                    VALUES (:email, 'not-a-login', now())
                    RETURNING id
                    """
                ),
                {"email": f"league-0008-{uuid.uuid4()}@local.quantpilot"},
            ).scalar_one()
            player_id = str(uuid.uuid4())
            league_id = str(uuid.uuid4())
            conn.execute(
                text(
                    """
                    INSERT INTO league.players (id, user_id, display_name, avatar_id)
                    VALUES (:player, :user_id, 'Raw', 'avatar')
                    """
                ),
                {"player": player_id, "user_id": user_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.leagues (id, name, is_public, owner_id)
                    VALUES (:league, :name, false, :player)
                    """
                ),
                {"league": league_id, "name": f"raw-{uuid.uuid4()}", "player": player_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.agents
                        (id, player_id, league_id, name, risk_level, style, mode, config_version)
                    VALUES
                        (:agent, :player, :league, 'Twin', 'balanced', 'momentum', 'autopilot', 1)
                    """
                ),
                {"agent": legacy_id, "player": player_id, "league": league_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.agents
                        (id, player_id, league_id, name, risk_level, style, mode,
                         config_version, experiment_id)
                    VALUES
                        (:agent, :player, :league, 'Twin', 'balanced', 'momentum', 'autopilot',
                         1, 'cloud-pilot')
                    """
                ),
                {"agent": cloud_id, "player": player_id, "league": league_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO league.agent_cycles
                        (id, agent_id, trigger, started_at, status, experiment_id)
                    VALUES
                        (:cycle, :agent, 'scheduled', now(), 'completed', 'cloud-pilot')
                    """
                ),
                {"cycle": str(uuid.uuid4()), "agent": cloud_id},
            )
            stored = conn.execute(
                text("SELECT experiment_id FROM league.agents WHERE id = :agent"),
                {"agent": legacy_id},
            ).scalar_one()
            assert stored == "legacy"
        with engine.connect() as conn:
            trans = conn.begin()
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agents
                            (id, player_id, league_id, name, risk_level, style, mode,
                             config_version, experiment_id)
                        VALUES
                            (:agent, :player, :league, 'Bad', 'balanced', 'momentum',
                             'autopilot', 1, '')
                        """
                    ),
                    {
                        "agent": str(uuid.uuid4()),
                        "player": player_id,
                        "league": league_id,
                    },
                )
            trans.rollback()
        command.downgrade(cfg, "0007")
        with engine.connect() as conn:
            columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agents'
                        """
                    )
                ).scalars()
            )
            names = set(
                conn.execute(
                    text("SELECT name FROM league.agents WHERE league_id = :league"),
                    {"league": league_id},
                ).scalars()
            )
            unique = set(
                conn.execute(
                    text(
                        """
                        SELECT conname FROM pg_constraint
                        WHERE conrelid = 'league.agents'::regclass AND contype = 'u'
                        """
                    )
                ).scalars()
            )
            cycles = conn.execute(
                text("SELECT count(*) FROM league.agent_cycles WHERE agent_id = :agent"),
                {"agent": cloud_id},
            ).scalar()
        assert "experiment_id" not in columns
        assert names == {"Twin"}
        assert "uq_agents_league_name" in unique
        assert "uq_agents_league_experiment_name" not in unique
        assert cycles == 0
