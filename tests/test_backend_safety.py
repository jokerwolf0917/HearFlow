"""API and schema regression checks against isolated synthetic SQLite databases."""
import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Never connect test imports to a configured real database.
with patch.dict(os.environ, {
    "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
    "JWT_SECRET_KEY": "test-only-secret-not-for-real-deployment",
    "APP_ENV": "development",
}):
    from app.core.security import get_password_hash
    from app.database import get_db
    from app.main import app, _prepare_development_schema
    from app.models import (
        BrandEnum, CategoryEnum, Customer, Employee, EmployeeRole, Inventory, Product, Store,
    )
    from seed import require_demo_reset


class SchemaSafetyTests(unittest.TestCase):
    def test_missing_table_is_created_without_erasing_existing_store(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as conn:
                _prepare_development_schema(conn)
                conn.execute(text(
                    "INSERT INTO stores (id, name, store_type) VALUES "
                    "('00000000000000000000000000000001', 'Synthetic store', 'street')"
                ))
                conn.execute(text("DROP TABLE inventory_summaries"))
                _prepare_development_schema(conn)
                self.assertIn("inventory_summaries", inspect(conn).get_table_names())
                self.assertEqual(conn.scalar(text("SELECT name FROM stores")), "Synthetic store")
        finally:
            engine.dispose()

    def test_incompatible_schema_refuses_startup_without_deleting_rows(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as conn:
                conn.execute(text("CREATE TABLE stores (id VARCHAR PRIMARY KEY, name VARCHAR)"))
                conn.execute(text("INSERT INTO stores VALUES ('1', 'Preserve me')"))
                with self.assertRaisesRegex(RuntimeError, "existing data was not removed"):
                    _prepare_development_schema(conn)
                self.assertEqual(conn.scalar(text("SELECT name FROM stores")), "Preserve me")
                self.assertEqual(inspect(conn).get_table_names(), ["stores"])
        finally:
            engine.dispose()

    def test_seed_requires_explicit_demo_reset(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}):
            with self.assertRaisesRegex(RuntimeError, "--reset"):
                require_demo_reset(False)
            require_demo_reset(True)
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            with self.assertRaisesRegex(RuntimeError, "disabled"):
                require_demo_reset(True)

    def test_insecure_production_jwt_default_is_rejected(self):
        env = dict(os.environ, APP_ENV="production", JWT_SECRET_KEY="change-me-in-production")
        proc = subprocess.run(
            [sys.executable, "-c", "import app.core.security"],
            cwd=Path(__file__).resolve().parents[1],
            env=env, text=True, capture_output=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("long, random JWT_SECRET_KEY", proc.stderr)


class InventoryAndOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        db_path = Path(self.tmpdir.name) / "synthetic.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        self.addCleanup(lambda: asyncio.run(self.engine.dispose()))
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

        async def test_db():
            async with self.sessions() as session:
                yield session

        self.enterContext(patch.dict(os.environ, {"APP_ENV": "development"}))
        self.enterContext(patch("app.main.engine", self.engine))
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.client = self.enterContext(TestClient(app))
        asyncio.run(self.create_fixtures())

        self.staff = self.login("synthetic_staff")
        self.admin = self.login("synthetic_admin")

    async def create_fixtures(self):
        async with self.sessions.begin() as session:
            store_a = Store(name="Synthetic store A")
            store_b = Store(name="Synthetic store B")
            product = Product(
                product_code="TEST-001", name_cn="Synthetic test product",
                brand=BrandEnum.SIGNIA, category=CategoryEnum.RIC,
                original_price=Decimal("10.00"),
            )
            session.add_all([store_a, store_b, product])
            await session.flush()
            customer = Customer(name="Test Customer", phone="test-phone", primary_store_id=store_a.id)
            password = get_password_hash("test-only-password")
            session.add_all([
                customer,
                Employee(username="synthetic_staff", hashed_password=password, role=EmployeeRole.STAFF, store_id=store_a.id),
                Employee(username="synthetic_admin", hashed_password=password, role=EmployeeRole.ADMIN),
                Employee(username="synthetic_unbound", hashed_password=password, role=EmployeeRole.STAFF),
                Inventory(store_id=store_a.id, product_id=product.id, quantity=4),
                Inventory(store_id=store_b.id, product_id=product.id, quantity=8),
            ])
            await session.flush()
            self.a, self.b, self.product = map(str, (store_a.id, store_b.id, product.id))
            self.customer = str(customer.id)

    def login(self, username):
        response = self.client.post("/api/auth/login", data={
            "username": username, "password": "test-only-password",
        })
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def quantities(self):
        response = self.client.get("/api/inventory", headers=self.admin)
        self.assertEqual(response.status_code, 200, response.text)
        return {row["store_id"]: row["quantity"] for row in response.json()}

    def test_stock_in_own_store_and_deny_other_store(self):
        response = self.client.post("/api/inventory/stock-in", headers=self.staff, json={
            "store_id": self.a, "product_id": self.product, "quantity": 3,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["quantity"], 7)
        response = self.client.post("/api/inventory/stock-in", headers=self.staff, json={
            "store_id": self.b, "product_id": self.product, "quantity": 3,
        })
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.quantities(), {self.a: 7, self.b: 8})

    def test_transfer_own_source_and_reject_unavailable_or_other_store(self):
        def transfer(source, destination, quantity):
            return self.client.post("/api/inventory/transfer", headers=self.staff, json={
                "from_store_id": source, "to_store_id": destination,
                "product_id": self.product, "quantity": quantity,
            })

        response = transfer(self.a, self.b, 2)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["remaining_stock"], 2)
        self.assertEqual(transfer(self.b, self.a, 1).status_code, 403)
        self.assertEqual(transfer(self.a, self.b, 3).status_code, 400)
        self.assertEqual(self.quantities(), {self.a: 2, self.b: 10})

    def test_order_checkout_and_return_preserve_authenticated_principal(self):
        response = self.client.post("/api/orders", headers=self.staff, json={
            "store_id": self.a, "customer_id": self.customer,
            "items": [{"product_id": self.product, "quantity": 2}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        order_id = response.json()["id"]
        self.assertEqual(Decimal(response.json()["total_amount"]), Decimal("20.00"))
        self.assertEqual(self.quantities()[self.a], 2)

        response = self.client.post(f"/api/orders/{order_id}/return", headers=self.staff)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "RETURNED")
        self.assertEqual(self.quantities()[self.a], 4)
        duplicate = self.client.post(f"/api/orders/{order_id}/return", headers=self.staff)
        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        self.assertEqual(self.quantities()[self.a], 4)

    def test_dashboard_requires_authentication_and_scopes_store_counts(self):
        url = "/api/inventory/dashboard-metrics"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, headers=self.login("synthetic_unbound")).status_code, 403)
        staff_response = self.client.get(url, headers=self.staff)
        admin_response = self.client.get(url, headers=self.admin)
        self.assertEqual(staff_response.status_code, 200, staff_response.text)
        self.assertEqual(admin_response.status_code, 200, admin_response.text)
        self.assertEqual(staff_response.json()["total_inventory_items"], 1)
        self.assertEqual(admin_response.json()["total_inventory_items"], 2)
        self.assertEqual(staff_response.json()["low_stock_warning_count"], 1)

    def test_no_implicit_admin_password_created_on_startup(self):
        response = self.client.post("/api/auth/login", data={"username": "admin", "password": "admin"})
        self.assertEqual(response.status_code, 401, response.text)


if __name__ == "__main__":
    unittest.main()
