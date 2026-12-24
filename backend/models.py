"""Pydantic request models for the hotel API."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


class CeoRegister(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=4, max_length=72)


class CeoLogin(BaseModel):
    name: str
    password: str


class EmployeeLogin(BaseModel):
    email: EmailStr
    password: str


class BranchManagerCreate(BaseModel):
    """Optional manager login made together with a new branch."""

    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=4, max_length=72)
    permissions: list[str] | None = None


class BranchCreate(BaseModel):
    location: str = Field(min_length=1, max_length=255)
    manager_id: int | None = None
    manager: BranchManagerCreate | None = None
    normal_rooms_available: int = Field(default=0, ge=0)
    deluxe_rooms_available: int = Field(default=0, ge=0)
    timezone: str = Field(default="UTC", min_length=1, max_length=60)
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("timezone")
    @classmethod
    def clean_timezone(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Timezone cannot be empty")
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(value)
        except Exception:
            raise ValueError("Unknown timezone")
        return value


class BranchUpdate(BaseModel):
    location: str | None = Field(default=None, min_length=1, max_length=255)
    manager_id: int | None = None
    normal_rooms_available: int | None = Field(default=None, ge=0)
    deluxe_rooms_available: int | None = Field(default=None, ge=0)
    timezone: str | None = Field(default=None, min_length=1, max_length=60)
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("timezone")
    @classmethod
    def clean_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Timezone cannot be empty")
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(value)
        except Exception:
            raise ValueError("Unknown timezone")
        return value


class EmployeeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=4, max_length=72)
    role: str = Field(min_length=1, max_length=50)
    salary: int = Field(default=0, ge=0, le=10_000_000)
    branch_id: int
    manager_id: int | None = None
    permissions: list[str] | None = None
    reason: str | None = Field(default=None, max_length=2000)


class EmployeeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=4, max_length=72)
    role: str | None = Field(default=None, min_length=1, max_length=50)
    salary: int | None = Field(default=None, ge=0, le=10_000_000)
    branch_id: int | None = None
    manager_id: int | None = None
    permissions: list[str] | None = None
    reason: str | None = Field(default=None, max_length=2000)


class TicketCreate(BaseModel):
    """Manual ticket: action is an endpoint like "POST /employees"."""

    action: str = Field(min_length=1, max_length=80)
    target_id: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=1, max_length=2000)


class TicketReview(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


def _valid_aadhaar(value: str) -> str:
    digits = re.sub(r"[\s-]", "", value.strip())
    if not re.fullmatch(r"\d{12}", digits):
        raise ValueError("Aadhaar number must be 12 digits")
    return digits


def _valid_phone(value: str) -> str:
    cleaned = re.sub(r"[\s-]", "", value.strip())
    if not re.fullmatch(r"\+?\d{10,15}", cleaned):
        raise ValueError("Phone number must have 10 to 15 digits")
    return cleaned


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    booking_id: str = Field(min_length=1, max_length=50)
    aadhaar_number: str = Field(min_length=1, max_length=20)
    phone_number: str = Field(min_length=1, max_length=20)
    email: EmailStr | None = None
    branch_id: int | None = None

    @field_validator("name", "booking_id")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value

    @field_validator("aadhaar_number")
    @classmethod
    def check_aadhaar(cls, value: str) -> str:
        return _valid_aadhaar(value)

    @field_validator("phone_number")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return _valid_phone(value)


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    booking_id: str | None = Field(default=None, min_length=1, max_length=50)
    aadhaar_number: str | None = Field(default=None, min_length=1, max_length=20)
    phone_number: str | None = Field(default=None, min_length=1, max_length=20)
    email: EmailStr | None = None
    branch_id: int | None = None

    @field_validator("name", "booking_id")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value

    @field_validator("aadhaar_number")
    @classmethod
    def check_aadhaar(cls, value: str | None) -> str | None:
        return None if value is None else _valid_aadhaar(value)

    @field_validator("phone_number")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return None if value is None else _valid_phone(value)


class CustomerReview(BaseModel):
    review: str = Field(min_length=1, max_length=2000)


class StayCreate(BaseModel):
    customer_id: int
    branch_id: int | None = None
    check_in_date: date
    check_out_date: date
    room_type: str | None = Field(default=None, max_length=50)
    room_number: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def check_dates(self):
        if self.check_out_date < self.check_in_date:
            raise ValueError("check_out_date must not be before check_in_date")
        return self


class StayUpdate(BaseModel):
    check_in_date: date | None = None
    check_out_date: date | None = None
    room_type: str | None = Field(default=None, max_length=50)
    room_number: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)


def _clean_tags(values: list[str] | None) -> list[str]:
    """Trim a list like facilities or packages, drop empties and duplicates."""
    out: list[str] = []
    for item in values or []:
        item = item.strip()
        if len(item) > 60:
            raise ValueError("Each item must be 60 characters or less")
        if item and item not in out:
            out.append(item)
    if len(out) > 50:
        raise ValueError("Use at most 50 items")
    return out


class RoomCategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", "description")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class RoomCategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", "description")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class FloorCreate(BaseModel):
    branch_id: int
    floor_number: int = Field(ge=-5, le=200)
    name: str | None = Field(default=None, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class FloorUpdate(BaseModel):
    floor_number: int | None = Field(default=None, ge=-5, le=200)
    name: str | None = Field(default=None, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class RoomCreate(BaseModel):
    floor_id: int
    room_number: str = Field(min_length=1, max_length=20)
    room_type: str = Field(default="normal", min_length=1, max_length=50)
    facilities: list[str] = Field(default_factory=list)
    packages: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("room_number", "room_type")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value

    @field_validator("facilities", "packages")
    @classmethod
    def clean_room_tags(cls, value: list[str]) -> list[str]:
        return _clean_tags(value)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class RoomBulkCreate(RoomCreate):
    """Create several similar rooms in one step. Numbers count up from room_number."""

    count: int = Field(default=1, ge=1, le=100)


class RoomUpdate(BaseModel):
    floor_id: int | None = None
    room_number: str | None = Field(default=None, min_length=1, max_length=20)
    room_type: str | None = Field(default=None, min_length=1, max_length=50)
    facilities: list[str] | None = None
    packages: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("room_number", "room_type")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty")
        return value

    @field_validator("facilities", "packages")
    @classmethod
    def clean_room_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_tags(value)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class BookingGuest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aadhaar_number: str = Field(min_length=1, max_length=20)
    phone_number: str = Field(min_length=1, max_length=20)
    email: EmailStr | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be empty")
        return value

    @field_validator("aadhaar_number")
    @classmethod
    def check_aadhaar(cls, value: str) -> str:
        return _valid_aadhaar(value)

    @field_validator("phone_number")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return _valid_phone(value)


class BookingCreate(BaseModel):
    branch_id: int
    check_in_date: date
    check_out_date: date
    room_ids: list[int] = Field(min_length=1)
    guests: list[BookingGuest] = Field(min_length=1)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def check_booking(self):
        if self.check_out_date <= self.check_in_date:
            raise ValueError("check_out_date must be after check_in_date")
        if len(set(self.room_ids)) != len(self.room_ids):
            raise ValueError("A room is selected more than once")
        aadhaars = [guest.aadhaar_number for guest in self.guests]
        if len(set(aadhaars)) != len(aadhaars):
            raise ValueError("The same Aadhaar number is listed more than once")
        return self


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    assignee_id: int
    timer_minutes: int | None = Field(default=None, ge=1, le=43200)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title cannot be empty")
        return value

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class TaskForward(BaseModel):
    employee_id: int
    note: str | None = Field(default=None, max_length=2000)
    timer_minutes: int | None = Field(default=None, ge=1, le=43200)


class TaskTimer(BaseModel):
    minutes: int = Field(ge=1, le=43200)


class TaskSubmit(BaseModel):
    summary: str = Field(min_length=1, max_length=4000)
    change_action: Literal[
        "update_salary", "update_employee", "update_branch", "update_resource"
    ] | None = None
    change_payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Say what you did for this task")
        return value


class TaskReview(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class SalaryChange(BaseModel):
    employee_id: int
    new_salary: int = Field(ge=0, le=10_000_000)


class EmployeeChange(BaseModel):
    employee_id: int
    changes: dict[str, Any] = Field(default_factory=dict)


class BranchChange(BaseModel):
    changes: dict[str, Any] = Field(default_factory=dict)


class ResourceChange(BaseModel):
    resource_id: int
    quantity: int = Field(ge=0, le=1_000_000)


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class RoomLockCreate(BaseModel):
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class RoomUnlock(BaseModel):
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ResourceCreate(BaseModel):
    branch_id: int
    name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(default=0, ge=0, le=1_000_000)
    unit: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be empty")
        return value

    @field_validator("unit", "notes")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ResourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    quantity: int | None = Field(default=None, ge=0, le=1_000_000)
    unit: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be empty")
        return value

    @field_validator("unit", "notes")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ResourceRequest(BaseModel):
    quantity: int = Field(ge=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=2000)
    timer_minutes: int | None = Field(default=None, ge=1, le=43200)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str | None) -> str | None:
        return _strip_optional(value)
