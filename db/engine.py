from pathlib import Path
import os

from sqlalchemy import event
from sqlmodel import Session, create_engine


def _default_db_url() -> str:
    from db.paths import db_path
    return f"sqlite:///{db_path()}"


DATABASE_URL = os.getenv("DATABASE_URL") or _default_db_url()

engine = create_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")       # write-ahead log: no lock contention
    cur.execute("PRAGMA synchronous=NORMAL")     # flush at checkpoint, not every write
    cur.execute("PRAGMA cache_size=-8000")       # 8 MB page cache
    cur.execute("PRAGMA temp_store=MEMORY")
    cur.close()


def _alembic_config():
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", DATABASE_URL)
    cfg.attributes["connection"] = engine
    return cfg


def _run_migrations() -> None:
    """Apply Alembic migrations to the configured database."""
    try:
        from alembic import command
        from alembic.config import Config
    except ImportError as exc:
        raise RuntimeError(
            "Alembic non installato. Esegui: pip install -e ."
        ) from exc

    cfg = _alembic_config()
    _snapshot_before_migration(cfg)
    command.upgrade(cfg, "head")


def _snapshot_before_migration(cfg) -> None:
    """Se il database esiste già e ci sono migrazioni da applicare, ne fa prima
    una copia verificata (backups/noted_pre_migration_<revisione>.db). Se la copia
    fallisce NON si migra: meglio non partire che rischiare i dati."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy.engine import make_url
    from db.snapshot import backups_dir, create_snapshot, prune_pre_migration

    url = make_url(DATABASE_URL)
    if url.drivername != "sqlite" or not url.database or url.database == ":memory:":
        return
    db_file = Path(url.database)
    if not db_file.exists() or db_file.stat().st_size == 0:
        return
    head = ScriptDirectory.from_config(cfg).get_current_head()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current is None or current == head:
        return
    dest = backups_dir(db_file) / f"noted_pre_migration_{current}_to_{head}.db"
    create_snapshot(db_file, dest)
    prune_pre_migration(backups_dir(db_file))


def _seed_default_context():
    from sqlmodel import Session, select
    from db.models import Context

    with Session(engine) as session:
        if not session.exec(select(Context)).first():
            session.add(Context(name="default"))
            session.commit()


def init_db():
    _run_migrations()
    _seed_default_context()


def get_session() -> Session:
    return Session(engine)
