"""Opt-in integration check against an EMPTY disposable local PostgreSQL database.

From the repository root, install requirements-dev.txt and requirements.txt, create
an empty database whose name starts with hearflow_test_, then run:
  HEARFLOW_TEST_POSTGRES_URL=postgresql+asyncpg://... python -m tests.postgres_checkout_race
The database is populated with synthetic fixtures and is not reset or dropped by this
script. Never point it at deployment or customer data; discard it after the run.
"""

import os
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

try:
    url = make_url(os.environ.get("HEARFLOW_TEST_POSTGRES_URL", ""))
except ArgumentError as exc:
    raise SystemExit(
        "Set HEARFLOW_TEST_POSTGRES_URL to a disposable local database URL."
    ) from exc
if (
    url.drivername != "postgresql+asyncpg"
    or url.host not in {"127.0.0.1", "localhost", "::1"}
    or not (url.database or "").startswith("hearflow_test_")
    or url.query
):
    raise SystemExit(
        "Use HEARFLOW_TEST_POSTGRES_URL for an empty, local hearflow_test_* database (no URL query options)."
    )
os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
os.environ["APP_ENV"] = "development"
os.environ["JWT_SECRET_KEY"] = "synthetic-race-test-only-not-production"
os.environ["SQL_ECHO"] = "false"

import asyncio
from decimal import Decimal
import httpx
from sqlalchemy import func, select, text
from app.core.security import get_password_hash
from app.database import engine, AsyncSessionLocal
from app.main import app, on_startup
from app.models import (
    BrandEnum,
    CategoryEnum,
    Customer,
    Employee,
    EmployeeRole,
    Inventory,
    InventoryLedger,
    Order,
    OrderItem,
    Product,
    StockTransaction,
    Store,
)


async def main():
    async with engine.connect() as conn:
        schema = await conn.scalar(text("SELECT current_schema()"))
        tables = await conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
            )
        )
        if schema != "public" or tables != 0:
            raise RuntimeError(
                "Integration check requires a completely empty disposable database in public schema."
            )
    await on_startup()
    async with AsyncSessionLocal.begin() as session:
        store = Store(name="Synthetic race store")
        product = Product(
            product_code="RACE-001",
            name_cn="Synthetic product",
            brand=BrandEnum.SIGNIA,
            category=CategoryEnum.RIC,
            original_price=Decimal("10.00"),
        )
        session.add_all([store, product])
        await session.flush()
        customer = Customer(
            name="Synthetic customer", phone="fixture", primary_store_id=store.id
        )
        inv = Inventory(store_id=store.id, product_id=product.id, quantity=1)
        password = get_password_hash("synthetic-test-password-only")
        session.add_all(
            [
                customer,
                inv,
                Employee(
                    username="test-clerk-a",
                    hashed_password=password,
                    role=EmployeeRole.STAFF,
                    store_id=store.id,
                ),
                Employee(
                    username="test-clerk-b",
                    hashed_password=password,
                    role=EmployeeRole.STAFF,
                    store_id=store.id,
                ),
            ]
        )
        await session.flush()
        inv_id = inv.id
        payload = {
            "store_id": str(store.id),
            "customer_id": str(customer.id),
            "items": [{"product_id": str(product.id), "quantity": 1}],
        }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def login(name):
            response = await client.post(
                "/api/auth/login",
                data={"username": name, "password": "synthetic-test-password-only"},
            )
            assert response.status_code == 200, response.text
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        ha, hb = await asyncio.gather(login("test-clerk-a"), login("test-clerk-b"))
        async with engine.connect() as lock_conn:
            trans = await lock_conn.begin()
            await lock_conn.execute(
                select(Inventory.id).where(Inventory.id == inv_id).with_for_update()
            )
            pending = [
                asyncio.create_task(client.post("/api/orders", headers=h, json=payload))
                for h in [ha, hb]
            ]
            try:
                async with engine.connect() as observer:
                    deadline = asyncio.get_running_loop().time() + 8
                    while True:
                        n = await observer.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%FROM inventories%' AND query ILIKE '%FOR UPDATE%'"
                            )
                        )
                        await observer.commit()
                        if n >= 2:
                            print("confirmed simultaneous lock wait:", n, flush=True)
                            break
                        if (
                            any(task.done() for task in pending)
                            or asyncio.get_running_loop().time() > deadline
                        ):
                            raise AssertionError(
                                f"failed to observe two waiting requests; wait count={n}; tasks completed={[task.done() for task in pending]}"
                            )
                        await asyncio.sleep(0.05)
            finally:
                await trans.rollback()
            responses = await asyncio.wait_for(asyncio.gather(*pending), timeout=15)
        statuses = sorted(r.status_code for r in responses)
        print("response statuses:", statuses, flush=True)
        assert statuses == [201, 400], [(r.status_code, r.text) for r in responses]
        assert (
            next(r for r in responses if r.status_code == 400).json()["detail"]
            == "库存不足"
        )
    async with AsyncSessionLocal() as session:
        version = await session.scalar(text("SELECT version()"))
        quantity = await session.scalar(
            select(Inventory.quantity).where(Inventory.id == inv_id)
        )
        counts = {
            cls.__name__: await session.scalar(select(func.count()).select_from(cls))
            for cls in [Order, OrderItem, InventoryLedger, StockTransaction]
        }
        ledger = await session.scalar(select(InventoryLedger.change_amount))
        print(
            "version:",
            version,
            "inventory:",
            quantity,
            "counts:",
            counts,
            "ledger:",
            ledger,
            flush=True,
        )
        assert quantity == 0 and counts == {key: 1 for key in counts} and ledger == -1
    await engine.dispose()
    print(
        "PASS: concurrent checkout preserved stock, exactly one committed sale and no orphan records",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
