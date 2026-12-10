"""Alembic-Umgebung. Die Verbindung kommt von finanz.db.migrate (verschlüsselt)
oder – nur für `alembic revision --autogenerate` – aus alembic.ini (Klartext-Temp-DB)."""

from alembic import context
from sqlalchemy import engine_from_config, pool

from finanz.models import Base

target_metadata = Base.metadata
cfg = context.config


def run(connection) -> None:  # noqa: ANN001
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


connection = cfg.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    engine = engine_from_config(
        cfg.get_section(cfg.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with engine.connect() as conn:
        run(conn)
