# HearFlow

[![Frontend](https://img.shields.io/badge/Frontend-React%2018%20%2B%20TypeScript-61dafb?style=for-the-badge&logo=react&logoColor=061a23)](https://react.dev/)
[![Backend](https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLAlchemy-05998b?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Database](https://img.shields.io/badge/Database-PostgreSQL%20%2B%20Asyncpg-336791?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![DevOps](https://img.shields.io/badge/DevOps-Docker%20%2B%20Compose-2496ed?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![UI](https://img.shields.io/badge/UI-Ant%20Design%20v5-1677ff?style=for-the-badge&logo=antdesign&logoColor=white)](https://ant.design/)
[![i18n](https://img.shields.io/badge/i18n-react--i18next-26a69a?style=for-the-badge&logo=i18next&logoColor=white)](https://react.i18next.com/)

## Overview

**HearFlow** is a full-stack ERP and POS system for offline hearing-aid stores and small multi-store retail operations.

It focuses on the workflows that matter in day-to-day store operations:

- customer and service management
- appointment scheduling
- repair tracking
- POS checkout
- inventory movement and stock overview
- product, store, and employee administration
- bilingual Chinese / English experience

The project is designed as a modern replacement for legacy desktop tools, with a cleaner UI, stronger data rules, and a deployable Docker setup.

## Core Features

### Customer 360

- Customer profiles with duplicate-prevention rules
- Unified customer drawer with profile, purchase history, repairs, and fitting records
- Manual backfill support for stores migrating from offline spreadsheets

### Repairs and Service

- **Repair workbench**: server-paginated list, fuzzy search, store scope, and actionable deadline counters (open, overdue, today, next 3 days, later, delivered)
- Due-date-first ordering for open repairs; completed repairs never inflate the overdue queue
- Follow-up drawer: record a contact outcome, reschedule a repair, mark it sent to the factory or delivered, and review a timestamped actor-attributed history
- Status/date and history are persisted in the same transaction; optimistic expectations reject stale updates; delivered records are read-only in the workbench
- Manual repair creation and administrator export/import workflow; no automated calls, messages, or medical advice

### POS and Inventory

- Sales POS with cart workflow and customer binding
- Inventory center for stock lookup, stock-in, and transfer operations
- Product and inventory structures aligned with real retail spreadsheet fields
- Store-scoped and all-store views for admins

### Multi-store Operations

- Store-level filtering across key modules
- Admin can switch between all stores and a single store
- Staff and store managers stay scoped to their assigned store

### Management and Onboarding

- Product, store, and employee management
- Built-in help center for first-time users
- Settings center for language, default store, and interface preferences

### Bilingual UI

- Runtime Chinese / English language switch
- Ant Design locale integration
- UI shell translated while business data remains intact

## Modules

The current application includes:

- Dashboard
- Customers
- Repairs
- Calendar
- Sales POS
- Orders
- Inventory Center
- Products
- Stores
- Employees
- Settings
- Help Center

## Tech Stack

### Frontend

- React 18
- TypeScript
- Ant Design v5
- React Router DOM
- TanStack React Query
- Axios
- react-i18next

### Backend

- FastAPI
- Python
- SQLAlchemy
- Pydantic
- JWT authentication

### Database

- PostgreSQL
- Asyncpg

### DevOps

- Docker
- Docker Compose
- Nginx

## Quick Start

### 1. Build and start the stack

```bash
docker compose up -d --build
```

### 2. Seed demo data

**Use only on a disposable demo database.** This explicitly replaces transactions and demo account passwords. Startup itself creates missing tables and never drops existing tables; an incompatible schema instead requires a backup and explicit migration.

```bash
docker compose exec backend python seed.py --reset
```

### 3. Open the services

- Frontend: [http://localhost:3000](http://localhost:3000)
- Backend docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- PostgreSQL: `localhost:5432`

## Demo Accounts

Default demo credentials after seeding:

- `admin / Demo123!`

No default administrator is created on startup; seed the demo database before logging in.

## Deployment safety

The supplied Compose file is for local development only. Its published ports bind to loopback and its default database/JWT settings are for disposable demo data. Do not expose it to the Internet or use it with real customer records. Production needs a migrated database, separately provisioned accounts, strong database credentials, a random JWT secret of at least 32 characters and HTTPS. Set `APP_ENV` outside `development` to disable development schema initialization and demo seeding.

### Repair workbench schema upgrade (existing installations)

This upgrade adds only the `repair_workflow_events` table; it does not modify or reset existing repair records. Development startup creates missing tables automatically. For an existing production-style database, back up the database first, verify the configured target, and run this explicit additive migration before starting the upgraded application:

```bash
# Use the existing deployment's DATABASE_URL; do not put credentials in shell history.
python -m migrations.repair_workflow_v1 --apply
```

The migration requires an explicit `DATABASE_URL` and an existing HearFlow schema, is idempotent, and never drops or rewrites tables. It refuses an incompatible history table. Do not run the demo reset script on a deployed database.

### Repair workbench behavior

The Repairs screen opens on the active queue. Click a counter to filter, search by model/customer/phone, and use the server pagination; admin can view all stores or choose one. The reporting date follows the browser's local calendar date. Due-today and next-three-days are separate buckets. Select **Follow up** to record manual contact notes, adjust the delivery estimate, and update a status. A stale edit requires reopening the current record. Delivery is final: a later repair should be a new repair record. The timeline records operational outcomes and the authenticated operator, not automatic external communications.

The prior repair list endpoint remains available; the new `GET /api/repairs/workbench` and `GET/PATCH /api/repairs/{repair_id}/workflow` endpoints require authentication and enforce the employee's store scope.

## Docker Files

- Backend image: [Dockerfile](./Dockerfile)
- Frontend image: [frontend/Dockerfile](./frontend/Dockerfile)
- Compose stack: [docker-compose.yml](./docker-compose.yml)

## Backend regression tests

Install the development requirements and run the API/schema tests:

```bash
python -m venv .venv
# Activate .venv, then:
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Tests use isolated synthetic SQLite databases. They do not connect to the configured application database. The repair workflow suite covers exclusive deadline buckets, pagination/search, store roles, data-preserving migration, notes/status/date updates, stale conflicts, and terminal delivery.

The frontend uses route-level code splitting so users download page modules as they navigate rather than all page code on first load. Login/logout clears the React Query cache to avoid retaining another employee's records.

For opt-in PostgreSQL integration checks, create **a fresh empty local disposable database** named `hearflow_test_*`, set `HEARFLOW_TEST_POSTGRES_URL` to its `postgresql+asyncpg://` URL, and run:

```bash
python -m tests.postgres_repair_workflow_race
```

This verifies that the migration keeps a pre-existing synthetic repair and that two actual concurrent updates to the same repair yield one successful write, one stale-data conflict, and one matching history event. It refuses nonempty databases, nonlocal hosts, and unspecified test URLs. The existing checkout-race script is separate and requires its own fresh empty test database.

Manual frontend smoke: sign in as a synthetic store employee, open Repairs, check the overdue counter and store scope, select a repair, record a note, reschedule or mark delivered, verify the timeline and counters, and confirm delivered records cannot be edited.

## Repository Structure

```text
.
|- app/                FastAPI backend
|- frontend/           React + TypeScript frontend
|- Dockerfile          Backend container image
|- docker-compose.yml  Full-stack orchestration
`- seed.py             Demo seed script
```

## Notes

- The frontend is optimized for a modern desktop ERP workflow.
- Demo data is intentionally seeded to make dashboards and operational pages easier to review.
- The system supports both Chinese and English UI modes.

## Disclaimer

For open-source compliance:

- real customer and patient data has been removed
- production secrets are not included
- the repository is intended to run with seeded demo data only

## License

This repository is currently provided for portfolio and demonstration use unless a separate license is added.
