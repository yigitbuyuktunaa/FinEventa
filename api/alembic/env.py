"""Alembic env.py -- async-aware migration environment.

Supports both:
  - Online mode (run_migrations_online): used by `alembic upgrade head`
  - Offline mode (run_migrations_offline): generates SQL script without a live DB

The async engine is built from DATABASE_URL_SYNC (a synchronous DSN) because
Alembic's MigrationContext.configure() is synchronous.  Autogenerate uses
the SQLAlchemy metadata from app.db.models.Base.

To generate a new migration:
    cd api/
    alembic revision --autogenerate -m "describe your change"

To apply migrations:
    alembic upgrade head

To roll back one step:
    alembic downgrade -1
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Make the project root (containing the `app/` package) importable when
# alembic is invoked from outside that directory (e.g. `docker-compose exec api`).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Import Base so Alembic autogenerate can diff against real models.
from app.db.models import Base  # noqa: F401, E402  -- registers all models

config = context.config

# Interpret alembic.ini logging settings.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Override the sqlalchemy.url from the environment so no secret is stored in
# alembic.ini.  DATABASE_URL_SYNC is a psycopg2 (sync) DSN used only here.
_db_url = os.environ.get("DATABASE_URL_SYNC") or os.environ.get("DATABASE_URL", "")
if _db_url.startswith("postgresql+asyncpg://"):
    # Convert asyncpg DSN to sync psycopg2 for Alembic when only DATABASE_URL
    # is set (common in CI).
    _db_url = _db_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)

config.set_main_option("sqlalchemy.url", _db_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Generate SQL without a live database connection."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply migrations against a live database."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
