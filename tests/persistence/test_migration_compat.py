from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, Table, create_engine, insert, inspect, text
from sqlalchemy.orm import Session

from trip_planner.app.services.trip_prices import read_trip_prices_for_owner
from trip_planner.persistence.db import ensure_database_ready, reset_database_state
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.trip import PersistedTrip


def _expected_migration_head() -> str:
    """The single head of the migration chain, read from the scripts themselves."""

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1, f"migrations must have exactly one head, found {heads}"
    return heads[0]


def test_current_migrations_repair_database_stamped_at_previous_20260510_02(
    tmp_path: Path,
    monkeypatch,
) -> None:
    db_path = tmp_path / "deployed.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO alembic_version (version_num) VALUES ('20260510_02')"))
        connection.execute(text("CREATE TABLE persisted_trips (trip_id VARCHAR(96) PRIMARY KEY)"))
        connection.execute(
            text(
                "CREATE TABLE persisted_planning_session_states ("
                "session_state_id VARCHAR(128) PRIMARY KEY, "
                "trip_id VARCHAR(96) NOT NULL"
                ")"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE persisted_planning_ledger_entries ("
                "ledger_entry_id VARCHAR(96) PRIMARY KEY, "
                "trip_id VARCHAR(96) NOT NULL, "
                "session_state_id VARCHAR(96) NOT NULL, "
                "entry_type VARCHAR(40) NOT NULL, "
                "status VARCHAR(32) NOT NULL, "
                "category VARCHAR(64) NOT NULL, "
                "summary VARCHAR(400) NOT NULL, "
                "detail TEXT NOT NULL, "
                "source_message_ids JSON NOT NULL, "
                "source_refs JSON NOT NULL, "
                "metadata JSON NOT NULL, "
                "created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL"
                ")"
            )
        )
        connection.execute(
            text(
                "INSERT INTO persisted_planning_ledger_entries ("
                "ledger_entry_id, trip_id, session_state_id, entry_type, status, category, "
                "summary, detail, source_message_ids, source_refs, metadata, created_at, updated_at"
                ") VALUES ("
                "'ledger-1', 'trip-1', 'session-1', 'open_question', 'active', 'route', "
                "'Question', '', '[]', '[]', '{}', '2026-05-12 00:00:00', "
                "'2026-05-12 00:00:00'"
                ")"
            )
        )

    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{db_path}")
    reset_database_state()
    ensure_database_ready()

    inspector = inspect(engine)
    assert inspector.has_table("persisted_planning_notebook_items")
    assert "item_type" in {
        column["name"] for column in inspector.get_columns("persisted_planning_ledger_entries")
    }
    assert {
        "notebook_focus_category",
        "notebook_focus_item_id",
    } <= {column["name"] for column in inspector.get_columns("persisted_planning_session_states")}

    with engine.connect() as connection:
        # Derive the expected head rather than pinning a literal. A hardcoded revision
        # means every future migration fails this test for the wrong reason, which trains
        # people to edit the assertion instead of reading it.
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == _expected_migration_head()
        )
        assert (
            connection.execute(
                text(
                    "SELECT item_type FROM persisted_planning_ledger_entries "
                    "WHERE ledger_entry_id = 'ledger-1'"
                )
            ).scalar_one()
            == "open_question"
        )

    reset_database_state()


def test_transport_migration_keeps_legacy_flight_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite:///{tmp_path / 'legacy-prices.db'}"
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", db_url)
    config = Config()
    config.set_main_option(
        "script_location",
        str(Path(__file__).resolve().parents[2] / "trip_planner/persistence/alembic"),
    )
    command.upgrade(config, "20261204_01")

    engine = create_engine(db_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                insert(UserAccount).values(
                    user_id="owner",
                    email="owner@example.test",
                    display_name="Dana Chen",
                    password_hash="unused",
                )
            )
            connection.execute(
                insert(PersistedTrip).values(
                    trip_id="trip", user_id="owner", title="Client review", mode="business"
                )
            )
            legacy_prices = Table("persisted_trip_prices", MetaData(), autoload_with=connection)
            recorded_at = datetime(2026, 12, 5, tzinfo=UTC)
            connection.execute(
                legacy_prices.insert().values(
                    trip_price_id="trip-price:trip:transport",
                    trip_id="trip",
                    user_id="owner",
                    component="transport",
                    amount=620.0,
                    lowest_amount=600.0,
                    cabin_class="business",
                    flight_hours=8.5,
                    evidence_attested=True,
                    entered_by="Dana Chen",
                    captured_at=recorded_at.isoformat(),
                    created_at=recorded_at,
                    updated_at=recorded_at,
                )
            )

        ensure_database_ready()
        with Session(engine) as session:
            (price,) = read_trip_prices_for_owner(session, user_id="owner", trip_id="trip")
            assert (price.cabin_class, price.flight_hours, price.evidence_attested) == (
                "business",
                8.5,
                True,
            )
            assert (price.amount, price.lowest_amount) == (620.0, 600.0)
            assert (price.transport_category, price.flight_amount, price.lowest_evidence_url) == (
                None,
                None,
                None,
            )
    finally:
        engine.dispose()
        reset_database_state()
