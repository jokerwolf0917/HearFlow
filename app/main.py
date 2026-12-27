import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect

from app import models  # noqa: F401
from app.core.security import get_app_env
from app.database import Base, engine
from app.routers.analytics import router as analytics_router
from app.routers.appointment import router as appointment_router
from app.routers.auth import router as auth_router
from app.routers.customers import router as customers_router
from app.routers.employee import router as employee_router
from app.routers.fittings import router as fittings_router
from app.routers.inventory import router as inventory_router
from app.routers.order import router as order_router
from app.routers.product import router as product_router
from app.routers.repairs import router as repairs_router
from app.routers.store import router as store_router


cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173",
).split(",")


app = FastAPI(title="Hearing Aid ERP Backend")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in cors_origins if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(customers_router)
app.include_router(repairs_router)
app.include_router(fittings_router)
app.include_router(appointment_router)
app.include_router(inventory_router)
app.include_router(order_router)
app.include_router(analytics_router)
app.include_router(employee_router)
app.include_router(store_router)
app.include_router(product_router)


def _prepare_development_schema(sync_conn) -> None:
    """Create missing tables, but never drop or rewrite existing data at startup."""
    inspector = inspect(sync_conn)
    table_names = set(inspector.get_table_names())
    incompatible = []
    legacy_tables = {"audiograms", "product_serials", "users"} & table_names
    if legacy_tables:
        incompatible.append("legacy tables: " + ", ".join(sorted(legacy_tables)))

    for table in Base.metadata.sorted_tables:
        if table.name not in table_names:
            continue  # create_all can safely create missing tables.
        existing_columns = {column["name"] for column in inspector.get_columns(table.name)}
        missing_columns = {column.name for column in table.columns} - existing_columns
        if missing_columns:
            incompatible.append(f"{table.name}: missing {', '.join(sorted(missing_columns))}")

    if incompatible:
        raise RuntimeError(
            "Incompatible database schema; existing data was not removed. "
            "Back up the database and migrate it explicitly, or use a fresh disposable demo database. "
            + "; ".join(incompatible)
        )
    Base.metadata.create_all(sync_conn)


@app.on_event("startup")
async def on_startup() -> None:
    if get_app_env() != "development":
        return

    async with engine.begin() as conn:
        await conn.run_sync(_prepare_development_schema)


@app.get("/")
async def root() -> dict[str, str]:
    return {"message": "ERP Backend Running"}
