"""Exercise the installed SDK and SQL provider with a controllable service clock."""

import asyncio
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from toolframe_sdk import RuntimeContext, call_context, validate
from toolframe_sql_sqlite.plugin import ADMIN_SERVICE, SQL_SERVICE, SqliteProvider

from toolframe_scheduler.plugin import SERVICE_NAME, plugin, service
from toolframe_scheduler.service import Scheduler


@contextmanager
def admitted(owner="reports", **overrides):
    with call_context.set(
        {
            "application_id": "app",
            "owner": owner,
            "owner_generation": "active",
            "scope_catalog": {
                "reports.run": {"category": "business", "owner": "reports"},
                "foreign.write": {"category": "business", "owner": "foreign"},
            },
            "root_id": uuid.uuid4().hex,
            "deadline": time.time() + 60,
            **overrides,
        }
    ):
        yield


class Storage:
    """Preserve the admitted root while assigning SQL to the immediate caller."""

    def __init__(self, provider, definition=plugin):
        self.provider = provider
        self.definition = definition
        self.generation = uuid.uuid4().hex
        self.calls = []

    async def initialize(self):
        with admitted(self.definition.id, management=True):
            await self.provider.invoke(
                ADMIN_SERVICE,
                "ensure_store",
                {
                    "owner": self.definition.id,
                    "schema": self.definition.store.model_dump(),
                },
            )

    async def request(self, operation, params, *, timeout=None):
        assert operation == "service.call" and params["alias"] == "sql"
        await asyncio.sleep(0)
        self.calls.append(params["method"])
        info = {
            **call_context.get(),
            "owner": self.definition.id,
            "owner_generation": self.generation,
        }
        with call_context.set(info):
            return await self.provider.invoke(
                SQL_SERVICE, params["method"], params["params"]
            )

    def context(self):
        return RuntimeContext(
            self, plugin_id=self.definition.id, generation=self.generation
        )


@pytest.fixture
def clock():
    return SimpleNamespace(now=1_800_000_000.25)


@pytest.fixture
async def open_store(tmp_path):
    instances = []

    async def start():
        db = SqliteProvider(
            RuntimeContext(
                None,
                plugin_id="sql-sqlite",
                generation=uuid.uuid4().hex,
                state_directory=tmp_path,
            )
        )
        await db.activate()
        instances.append(db)
        await Storage(db).initialize()
        return db

    yield start
    for db in instances:
        if not db.closed:
            await db.dispose()


@pytest.fixture
async def store(open_store):
    return await open_store()


@pytest.fixture
def make_scheduler(clock):
    def new(db):
        return Scheduler(Storage(db).context(), clock=lambda: clock.now)

    return new


@pytest.fixture
def scheduler(store, make_scheduler):
    return make_scheduler(store)


@pytest.fixture
def call(scheduler):
    async def invoke(method, *, target=scheduler, identity=None, **params):
        with admitted(**(identity or {})):
            result = await target.invoke(SERVICE_NAME, method, params)
            validate(service.methods[method].output_schema, result)
            return result

    return invoke
