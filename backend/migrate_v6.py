"""V6 schema migration: add missing FK and filter column indexes idempotently.

Chains both V4-6 and V4-7 migrations first, then ensures all 20 V6 indexes exist.
Safe to run more than once on SQLite or PostgreSQL:
    python migrate_v6.py
"""

import argparse

from sqlalchemy import create_engine, inspect

import migrate_v4_6
import migrate_v4_7
import models

V6_INDEXES = (
    # 9 Foreign Keys
    ("documents", "partner_id"),
    ("documents", "renewal_decided_by_user_id"),
    ("activities", "partner_id"),
    ("activities", "mou_document_id"),
    ("feedbacks", "replied_by_user_id"),
    ("import_batches", "feedback_source_id"),
    ("exchange_students", "partner_id"),
    ("exchange_students", "activity_id"),
    ("document_scope_items", "document_id"),
    # 6 is_published columns
    ("partners", "is_published"),
    ("documents", "is_published"),
    ("activities", "is_published"),
    ("feedbacks", "is_published"),
    ("outcomes", "is_published"),
    ("exchange_students", "is_published"),
    # 4 is_deleted columns
    ("partners", "is_deleted"),
    ("documents", "is_deleted"),
    ("activities", "is_deleted"),
    ("outcomes", "is_deleted"),
    # 1 cstu_status column
    ("documents", "cstu_status"),
)


def migrate(engine):
    if engine.dialect.name not in {"sqlite", "postgresql"}:
        raise ValueError("Only SQLite and PostgreSQL are supported")

    migrate_v4_6.migrate(engine)
    migrate_v4_7.migrate(engine)

    with engine.begin() as connection:
        inspector = inspect(connection)
        indexes_by_table: dict[str, set[str]] = {}
        for table, column in V6_INDEXES:
            if not inspector.has_table(table):
                continue
            if table not in indexes_by_table:
                indexes_by_table[table] = {
                    idx["name"] for idx in inspector.get_indexes(table)
                }
            index_name = f"ix_{table}_{column}"
            if index_name not in indexes_by_table[table]:
                connection.exec_driver_sql(
                    f"CREATE INDEX IF NOT EXISTS {index_name} ON {table} ({column})"
                )
                indexes_by_table[table].add(index_name)

        models.LoginAttempt.__table__.create(connection, checkfirst=True)
        for index in models.LoginAttempt.__table__.indexes:
            index.create(connection, checkfirst=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="Defaults to configured DATABASE_URL")
    args = parser.parse_args()
    from config import settings

    engine = create_engine(args.database_url or settings.DATABASE_URL)
    try:
        migrate(engine)
    finally:
        engine.dispose()
    print("V6 schema migration complete.")


if __name__ == "__main__":
    main()
