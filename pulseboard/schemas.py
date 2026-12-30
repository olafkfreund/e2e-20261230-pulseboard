"""Pydantic models for request bodies and API responses."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StrictInt, field_validator


class MonitorCreate(BaseModel):
    name: str
    url: str
    interval_seconds: StrictInt = Field(default=60, ge=1, le=3600)
    timeout_seconds: StrictInt = Field(default=5, ge=1, le=30)

    @field_validator("name")
    @classmethod
    def _name_not_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be empty")
        return value

    @field_validator("url")
    @classmethod
    def _url_is_absolute_http(cls, value: str) -> str:
        value = value.strip()
        try:
            parts = urlsplit(value)
            hostname = parts.hostname
            parts.port  # noqa: B018 - raises ValueError for an invalid port
        except ValueError as exc:
            raise ValueError("url is not a valid address") from exc
        if parts.scheme not in {"http", "https"} or not hostname:
            raise ValueError("url must be an absolute http or https address")
        return value


class Monitor(BaseModel):
    id: int
    name: str
    url: str
    interval_seconds: int
    timeout_seconds: int
    paused: bool
    state: Literal["unknown", "up", "down"]
    last_checked_at: str | None = None


class Check(BaseModel):
    id: int
    monitor_id: int
    at: str
    ok: bool
    status_code: int | None = None
    duration_ms: int
    error: str | None = None


class Incident(BaseModel):
    id: int
    monitor_id: int
    started_at: str
    ended_at: str | None = None


class Summary(BaseModel):
    total: int
    up: int
    down: int
    unknown: int
    paused: int
