"""Poll only from finite, Core-admitted owner tasks."""

import asyncio
from datetime import UTC, datetime

from toolframe_sdk import Plugin, PluginError, Principal

from .plugin import NAME, WRITE, plugin


def render_report(scheduled_at):
    return f"Report for {datetime.fromtimestamp(scheduled_at, UTC).isoformat()}"


class Reports(Plugin):
    def __init__(self, context):
        super().__init__(context)
        self.running = False
        self.timer = None
        self.task = None
        self.registered = False

    async def activate(self):
        self.running = True
        self._arm(0)

    def _arm(self, delay):
        if self.running and self.timer is None and self.task is None:
            self.timer = asyncio.get_running_loop().call_later(delay, self._start)

    def _start(self):
        self.timer = None
        if self.running:
            self.task = self.context.task(self._poll, name="reports.poll", timeout=10)
            self.task.add_done_callback(self._done)

    def _done(self, task):
        self.task = None
        self._arm(0.5)

    async def quiesce(self):
        self.running = False
        if self.timer:
            self.timer.cancel()
            self.timer = None
        await super().quiesce()

    async def resume(self):
        await super().resume()
        await self.activate()

    async def dispose(self):
        await self.quiesce()
        await super().dispose()

    async def _poll(self):
        try:
            if not self.registered:
                await self.context.call(
                    "schedules",
                    "register",
                    {
                        "key": "report",
                        "interval_seconds": 10800,
                        "misfire": "latest",
                        "write_scope": WRITE,
                    },
                )
                self.registered = True
            event = await self.context.call("schedules", "claim", {"key": "report"})
            if event:
                await self._direct(event)
        except (PluginError, TimeoutError) as error:
            # Leave an uncertain lease for the provider's delivery policy.
            self.log.warning(
                "Report poll interrupted (%s)", getattr(error, "code", "timeout")
            )

    async def _direct(self, event):
        result = {"event_id": event["id"], "token": event["token"]}
        try:
            result.update(
                status="succeeded", detail=render_report(event["scheduled_at"])
            )
        except ValueError, OSError, OverflowError:
            result.update(status="failed", detail="Report time is invalid.")
        await self.context.call("schedules", "finish", result)

    async def invoke(self, service, method, params):
        if service != NAME or method not in plugin.services[NAME].methods:
            raise PluginError("method_not_found", "Unknown report method.")
        spec = plugin.services[NAME].methods[method]
        if not spec.read_only:
            info = self.context.call_info
            actor = Principal.model_validate(
                info.get("principal") or {"kind": "anonymous"}
            )
            if actor.kind in ("public", "anonymous") or not actor.allows(
                spec.required_scopes, info.get("scope_catalog", {})
            ):
                raise PluginError("forbidden", "Report write permission required.")
        return await self.context.call("schedules", method, {"key": params["key"]})
