"""FastAPI application: JSON API, web UI and scheduler lifecycle."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pulseboard.db import DuplicateNameError, Repository
from pulseboard.scheduler import Scheduler
from pulseboard.schemas import Check, Incident, Monitor, MonitorCreate, Summary

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML = STATIC_DIR / "index.html"
CSP = "default-src 'self'"

_NOT_FOUND = "Monitor not found"
_DUPLICATE = "A monitor with this name already exists"


def _repo(request: Request) -> Repository:
    return request.app.state.repo


def _scheduler(request: Request) -> Scheduler:
    return request.app.state.scheduler


def _require(monitor: dict[str, Any] | None) -> dict[str, Any]:
    if monitor is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return monitor


def create_app(
    db_path: str, *, start_scheduler: bool = True, scheduler_tick: float = 0.25
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        repo = Repository(db_path)
        scheduler = Scheduler(repo, tick_seconds=scheduler_tick)
        app.state.repo = repo
        app.state.scheduler = scheduler
        if start_scheduler:
            await scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            repo.close()

    app = FastAPI(title="PulseBoard", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # -- monitors --------------------------------------------------------------

    @app.post(
        "/api/monitors",
        response_model=Monitor,
        status_code=status.HTTP_201_CREATED,
    )
    def create_monitor(body: MonitorCreate, request: Request) -> dict[str, Any]:
        try:
            monitor = _repo(request).create_monitor(
                body.name, body.url, body.interval_seconds, body.timeout_seconds
            )
        except DuplicateNameError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE
            ) from None
        _scheduler(request).notify(monitor["id"])
        return monitor

    @app.get("/api/monitors", response_model=list[Monitor])
    def list_monitors(request: Request) -> list[dict[str, Any]]:
        return _repo(request).list_monitors()

    @app.get("/api/monitors/{monitor_id}", response_model=Monitor)
    def get_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        return _require(_repo(request).get_monitor(monitor_id))

    @app.delete(
        "/api/monitors/{monitor_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
    )
    def delete_monitor(monitor_id: int, request: Request) -> Response:
        if not _repo(request).delete_monitor(monitor_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        _scheduler(request).forget(monitor_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post("/api/monitors/{monitor_id}/pause", response_model=Monitor)
    def pause_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        monitor = _require(_repo(request).set_paused(monitor_id, True))
        _scheduler(request).forget(monitor_id)
        return monitor

    @app.post("/api/monitors/{monitor_id}/resume", response_model=Monitor)
    def resume_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        monitor = _require(_repo(request).set_paused(monitor_id, False))
        _scheduler(request).notify(monitor_id)
        return monitor

    @app.get("/api/monitors/{monitor_id}/checks", response_model=list[Check])
    def list_checks(
        monitor_id: int,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        repo = _repo(request)
        _require(repo.get_monitor(monitor_id))
        return repo.list_checks(monitor_id, limit)

    # -- incidents & summary ---------------------------------------------------

    @app.get("/api/incidents", response_model=list[Incident])
    def list_incidents(
        request: Request, open: bool = Query(default=False)  # noqa: A002
    ) -> list[dict[str, Any]]:
        return _repo(request).list_incidents(open_only=open)

    @app.get("/api/summary", response_model=Summary)
    def summary(request: Request) -> dict[str, int]:
        return _repo(request).summary()

    # -- web UI ----------------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(
            INDEX_HTML,
            media_type="text/html",
            headers={"Content-Security-Policy": CSP},
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app
