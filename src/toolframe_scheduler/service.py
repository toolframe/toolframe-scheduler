"""Owner-scoped scheduling through Toolframe's managed SQLite service."""

import json
import math
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass

from jsonschema import Draft202012Validator
from toolframe_sdk import Plugin, PluginError, Principal, SqlClient

from .plugin import SERVICE_NAME, service
from .timing import Timing, invalid

_INPUTS = {
    name: Draft202012Validator(method.input_schema)
    for name, method in service.methods.items()
}
_SCOPE = "application_id = ? AND source = ? AND key = ?"


def _identity(info: dict) -> tuple[str, str]:
    app, source = info.get("application_id"), info.get("owner")
    if not (
        isinstance(app, str)
        and app
        and isinstance(source, str)
        and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", source)
        and info.get("owner_generation")
        and info.get("root_id")
    ):
        raise PluginError("scheduler_identity_missing", "Core call identity required.")
    deadline = info.get("deadline", 0)
    if not math.isfinite(deadline) or deadline <= time.time():
        raise PluginError("deadline_exceeded", "The call deadline has expired.")
    return app, source


def _schedule(row: dict) -> dict:
    return {
        "key": row["key"],
        "source": row["source"],
        **json.loads(row["timing"]),
        "delivery": row["delivery"],
        "write_scope": row["write_scope"],
        "paused": bool(row["paused"]),
        "next_at": None if row["paused"] else row["next_at"],
    }


def _event(row: dict, *, now: float | None = None, claimed: bool = False) -> dict:
    result = dict(row)
    del result["application_id"]
    if not claimed:
        del result["token"]
    if (
        now is not None
        and result["status"] == "claimed"
        and result["lease_until"] <= now
    ):
        result["status"] = "unknown" if row["delivery"] == "direct" else "pending"
        result["lease_until"] = None
    return result


@dataclass(frozen=True)
class _Owner:
    """A single admitted call. Never share ownership between concurrent roots."""

    app: str
    source: str
    sql: SqlClient
    clock: Callable[[], float]

    actor: Principal | None
    catalog: dict

    def authorize(self, write_scope=None):
        if write_scope is not None:
            entry = self.catalog.get(write_scope, {})
            if entry.get("owner") != self.source or entry.get("category") != "business":
                raise invalid("Choose a business scope declared by the calling plugin.")
        if self.actor is None or self.actor.unrestricted:
            return
        # Public mode also sets all_business on signed-in read-only callers.
        if (
            self.actor.kind in ("anonymous", "public")
            or not write_scope
            or write_scope not in self.actor.scopes
        ):
            raise PluginError("forbidden", "Schedule writes require authorization.")

    def scope(self, key):
        return self.app, self.source, key

    async def _read(self, db, key):
        rows = await db.query(
            f"SELECT * FROM schedules WHERE {_SCOPE}", self.scope(key)
        )
        if not rows:
            raise PluginError("scheduler_not_found", "No such owned schedule.")
        return rows[0]

    async def register(self, key, delivery="direct", write_scope=None, **parameters):
        self.authorize(write_scope)
        timing = Timing(**parameters)
        first = timing.first(self.clock())
        encoded = json.dumps(asdict(timing), sort_keys=True)
        async with self.sql.transaction() as tx:
            await tx.execute(
                "INSERT INTO schedules (application_id, source, key, timing, delivery, write_scope, next_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (application_id, source, key) DO NOTHING",
                (*self.scope(key), encoded, delivery, write_scope, first),
            )
            row = await self._read(tx, key)
            if (
                row["timing"] != encoded
                or row["delivery"] != delivery
                or row["write_scope"] != write_scope
            ):
                raise PluginError(
                    "scheduler_conflict", "This key already has a different definition."
                )
            return _schedule(row)

    async def get(self, key):
        return _schedule(await self._read(self.sql, key))

    async def pause(self, key):
        async with self.sql.transaction() as tx:
            row = await self._read(tx, key)
            self.authorize(row["write_scope"])
            await tx.execute(
                f"UPDATE schedules SET paused = 1 WHERE {_SCOPE}", self.scope(key)
            )
            return _schedule({**row, "paused": 1})

    async def resume(self, key):
        async with self.sql.transaction() as tx:
            row = await self._read(tx, key)
            self.authorize(row["write_scope"])
            if row["paused"]:
                timing = Timing(**json.loads(row["timing"]))
                _, future = timing.due(row["next_at"], self.clock())
                await tx.execute(
                    f"UPDATE schedules SET paused = 0, next_at = ? WHERE {_SCOPE}",
                    (future, *self.scope(key)),
                )
                row.update(paused=0, next_at=future)
            return _schedule(row)

    async def _insert(self, tx, row, kind, slots, now):
        values = [
            (
                uuid.uuid4().hex,
                *self.scope(row["key"]),
                kind,
                row["delivery"],
                slot,
                now,
            )
            for slot in slots
        ]
        placeholders = ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?)"] * len(values))
        await tx.execute(
            "INSERT INTO events (id, application_id, source, key, kind, delivery, "
            "scheduled_at, triggered_at) VALUES " + placeholders,
            [item for group in values for item in group],
        )
        return values[0][0]

    async def trigger(self, key):
        async with self.sql.transaction() as tx:
            row = await self._read(tx, key)
            self.authorize(row["write_scope"])
            now = self.clock()
            event_id = await self._insert(tx, row, "manual", [now], now)
            events = await tx.query(
                f"SELECT * FROM events WHERE {_SCOPE} AND id = ?",
                (*self.scope(key), event_id),
            )
            return _event(events[0])

    async def _has_work(self, key):
        # Idle polls avoid a write transaction and its durable commit receipt.
        now = self.clock()
        rows = await self.sql.query(
            "SELECT (paused = 0 AND next_at <= ?) OR EXISTS "
            f"(SELECT 1 FROM events WHERE {_SCOPE} AND status IN ('pending','claimed') "
            "AND (status = 'pending' OR lease_until <= ?)) AS ready "
            f"FROM schedules WHERE {_SCOPE}",
            (now, *self.scope(key), now, *self.scope(key)),
        )
        if not rows:
            raise PluginError("scheduler_not_found", "No such owned schedule.")
        return rows[0]["ready"]

    async def claim(self, key, lease_seconds=30):
        self.authorize()
        if not await self._has_work(key):
            return None
        scope = self.scope(key)
        async with self.sql.transaction() as tx:
            # Re-read under SQLite's immediate writer lock. Advancement, event
            # creation and leasing either all persist or all roll back.
            row = await self._read(tx, key)
            now = self.clock()
            if not row["paused"] and row["next_at"] <= now:
                timing = Timing(**json.loads(row["timing"]))
                slots, future = timing.due(row["next_at"], now)
                if slots:
                    await self._insert(tx, row, "scheduled", slots, now)
                await tx.execute(
                    f"UPDATE schedules SET next_at = ? WHERE {_SCOPE}", (future, *scope)
                )
            await tx.execute(
                "UPDATE events SET token = NULL, lease_until = NULL, "
                "status = CASE delivery WHEN 'jobs' THEN 'pending' ELSE 'unknown' END "
                f"WHERE {_SCOPE} AND status = 'claimed' AND lease_until <= ?",
                (*scope, now),
            )
            result = await tx.execute_returning(
                "UPDATE events SET status = 'claimed', token = ?, lease_until = ? "
                f"WHERE id = (SELECT id FROM events WHERE {_SCOPE} AND status = 'pending' "
                "ORDER BY scheduled_at, rowid LIMIT 1) RETURNING *",
                (uuid.uuid4().hex, self.clock() + lease_seconds, *scope),
            )
            if result["rows"]:
                return _event(result["rows"][0], claimed=True)
            return None

    async def finish(self, event_id, token, status, job_id=None, detail=None):
        self.authorize()
        async with self.sql.transaction() as tx:
            result = await tx.execute_returning(
                "UPDATE events SET status = ?, job_id = ?, detail = ?, token = NULL, "
                "lease_until = NULL WHERE application_id = ? AND source = ? AND id = ? "
                "AND status = 'claimed' AND token = ? AND lease_until > ? "
                "AND (? = 'failed' OR delivery = ?) RETURNING *",
                (
                    status,
                    job_id,
                    detail,
                    self.app,
                    self.source,
                    event_id,
                    token,
                    self.clock(),
                    status,
                    "jobs" if status == "enqueued" else "direct",
                ),
            )
            if not result["rows"]:
                raise PluginError(
                    "scheduler_stale_claim", "No matching live claim for this outcome."
                )
            return _event(result["rows"][0])

    async def history(self, key, limit=50):
        await self._read(self.sql, key)
        rows = await self.sql.query(
            f"SELECT * FROM events WHERE {_SCOPE} ORDER BY triggered_at DESC, rowid DESC LIMIT ?",
            (*self.scope(key), limit),
        )
        now = self.clock()
        return {"events": [_event(row, now=now) for row in rows]}


class Scheduler(Plugin):
    def __init__(self, context, *, clock=time.time):
        super().__init__(context)
        self.clock = clock

    async def invoke(self, service: str, method: str, params: dict):
        if service != SERVICE_NAME or method not in _INPUTS:
            raise PluginError("method_not_found", "Unknown schedule method.")
        info = self.context.call_info
        app, source = _identity(info)
        if not _INPUTS[method].is_valid(params):
            raise invalid("Arguments do not match the method schema.")
        # JSON Schema also accepts integer-valued floats such as 2.0.
        params = {k: int(v) if isinstance(v, float) else v for k, v in params.items()}
        actor = info.get("principal")
        owner = _Owner(
            app,
            source,
            self.context.sql(),
            self.clock,
            Principal.model_validate(actor) if actor is not None else None,
            info.get("scope_catalog", {}),
        )
        return await getattr(owner, method)(**params)
