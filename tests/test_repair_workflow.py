"""Synthetic API regression tests for the repair workbench and history."""
import asyncio
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Never import a deployed database configuration for the test.
with patch.dict(os.environ, {
    "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
    "JWT_SECRET_KEY": "test-only-secret-not-for-real-deployment",
    "APP_ENV": "development",
}):
    from app.core.security import get_password_hash
    from app.database import Base, get_db
    from app.main import app
    from app.models import Customer, Employee, EmployeeRole, RepairRecord, RepairStatus, RepairWorkflowEvent, Store
    from migrations.repair_workflow_v1 import add_repair_workflow_table


class RepairMigrationTests(unittest.TestCase):
    def test_additive_migration_preserves_existing_data_and_is_idempotent(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as conn:
                # Recreate only the previous schema, not the new history table.
                Base.metadata.create_all(conn, tables=[
                    table for table in Base.metadata.sorted_tables
                    if table.name != RepairWorkflowEvent.__tablename__
                ])
                conn.execute(text(
                    "INSERT INTO stores (id, name, store_type) VALUES "
                    "('00000000000000000000000000000001', 'Synthetic store', 'street')"
                ))
                add_repair_workflow_table(conn)
                add_repair_workflow_table(conn)
                self.assertIn("repair_workflow_events", inspect(conn).get_table_names())
                self.assertEqual(conn.scalar(text("SELECT name FROM stores")), "Synthetic store")
        finally:
            engine.dispose()


class RepairWorkflowTests(unittest.TestCase):
    today = date(2026, 12, 27)

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmpdir.name) / 'repair.sqlite3'}")
        self.addCleanup(lambda: asyncio.run(self.engine.dispose()))
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

        async def test_db():
            async with self.sessions() as session:
                yield session

        self.enterContext(patch.dict(os.environ, {"APP_ENV": "development"}))
        self.enterContext(patch("app.main.engine", self.engine))
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.client = self.enterContext(TestClient(app))
        asyncio.run(self.fixtures())
        self.admin = self.login("admin_fixture")
        self.staff = self.login("staff_fixture")
        self.other_staff = self.login("other_fixture")
        self.unbound = self.login("unbound_fixture")

    async def fixtures(self):
        async with self.sessions.begin() as session:
            a, b = Store(name="Fixture store A"), Store(name="Fixture store B")
            session.add_all([a, b])
            await session.flush()
            ca = Customer(name="Synthetic Alpha", phone="fixture-a", primary_store_id=a.id)
            cb = Customer(name="Synthetic Beta", phone="fixture-b", primary_store_id=b.id)
            password = get_password_hash("test-password-only")
            admin = Employee(username="admin_fixture", hashed_password=password, role=EmployeeRole.ADMIN)
            staff = Employee(username="staff_fixture", hashed_password=password, role=EmployeeRole.STAFF, store_id=a.id)
            other = Employee(username="other_fixture", hashed_password=password, role=EmployeeRole.STAFF, store_id=b.id)
            unbound = Employee(username="unbound_fixture", hashed_password=password, role=EmployeeRole.STAFF)
            session.add_all([ca, cb, admin, staff, other, unbound])
            await session.flush()
            self.a, self.b = str(a.id), str(b.id)
            self.ca, self.cb = str(ca.id), str(cb.id)
            self.admin_id, self.staff_id = str(admin.id), str(staff.id)
            self.repairs = {}
            for key, customer, store, delta, status in [
                ("late", ca, a, -2, RepairStatus.PENDING),
                ("today", ca, a, 0, RepairStatus.FACTORY),
                ("soon", ca, a, 3, RepairStatus.PENDING),
                ("later", ca, a, 4, RepairStatus.PENDING),
                ("done", ca, a, -4, RepairStatus.DELIVERED),
                ("other", cb, b, -1, RepairStatus.PENDING),
                ("shared", ca, b, 1, RepairStatus.FACTORY),
            ]:
                record = RepairRecord(
                    customer_id=customer.id, store_id=store.id, machine_model=f"Fixture {key}",
                    receive_date=self.today - timedelta(days=10), due_date=self.today + timedelta(days=delta),
                    status=status,
                )
                session.add(record)
                await session.flush()
                self.repairs[key] = str(record.id)

    def login(self, username):
        result = self.client.post("/api/auth/login", data={"username": username, "password": "test-password-only"})
        self.assertEqual(result.status_code, 200, result.text)
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    def workbench(self, headers, **params):
        return self.client.get("/api/repairs/workbench", params={"as_of": self.today.isoformat(), **params}, headers=headers)

    def workflow(self, key, headers, **payload):
        return self.client.patch(f"/api/repairs/{self.repairs[key]}/workflow", headers=headers, json=payload)

    def history(self, key, headers):
        return self.client.get(f"/api/repairs/{self.repairs[key]}/workflow", headers=headers)

    def test_workbench_deadline_buckets_are_exclusive_and_scoped(self):
        expected = {"all": 5, "open": 4, "overdue": 1, "today": 1, "due_soon": 1, "upcoming": 1, "delivered": 1}
        response = self.workbench(self.staff)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["summary"], expected)
        self.assertEqual([r["id"] for r in response.json()["items"]], [self.repairs[k] for k in ("late", "today", "soon", "later")])
        for bucket, key in [("overdue", "late"), ("today", "today"), ("due_soon", "soon"), ("upcoming", "later"), ("delivered", "done")]:
            result = self.workbench(self.staff, queue=bucket).json()
            self.assertEqual(result["summary"], expected)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["id"], self.repairs[key])
        global_counts = self.workbench(self.admin).json()["summary"]
        self.assertEqual(global_counts["all"], 7)
        self.assertEqual(global_counts["open"], 6)
        self.assertEqual(self.workbench(self.admin, store_id=self.a).json()["summary"], expected)

    def test_workbench_server_pagination_search_and_empty_count(self):
        result = self.workbench(self.staff, queue="open", page=2, page_size=2).json()
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["page"], 2)
        self.assertEqual([r["id"] for r in result["items"]], [self.repairs["soon"], self.repairs["later"]])
        result = self.workbench(self.staff, queue="all", search="fixture DONE").json()
        self.assertEqual(result["summary"]["delivered"], 1)
        self.assertEqual(result["summary"]["open"], 0)
        self.assertEqual(result["items"][0]["id"], self.repairs["done"])
        result = self.workbench(self.staff, search="fixture-b").json()
        self.assertEqual(result["summary"]["all"], 0)
        self.assertEqual(result["items"], [])

    def test_workbench_and_history_deny_cross_store_and_unbound_accounts(self):
        self.assertEqual(self.client.get("/api/repairs/workbench").status_code, 401)
        self.assertEqual(self.workbench(self.unbound).status_code, 403)
        self.assertEqual(self.workbench(self.staff, store_id=self.b).status_code, 403)
        self.assertEqual(self.history("other", self.staff).status_code, 404)
        self.assertEqual(self.history("late", self.unbound).status_code, 403)
        self.assertEqual(self.workflow("other", self.staff, expected_status="PENDING", expected_due_date="2026-12-26", note="forbidden").status_code, 404)
        self.assertEqual(self.history("other", self.admin).status_code, 200)

    def test_workflow_status_reschedule_notes_history_and_delivered_final(self):
        update = self.workflow(
            "late", self.staff, expected_status="PENDING", expected_due_date="2026-12-25",
            status="FACTORY", due_date="2026-12-29", note="  Synthetic factory follow-up  ",
        )
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(update.json()["status"], "FACTORY")
        self.assertEqual(update.json()["due_date"], "2026-12-29")
        self.assertEqual(self.workbench(self.staff).json()["summary"]["overdue"], 0)
        self.assertEqual(self.workbench(self.staff).json()["summary"]["due_soon"], 2)
        event = self.history("late", self.staff).json()[0]
        self.assertEqual(event["actor_id"], self.staff_id)
        self.assertEqual(event["actor_name"], "staff_fixture")
        self.assertEqual(event["note"], "Synthetic factory follow-up")
        self.assertEqual((event["previous_status"], event["new_status"]), ("PENDING", "FACTORY"))
        self.assertEqual((event["previous_due_date"], event["new_due_date"]), ("2026-12-25", "2026-12-29"))
        note = self.workflow("late", self.staff, expected_status="FACTORY", expected_due_date="2026-12-29", note="Synthetic note only")
        self.assertEqual(note.status_code, 200, note.text)
        delivered = self.workflow("late", self.staff, expected_status="FACTORY", expected_due_date="2026-12-29", status="DELIVERED")
        self.assertEqual(delivered.status_code, 200, delivered.text)
        self.assertEqual(self.workbench(self.staff).json()["summary"]["open"], 3)
        self.assertEqual(self.history("late", self.staff).status_code, 200)
        self.assertEqual(len(self.history("late", self.staff).json()), 3)
        self.assertEqual(self.workflow("late", self.staff, expected_status="DELIVERED", expected_due_date="2026-12-29", status="PENDING").status_code, 409)
        self.assertEqual(len(self.history("late", self.staff).json()), 3)

    def test_invalid_stale_or_spoofed_updates_leave_no_event(self):
        expected = dict(expected_status="PENDING", expected_due_date="2026-12-25")
        self.assertEqual(self.workflow("late", self.staff, **expected, due_date="2026-12-16").status_code, 422)
        self.assertEqual(self.workflow("late", self.staff, **expected, status="PENDING").status_code, 422)
        self.assertEqual(self.workflow("late", self.staff, **expected, note="   ").status_code, 422)
        self.assertEqual(self.workflow("late", self.staff, **expected, note="x"*501).status_code, 422)
        self.assertEqual(self.workflow("late", self.staff, **expected, note="test spoof", actor_id=self.admin_id).status_code, 422)
        self.assertEqual(self.workflow("late", self.staff, expected_status="FACTORY", expected_due_date="2026-12-25", note="stale").status_code, 409)
        self.assertEqual(self.workflow("late", self.staff, expected_status="PENDING", expected_due_date="2026-12-26", note="stale").status_code, 409)
        self.assertEqual(self.history("late", self.staff).json(), [])
        update = self.workflow("late", self.staff, **expected, due_date="2026-12-29")
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(self.workflow("late", self.staff, **expected, due_date="2027-01-01").status_code, 409)
        self.assertEqual(len(self.history("late", self.staff).json()), 1)

    def test_create_repair_validates_relationships_dates_and_handler(self):
        payload = dict(customer_id=self.ca, store_id=self.a, machine_model="Fixture new", receive_date="2026-12-20", due_date="2026-12-30")
        self.assertEqual(self.client.post("/api/repairs", headers=self.staff, json={**payload, "customer_id": self.cb}).status_code, 404)
        self.assertEqual(self.client.post("/api/repairs", headers=self.staff, json={**payload, "handled_by": self.admin_id}).status_code, 403)
        self.assertEqual(self.client.post("/api/repairs", headers=self.staff, json={**payload, "due_date": "2026-12-19"}).status_code, 422)
        self.assertEqual(self.client.post("/api/repairs", headers=self.staff, json={**payload, "machine_model": "  "}).status_code, 422)
        created = self.client.post("/api/repairs", headers=self.staff, json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["handled_by"], self.staff_id)

    def test_customer_detail_cannot_leak_other_store_repair(self):
        staff_view = self.client.get(f"/api/customers/{self.ca}/details", headers=self.staff)
        self.assertEqual(staff_view.status_code, 200, staff_view.text)
        self.assertEqual(len(staff_view.json()["repairs"]), 5)
        self.assertNotIn(self.repairs["shared"], [record["id"] for record in staff_view.json()["repairs"]])
        admin_view = self.client.get(f"/api/customers/{self.ca}/details", headers=self.admin)
        self.assertEqual(admin_view.status_code, 200, admin_view.text)
        self.assertEqual(len(admin_view.json()["repairs"]), 6)
        self.assertEqual(self.client.get(f"/api/customers/{self.ca}/details", headers=self.unbound).status_code, 403)
        self.assertEqual(self.client.get(f"/api/customers/{self.ca}/details", headers=self.other_staff).status_code, 403)


if __name__ == "__main__":
    unittest.main()
