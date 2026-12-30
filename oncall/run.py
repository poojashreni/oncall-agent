"""Connects the agent to the real world: model, MCP server, saved state and health check."""

import asyncio
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from langchain_core.language_models import BaseChatModel, FakeListChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from mcp import Client, StdioServerParameters
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from oncall.access import AccessError, connect
from oncall.agent import build_graph, start
from oncall.fixes import FixRunner
from oncall.guides import DbSettings
from oncall.tools import ToolProblem, Tools

ROOT = Path(__file__).parents[1]
HEALTHY_WITHIN = 240  # seconds after a repair. Old errors stay in the numbers for a minute
CHECK_EVERY = 5
NORMAL_SECONDS = 0.5
FRESH_SECONDS = 30


class ModelSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True, env_ignore_empty=True
    )

    llm_model: str = "gemini-3.5-flash-lite"
    llm_requests_per_minute: int = 10  # free plans refuse more than a few per minute
    google_api_key: SecretStr | None = None


class RunProblem(Exception):
    """A message for the person at the keyboard."""


def real_model() -> BaseChatModel:
    from langchain_google_genai import ChatGoogleGenerativeAI  # slow to import

    settings = ModelSettings()
    if settings.google_api_key is None:
        raise RunProblem("GOOGLE_API_KEY is missing in .env, see .env.example")
    return ChatGoogleGenerativeAI(
        model=settings.llm_model,
        google_api_key=settings.google_api_key,
        rate_limiter=InMemoryRateLimiter(
            requests_per_second=settings.llm_requests_per_minute / 60, max_bucket_size=2
        ),
        max_retries=2,
        timeout=90,
    )


def quota_used_up(error: Exception) -> bool:
    return "429" in str(error) or "RESOURCE_EXHAUSTED" in str(error)


def overloaded(error: Exception) -> bool:
    """The model's servers are busy for a moment. Trying again later helps."""
    return "503" in str(error) or "UNAVAILABLE" in str(error)


class NoModel(FakeListChatModel):
    """For everything that needs no language model: showing, approving, rejecting."""

    responses: list[str] = [""]

    def bind_tools(self, tools, **kwargs):
        return self


def looks_healthy(tools: Tools, now: datetime) -> bool:
    """Every service runs, and customers get quick answers without errors right now."""
    services = tools.list_services()["services"]
    if any(s["problem"] or s["ready"] != s["wanted"] for s in services):
        return False
    for metric, most in (("error_share", 0.0), ("response_time_p95", NORMAL_SECONDS)):
        points = tools.get_metrics("storefront", metric, minutes=1)["points"]
        if not points or points[-1]["value"] > most:
            return False
        at = datetime.strptime(points[-1]["at"], "%H:%M:%S").time()
        age = (now - datetime.combine(now.date(), at, UTC)).total_seconds() % 86400
        if age > FRESH_SECONDS:
            return False
    return True


async def wait_until_healthy() -> bool:
    tools = Tools(connect())
    end = time.monotonic() + HEALTHY_WITHIN
    while time.monotonic() < end:
        try:
            if await asyncio.to_thread(looks_healthy, tools, datetime.now(UTC)):
                return True
        except (ToolProblem, AccessError):
            pass  # not reachable for a moment while something restarts
        await asyncio.sleep(CHECK_EVERY)
    return False


@asynccontextmanager
async def mcp_tools() -> AsyncIterator[tuple[list[dict], Callable[[str, dict], Awaitable[str]]]]:
    """Start the MCP server as its own program. It never gets the model's key."""
    environment = {k: v for k, v in os.environ.items() if not k.endswith(("_KEY", "_TOKEN"))}
    command = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "oncall.server"],
        cwd=str(ROOT),
        env=environment,
    )
    problem = None
    async with Client(command) as client:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in (await client.list_tools()).tools
        ]

        async def call(name: str, arguments: dict) -> str:
            answer = await client.call_tool(name, arguments)
            text = "\n".join(part.text for part in answer.content if part.type == "text")
            return f"Error: {text}" if answer.is_error else text

        try:
            yield tools, call
        except Exception as error:
            problem = error  # raised below: inside, the client would wrap it in a group of errors
    if problem:
        raise problem


class Agent:
    """Opens, continues and decides incidents. Everything it knows is in the database."""

    def __init__(self, graph, db: AsyncConnectionPool):
        self._graph, self._db = graph, db
        self.working: set[str] = set()  # incidents this program works on right now

    async def open(self, alert: str) -> str:
        incident = f"inc-{uuid4().hex[:6]}"
        await self._query(
            "INSERT INTO incidents (id, alert, status) VALUES (%s, %s, 'investigating')",
            (incident, alert),
        )
        return incident

    async def investigate(self, incident: str) -> dict:
        """Starts, or continues after the last finished step."""
        with self._alone(incident):
            return await self._investigate(incident)

    async def _investigate(self, incident: str) -> dict:
        saved = await self._graph.aget_state(_config(incident))
        if saved.interrupts or (saved.values and not saved.next):
            return saved.values  # waiting for a person, or finished
        if saved.values:
            return await self._run(incident, None)
        return await self._run(incident, start(incident, (await self._row(incident))["alert"]))

    async def decide(self, incident: str, decision: str, change_id: str) -> dict:
        with self._alone(incident):
            await self.check_waiting(incident, change_id)
            return await self._run(
                incident, Command(resume={"decision": decision, "change_id": change_id})
            )

    async def check_waiting(self, incident: str, change_id: str) -> None:
        await self._row(incident)
        saved = await self._graph.aget_state(_config(incident))
        if not saved.interrupts:
            raise RunProblem(f"{incident} is not waiting for an approval")
        waiting = saved.interrupts[0].value["change_id"]
        if change_id != waiting:
            raise RunProblem(f"this is not the change that is waiting, that one is {waiting}")

    async def recent(self) -> list[dict]:
        return await self._query("SELECT * FROM incidents ORDER BY opened_at DESC LIMIT 50")

    async def state(self, incident: str) -> dict:
        row = await self._row(incident)
        return row | (await self._graph.aget_state(_config(incident))).values

    async def forget(self, incident: str) -> None:
        """Remove an incident and all its steps. Used by the live tests to clean up."""
        with self._alone(incident):
            await self._graph.checkpointer.adelete_thread(incident)
            await self._query("DELETE FROM incidents WHERE id = %s", (incident,))

    @contextmanager
    def _alone(self, incident: str) -> Iterator[None]:
        """Against a double click. The lock in _run is for a second program."""
        if incident in self.working:
            raise RunProblem(f"{incident} is already being worked on")
        self.working.add(incident)
        try:
            yield
        finally:
            self.working.discard(incident)

    async def _row(self, incident: str) -> dict:
        rows = await self._query("SELECT * FROM incidents WHERE id = %s", (incident,))
        if not rows:
            raise RunProblem(f"there is no incident {incident}")
        return rows[0]

    async def _query(self, sql: str, values: tuple = ()) -> list[dict]:
        async with self._db.connection() as db:
            found = await db.execute(sql, values)
            return await found.fetchall() if found.description else []

    async def _run(self, incident: str, what) -> dict:
        """Only one program at a time may work on an incident."""
        # The lock belongs to this connection. If the program dies, Postgres frees it.
        async with self._db.connection() as db:
            lock = await db.execute(
                "SELECT pg_try_advisory_lock(hashtext(%s)) AS free", (incident,)
            )
            if not (await lock.fetchone())["free"]:
                raise RunProblem(f"another program is working on {incident} right now")
            try:
                await self._graph.ainvoke(what, _config(incident))
            finally:
                state = (await self._graph.aget_state(_config(incident))).values
                await db.execute(
                    "UPDATE incidents SET status = %s WHERE id = %s",
                    (state.get("status", "investigating"), incident),
                )
                await db.execute("SELECT pg_advisory_unlock(hashtext(%s))", (incident,))
        return state


@asynccontextmanager
async def agent(model: BaseChatModel) -> AsyncIterator[Agent]:
    settings = DbSettings()
    # Several connections: the dashboard reads while the agent saves.
    pool = AsyncConnectionPool(
        kwargs={
            "host": settings.host,
            "port": settings.port,
            "dbname": "oncall",
            "user": "oncall",
            "password": settings.password,
            "connect_timeout": 3,
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
        min_size=1,
        max_size=5,
        open=False,
    )
    try:
        await pool.open(wait=True, timeout=5)
    except PoolTimeout as error:
        await pool.close()
        raise RunProblem("the agent's database is not running: scripts/agent-db-up.sh") from error
    async with pool, mcp_tools() as (tools, call_tool):
        async with pool.connection() as db:
            await db.execute(
                """
            CREATE TABLE IF NOT EXISTS incidents (
                id text PRIMARY KEY,
                alert text NOT NULL,
                status text NOT NULL,
                opened_at timestamptz NOT NULL DEFAULT now()
            )"""
            )
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        fixes = FixRunner(connect("fixer"))
        yield Agent(build_graph(model, call_tool, tools, fixes, wait_until_healthy, saver), pool)


def _config(incident: str) -> dict:
    return {"configurable": {"thread_id": incident}, "recursion_limit": 100}
