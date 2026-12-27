from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import RepairStatus


class RepairRecordCreate(BaseModel):
    customer_id: uuid.UUID
    store_id: uuid.UUID
    machine_model: str = Field(min_length=1, max_length=255)
    receive_date: date
    due_date: date
    issue_description: str | None = None
    status: RepairStatus = RepairStatus.PENDING
    handled_by: uuid.UUID | None = None

    @field_validator("machine_model", mode="before")
    @classmethod
    def strip_model(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_dates(self):
        if self.due_date < self.receive_date:
            raise ValueError("Due date cannot precede receive date")
        return self


class RepairRecordResponse(BaseModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    customer_name: str
    customer_phone: str
    store_id: uuid.UUID
    store_name: str
    machine_model: str
    receive_date: date
    due_date: date
    issue_description: str | None
    status: RepairStatus
    handled_by: uuid.UUID | None
    handled_by_name: str | None


class RepairImportResult(BaseModel):
    imported_count: int
    skipped_count: int


class RepairQueueSummary(BaseModel):
    all: int
    open: int
    overdue: int
    today: int
    due_soon: int
    upcoming: int
    delivered: int


class RepairQueueResponse(BaseModel):
    items: list[RepairRecordResponse]
    total: int
    page: int
    page_size: int
    as_of: date
    summary: RepairQueueSummary


class RepairWorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_status: RepairStatus
    expected_due_date: date
    status: RepairStatus | None = None
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def strip_note(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_action(self):
        if self.status is None and self.due_date is None and self.note is None:
            raise ValueError("At least one workflow change or follow-up note is required")
        return self


class RepairWorkflowEventResponse(BaseModel):
    id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    previous_status: RepairStatus
    new_status: RepairStatus
    previous_due_date: date
    new_due_date: date
    note: str | None
    created_at: datetime
