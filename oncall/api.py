"""The dashboard's API. Only for this computer: uv run python -m oncall.api"""

import asyncio
import logging
from collections.abc import AsyncIterator, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from evals.score import overview, read
from oncall.run import (
    ROOT,
    Agent,
    NoModel,
    RunProblem,
    agent,
    overloaded,
    quota_used_up,
    real_model,
)
from oncall.view import view

PORT = 8090
PAGE = ROOT / "web" / "dist"
log = logging.getLogger("uvicorn.error")


class NewIncident(BaseModel):
    alert: str = Field(min_length=3, max_length=500)


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    change_id: str


@asynccontextmanager
async def real_agent() -> AsyncIterator[tuple[Agent, str | None]]:
    """Without a key, incidents can still be read and decided."""
    try:
        model, missing = real_model(), None
    except RunProblem as problem:
        model, missing = NoModel(), str(problem)
    async with agent(model) as running:
        yield running, missing


def create_app(open_agent=real_agent) -> FastAPI:
    problems: dict[str, str] = {}  # why the last work on an incident stopped
    tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        opened: AbstractAsyncContextManager = open_agent()
        async with opened as (app.state.agent, app.state.missing):
            yield
            for task in tasks:
                task.cancel()  # every finished step is saved
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="On-call agent", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def only_our_page(request: Request, call_next):
        """Another website, open in the same browser, must not be able to press Approve."""
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "requests from other websites are refused"}, 403)
        return await call_next(request)

    @app.exception_handler(RunProblem)
    async def explain(request: Request, problem: RunProblem):
        status = 404 if str(problem).startswith("there is no incident") else 409
        return JSONResponse({"detail": str(problem)}, status)

    def in_background(incident: str, work: Coroutine) -> None:
        async def run():
            problems.pop(incident, None)
            try:
                await work
            except Exception as error:
                log.warning("%s stopped: %s", incident, type(error).__name__)
                problems[incident] = _explain(error)

        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def must_be_free(needs_model: bool) -> None:
        if needs_model and app.state.missing:
            raise HTTPException(503, app.state.missing)
        if tasks:
            raise HTTPException(409, "The agent is busy with an incident. One at a time.")

    @app.get("/api/incidents")
    async def incidents() -> list[dict]:
        rows = await app.state.agent.recent()
        return [row | {"working": row["id"] in app.state.agent.working} for row in rows]

    @app.post("/api/incidents", status_code=202)
    async def open_incident(new: NewIncident) -> dict:
        must_be_free(needs_model=True)
        running = app.state.agent
        incident = await running.open(new.alert)
        in_background(incident, running.investigate(incident))
        return {"id": incident}

    @app.get("/api/incidents/{incident}")
    async def one_incident(incident: str) -> dict:
        running = app.state.agent
        state = await running.state(incident)
        return view(state, incident in running.working, problems.get(incident))

    @app.post("/api/incidents/{incident}/continue", status_code=202)
    async def go_on(incident: str) -> dict:
        must_be_free(needs_model=True)
        await app.state.agent.state(incident)  # 404 if unknown
        in_background(incident, app.state.agent.investigate(incident))
        return {"id": incident}

    @app.post("/api/incidents/{incident}/decision", status_code=202)
    async def decide(incident: str, wanted: Decision) -> dict:
        running = app.state.agent
        await running.check_waiting(incident, wanted.change_id)  # explain a mistake at once
        must_be_free(needs_model=False)
        in_background(incident, running.decide(incident, wanted.decision, wanted.change_id))
        return {"id": incident}

    @app.get("/api/evaluation")
    async def evaluation() -> dict | None:
        """Only the test set: the tuning cases are no fair score."""
        return overview(read("test"))

    if PAGE.exists():
        app.mount("/", StaticFiles(directory=PAGE, html=True))
    return app


def _explain(error: Exception) -> str:
    if isinstance(error, RunProblem):
        return str(error)
    if quota_used_up(error):
        return "The model's free quota is used up for now. Continue later, nothing is lost."
    if overloaded(error):
        return "The model is busy right now. Continue in a few minutes, nothing is lost."
    return f"The work stopped ({type(error).__name__}). Every finished step is saved."


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=PORT, access_log=False)
