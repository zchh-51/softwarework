"""二期 HTTP 接口与持久化调度。"""

from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
from pathlib import Path
import sqlite3
from threading import Event, Thread
from typing import Annotated

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .domain import PROJECT, Problem, chart_svg
from .store import Store


class ImportRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=40)
    csv_text: str = Field(min_length=1, max_length=250_000)


class Parameters(BaseModel):
    parameters: dict[str, float]


class SchemeRequest(Parameters):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")


class ForecastRequest(BaseModel):
    import_id: int = Field(gt=0)
    scheme_id: int | None = Field(default=None, gt=0)


class ScheduleRequest(ForecastRequest):
    due_at: datetime

    @field_validator("due_at")
    @classmethod
    def require_timezone(cls, value):
        if value.utcoffset() is None:
            raise ValueError("due_at 需要包含时区，例如 +08:00")
        return value


Limit = Annotated[int, Query(ge=1, le=200)]


def make_app(db_path=None, *, enable_scheduler=True):
    path = db_path or os.getenv("QINGHE_DB", str(PROJECT / ".qinghe-data" / "qinghe.db"))
    store = Store(Path(path))

    @asynccontextmanager
    async def lifespan(_app):
        store.initialize()
        stop = Event()

        def process_queue():
            while not stop.is_set():
                try:
                    if store.tick():
                        continue
                except Exception:
                    logging.getLogger(__name__).exception("Scheduler transaction failed")
                stop.wait(1)

        worker = Thread(target=process_queue, name="qinghe-scheduler", daemon=True)
        if enable_scheduler:
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if enable_scheduler:
                worker.join(timeout=11)

    app = FastAPI(title="青河流域洪水预报系统", version="2.0.0", lifespan=lifespan)
    web = Path(__file__).with_name("web")
    app.mount("/workbench", StaticFiles(directory=web), name="workbench")

    @app.get("/", include_in_schema=False)
    def workbench():
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(Problem)
    async def problem_handler(_request: Request, error: Problem):
        return JSONResponse({"detail": error.message}, status_code=error.status)

    @app.exception_handler(sqlite3.OperationalError)
    async def sqlite_unavailable(_request: Request, error: sqlite3.OperationalError):
        logging.getLogger(__name__).error("SQLite unavailable: %s", error)
        return JSONResponse({"detail": "数据库暂时不可用"}, status_code=503)

    @app.get("/health", tags=["运行状态"])
    def health() -> dict:
        store.health()
        return {"status": "ok", "database": "sqlite", "scheduler_enabled": enable_scheduler}

    @app.post("/imports/demo", tags=["M1 数据质控"])
    def demo_import() -> list[dict]:
        """导入随项目发放的四场青河数据，同一场次同一内容幂等。"""
        return store.import_demo()

    @app.post("/imports", tags=["M1 数据质控"], status_code=201)
    def add_import(body: ImportRequest) -> dict:
        """保存 CSV 原文、解析结果和带行号的质控标记。"""
        return store.add_import(body.event_id, body.csv_text)

    @app.get("/imports", tags=["M1 数据质控"])
    def imports(event_id: str | None = None) -> list[dict]:
        return store.list_imports(event_id)

    @app.get("/imports/{import_id}", tags=["M1 数据质控"])
    def inspect_import(import_id: int) -> dict:
        return store.get_import(import_id)

    @app.post("/forecasts", tags=["M2 预报"], status_code=201)
    def issue_forecast(body: ForecastRequest) -> dict:
        """手动起报，省略方案编号时选当前默认方案。"""
        return store.start(body.import_id, body.scheme_id)

    @app.post("/schedules", tags=["M2 预报"], status_code=201)
    def schedule(body: ScheduleRequest) -> dict:
        """持久化一次性定时起报，创建时锁定数据批次和方案。"""
        return store.schedule(body.import_id, body.scheme_id, body.due_at)

    @app.get("/schedules/{schedule_id}", tags=["M2 预报"])
    def get_schedule(schedule_id: int) -> dict:
        return store.get_schedule(schedule_id)

    @app.get("/schedules", tags=["M2 预报"])
    def list_schedules(limit: Limit = 50) -> list[dict]:
        return store.list_schedules(limit)

    @app.get("/forecasts", tags=["M3 结果管理"])
    def forecasts(event_id: str | None = None, limit: Limit = 50) -> list[dict]:
        return store.list_runs(event_id, limit)

    @app.get("/forecasts/{forecast_id}", tags=["M3 结果管理"])
    def get_forecast(forecast_id: int) -> dict:
        """查询过程线、评价指标和当次计算使用的完整快照。"""
        return store.get_run(forecast_id)

    @app.get("/forecasts/{forecast_id}/chart.svg", tags=["M3 结果管理"], response_class=Response,
             responses={200: {"content": {"image/svg+xml": {}}}})
    def chart(forecast_id: int, overlay: bool = True):
        run = store.get_run(forecast_id)
        return Response(chart_svg(run["event_id"], run["output"]["series"], overlay), media_type="image/svg+xml")

    @app.post("/forecasts/{forecast_id}/publish", tags=["M3 结果管理"])
    def publish(forecast_id: int) -> dict:
        """记录已签发状态和时间，重复请求保留首次签发时间。"""
        return store.publish(forecast_id)

    @app.get("/schemes", tags=["M4 方案管理"])
    def schemes() -> dict:
        return store.list_schemes()

    @app.post("/schemes", tags=["M4 方案管理"], status_code=201)
    def create_scheme(body: SchemeRequest) -> dict:
        return store.create_scheme(body.name.strip(), body.parameters)

    @app.post("/schemes/{scheme_id}/versions", tags=["M4 方案管理"], status_code=201)
    def new_version(scheme_id: int, body: Parameters) -> dict:
        return store.create_scheme(None, body.parameters, previous=scheme_id)

    @app.post("/schemes/{scheme_id}/activate", tags=["M4 方案管理"])
    def activate(scheme_id: int) -> dict:
        return store.activate(scheme_id)

    @app.delete("/schemes/{scheme_id}", tags=["M4 方案管理"])
    def archive(scheme_id: int) -> dict:
        """归档方案，保留既有运行对该版本的引用。"""
        return store.archive(scheme_id)

    @app.post("/forecasts/{forecast_id}/replay", tags=["M5 留痕与回放"], status_code=201)
    def replay(forecast_id: int) -> dict:
        return store.replay(forecast_id)

    @app.get("/audit", tags=["M5 留痕与回放"])
    def audit(entity: str | None = None, entity_id: int | None = None, limit: Limit = 100) -> list[dict]:
        return store.list_audit(entity, entity_id, limit)

    return app


app = make_app()
