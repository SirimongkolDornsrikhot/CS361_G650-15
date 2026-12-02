"""V6 schema migration and lifespan startup tests (F5)."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from database import Base
from main import app, run_startup_tasks
import migrate_v4_4
import migrate_v4_7
import migrate_v6


def _all_index_names(engine) -> dict[str, set[str]]:
    inspector = inspect(engine)
    return {
        table: {idx["name"] for idx in inspector.get_indexes(table)}
        for table in {t for t, _ in migrate_v6.V6_INDEXES}
        if inspector.has_table(table)
    }


def test_v6_migration_creates_all_20_indexes_and_is_idempotent(tmp_path):
    assert len(migrate_v6.V6_INDEXES) == 20
    engine = create_engine(f"sqlite:///{tmp_path / 'v6_pre.db'}")
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO partners (id, name, is_published, is_deleted) VALUES (1, 'Keep Partner', true, false)"
            )
            for table, column in migrate_v6.V6_INDEXES:
                connection.exec_driver_sql(f"DROP INDEX IF EXISTS ix_{table}_{column}")

        indexes_before = _all_index_names(engine)
        for table, column in migrate_v6.V6_INDEXES:
            assert f"ix_{table}_{column}" not in indexes_before[table]

        migrate_v6.migrate(engine)
        migrate_v6.migrate(engine)

        indexes_after = _all_index_names(engine)
        for table, column in migrate_v6.V6_INDEXES:
            assert f"ix_{table}_{column}" in indexes_after[table]

        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT name FROM partners WHERE id = 1").scalar() == "Keep Partner"
    finally:
        engine.dispose()


def test_v6_migration_chains_both_v4_6_and_v4_7(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'v4_4_upgrade.db'}")
    try:
        migrate_v4_4.migrate(engine)
        # Roll documents back to pre-V4-7 shape and remove V6 indexes so we prove
        # migrate_v6 chains BOTH migrate_v4_6 (improvements) and migrate_v4_7 (renewals).
        with engine.begin() as connection:
            for table, column in migrate_v6.V6_INDEXES:
                connection.exec_driver_sql(f"DROP INDEX IF EXISTS ix_{table}_{column}")
            connection.exec_driver_sql("DROP INDEX IF EXISTS ix_documents_renews_document_id")
            with Operations(MigrationContext.configure(connection)).batch_alter_table("documents") as batch:
                batch.drop_constraint("ck_documents_renewal_decision", type_="check")
                for col_name in migrate_v4_7.COLUMNS:
                    batch.drop_column(col_name)

        inspector_before = inspect(engine)
        assert not inspector_before.has_table("improvements")
        assert not inspector_before.has_table("feedback_improvements")
        assert "renews_document_id" not in {
            c["name"] for c in inspector_before.get_columns("documents")
        }

        migrate_v6.migrate(engine)

        inspector_after = inspect(engine)
        assert inspector_after.has_table("improvements")
        assert inspector_after.has_table("feedback_improvements")
        assert "renews_document_id" in {
            c["name"] for c in inspector_after.get_columns("documents")
        }
        assert "ix_documents_renews_document_id" in {
            idx["name"] for idx in inspector_after.get_indexes("documents")
        }
        indexes_after = _all_index_names(engine)
        for table, column in migrate_v6.V6_INDEXES:
            assert f"ix_{table}_{column}" in indexes_after[table]
    finally:
        engine.dispose()


def test_lifespan_and_run_startup_tasks_execute_cleanly(tmp_path):
    fresh_engine = create_engine(f"sqlite:///{tmp_path / 'fresh_startup.db'}")
    try:
        run_startup_tasks(fresh_engine)
        inspector = inspect(fresh_engine)
        for table in ("partners", "documents", "activities", "improvements", "local_credentials", "partner_logos"):
            assert inspector.has_table(table)
        indexes = _all_index_names(fresh_engine)
        for table, column in migrate_v6.V6_INDEXES:
            assert f"ix_{table}_{column}" in indexes[table]
    finally:
        fresh_engine.dispose()

    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
