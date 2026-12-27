"""Explicit, additive migration for the repair workflow history table.

Requires an existing HearFlow schema and explicit DATABASE_URL. Run once before
upgrading production. Safe to re-run; never drops, resets or rewrites a table.
"""
import argparse
import asyncio
import os

from sqlalchemy import inspect


def add_repair_workflow_table(connection):
    from app.models import RepairWorkflowEvent

    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    required = {"repair_records", "employees"}
    if missing := required - tables:
        raise RuntimeError("Existing HearFlow schema required; missing: " + ", ".join(sorted(missing)))

    table = RepairWorkflowEvent.__table__
    if table.name in tables:
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        if not set(table.columns.keys()) <= columns:
            raise RuntimeError("Existing repair workflow table is incompatible; migrate it manually")
    else:
        table.create(connection)


async def main():
    from app.database import engine

    try:
        async with engine.begin() as connection:
            await connection.run_sync(add_repair_workflow_table)
        print("Repair workflow history schema is ready.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply the additive table creation")
    args = parser.parse_args()
    if not args.apply:
        parser.error("Back up the existing database and supply --apply to make this schema addition.")
    if not os.getenv("DATABASE_URL", "").strip():
        parser.error("Explicit DATABASE_URL is required; no default database will be used.")
    asyncio.run(main())
