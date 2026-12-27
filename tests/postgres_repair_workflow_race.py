"""Opt-in PostgreSQL repair update race check, with synthetic data only.

Create an EMPTY local database named hearflow_test_* first, then set
HEARFLOW_TEST_POSTGRES_URL and run python -m tests.postgres_repair_workflow_race.
Never use a production database. This test will not reset or drop any tables.
"""
import asyncio
import os
from datetime import date

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def configure_test_database():
    try:
        url = make_url(os.environ.get("HEARFLOW_TEST_POSTGRES_URL", ""))
    except ArgumentError as exc:
        raise SystemExit("Set HEARFLOW_TEST_POSTGRES_URL to a disposable local database URL.") from exc
    if (
        url.drivername != "postgresql+asyncpg"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or not (url.database or "").startswith("hearflow_test_")
        or url.query
    ):
        raise SystemExit("Use an empty local hearflow_test_* database (no URL query options).")
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    os.environ["APP_ENV"] = "development"
    os.environ["JWT_SECRET_KEY"] = "synthetic-repair-race-only-not-production"
    os.environ["SQL_ECHO"] = "false"


async def main():
    configure_test_database()
    from app.database import Base, engine, AsyncSessionLocal
    from app.models import Customer, Employee, EmployeeRole, RepairRecord, RepairStatus, RepairWorkflowEvent, Store
    from app.core.security import get_password_hash
    from app.main import app, on_startup
    from migrations.repair_workflow_v1 import add_repair_workflow_table

    try:
        async with engine.begin() as conn:
            schema = await conn.scalar(text("SELECT current_schema()"))
            tables = await conn.scalar(text(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
            ))
            if schema != "public" or tables != 0:
                raise RuntimeError("Requires an empty disposable database in public schema.")
            # Verify that an existing baseline schema can be upgraded in PG, not reset.
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
                table for table in Base.metadata.sorted_tables
                if table.name != RepairWorkflowEvent.__tablename__
            ]))

        async with AsyncSessionLocal.begin() as session:
            store = Store(name="Synthetic race store")
            session.add(store)
            await session.flush()
            customer = Customer(name="Synthetic customer", phone="fixture", primary_store_id=store.id)
            password = get_password_hash("synthetic-test-only")
            session.add_all([customer, Employee(username="clerk_a", hashed_password=password, role=EmployeeRole.STAFF, store_id=store.id),
                             Employee(username="clerk_b", hashed_password=password, role=EmployeeRole.STAFF, store_id=store.id)])
            await session.flush()
            repair = RepairRecord(customer_id=customer.id, store_id=store.id, machine_model="Synthetic fixture",
                                  receive_date=date(2026, 12, 20), due_date=date(2026, 12, 27), status=RepairStatus.PENDING)
            session.add(repair)
            await session.flush()
            repair_id = repair.id

        async with engine.begin() as conn:
            await conn.run_sync(add_repair_workflow_table)
            await conn.run_sync(add_repair_workflow_table)
            assert await conn.scalar(select(func.count()).select_from(RepairRecord)) == 1

        await on_startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def login(username):
                response = await client.post("/api/auth/login", data={"username": username, "password": "synthetic-test-only"})
                assert response.status_code == 200, response.text
                return {"Authorization": f"Bearer {response.json()['access_token']}"}

            ha, hb = await asyncio.gather(login("clerk_a"), login("clerk_b"))
            payload = {"expected_status": "PENDING", "expected_due_date": "2026-12-27"}
            url = f"/api/repairs/{repair_id}/workflow"
            async with engine.connect() as locker:
                lock = await locker.begin()
                await locker.execute(select(RepairRecord.id).where(RepairRecord.id == repair_id).with_for_update())
                requests = [
                    asyncio.create_task(client.patch(url, headers=ha, json={**payload, "status": "FACTORY", "note": "Fixture A"})),
                    asyncio.create_task(client.patch(url, headers=hb, json={**payload, "status": "DELIVERED", "note": "Fixture B"})),
                ]
                try:
                    # Hold the row until both independent authenticated requests
                    # are actually waiting on PostgreSQL's row lock.
                    async with engine.connect() as observer:
                        deadline = asyncio.get_running_loop().time() + 10
                        while True:
                            waiting = await observer.scalar(text(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                                "AND wait_event_type='Lock' AND query ILIKE '%FROM repair_records%' "
                                "AND query ILIKE '%FOR UPDATE%'"
                            ))
                            await observer.commit()
                            if waiting >= 2:
                                print("Confirmed concurrent row-lock wait:", waiting)
                                break
                            if any(task.done() for task in requests) or asyncio.get_running_loop().time() > deadline:
                                raise AssertionError(f"Could not confirm two blocked requests: {waiting}")
                            await asyncio.sleep(0.05)
                finally:
                    await lock.rollback()
                responses = await asyncio.wait_for(asyncio.gather(*requests), timeout=15)
            codes = sorted(response.status_code for response in responses)
            assert codes == [200, 409], [(r.status_code, r.text) for r in responses]
            winner = next(response.json() for response in responses if response.status_code == 200)
            history = await client.get(url, headers=ha)
            assert history.status_code == 200, history.text
            assert len(history.json()) == 1
            entry = history.json()[0]
            assert entry["new_status"] == winner["status"] and entry["previous_status"] == "PENDING"
            async with AsyncSessionLocal() as session:
                current = await session.get(RepairRecord, repair_id)
                assert current.status.value == winner["status"]
                assert await session.scalar(select(func.count()).select_from(RepairWorkflowEvent)) == 1
                print(await session.scalar(text("SELECT version()")))
            print("PASS: additive migration preserved one existing repair; concurrent updates yielded", codes, "and one consistent history entry")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
