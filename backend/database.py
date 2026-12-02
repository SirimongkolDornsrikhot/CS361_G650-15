from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import StaticPool
from config import settings

DATABASE_URL = settings.DATABASE_URL


def build_engine_options(database_url: str, app_settings=settings) -> dict:
    """Build SQLAlchemy engine kwargs appropriate for SQLite vs PostgreSQL."""
    if database_url.startswith("sqlite"):
        options: dict = {"connect_args": {"check_same_thread": False}}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            # Share one in-memory database across TestClient worker threads.
            options["poolclass"] = StaticPool
        return options
    return {
        "pool_size": app_settings.DB_POOL_SIZE,
        "max_overflow": app_settings.DB_MAX_OVERFLOW,
        "pool_pre_ping": app_settings.DB_POOL_PRE_PING,
        "pool_recycle": app_settings.DB_POOL_RECYCLE,
    }


engine = create_engine(DATABASE_URL, **build_engine_options(DATABASE_URL, settings))


if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        """Keep SQLite relationship behaviour aligned with PostgreSQL."""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
