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
        self.keys = ["report"]
        if self.context.config.get("jobs_enabled"):
            self.keys.extend(("queued", "safe"))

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
                for key in self.keys:
                    await self.context.call(
                        "schedules",
                        "register",
                        {
                            "key": key,
                            "interval_seconds": 10800,
                            "delivery": "direct" if key == "report" else "jobs",
                            "misfire": "latest",
                            "write_scope": WRITE,
                        },
                    )
                self.registered = True
            for key in self.keys:
                event = await self.context.call("schedules", "claim", {"key": key})
                if event and key == "report":
                    await self._direct(event)
                elif event:
                    await self._enqueue(event)
            if self.context.config.get("jobs_enabled"):
                await self._work_one()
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

    async def _enqueue(self, event):
        # A recovered claim has a new token. Keep it out of the Jobs input.
        safe = event["key"] == "safe"
        finish = {"event_id": event["id"], "token": event["token"]}
        try:
            job = await self.context.call(
                "jobs",
                "enqueue",
                {
                    "logical_key": event["id"],
                    "handler": "render_report",
                    "payload": {"scheduled_at": event["scheduled_at"]},
                    "retry_policy": "safe" if safe else "never",
                    "max_retries": 1 if safe else 0,
                    "retry_delay": 0.2,
                },
            )
        except PluginError as error:
            if error.code not in ("jobs_idempotency_conflict", "jobs_validation"):
                raise
            finish.update(status="failed", detail=error.code)
        else:
            finish.update(status="enqueued", job_id=job["id"])
        await self.context.call("schedules", "finish", finish)

    async def _work_one(self):
        job = await self.context.call(
            "jobs",
            "claim",
            {
                "handlers": ["render_report"],
                "worker_id": self.context.generation,
            },
        )
        if not job:
            return
        fence = {"job_id": job["id"], "attempt_token": job["attempt_token"]}
        if self.context.config.get("fail_first") and job["attempts"] == 1:
            await self.context.call(
                "jobs",
                "fail",
                {
                    **fence,
                    "error": "Demonstration failure on the first attempt.",
                },
            )
            return
        report = render_report(job["payload"]["scheduled_at"])
        await self.context.call("jobs", "complete", {**fence, "result": report})

    async def invoke(self, service, method, params):
        if service != NAME or method not in plugin.services[NAME].methods:
            raise PluginError("method_not_found", "Unknown report method.")
        spec = plugin.services[NAME].methods[method]
        if not spec.read_only:
            info = self.context.call_info
            actor = Principal.model_validate(
                info.get("principal") or {"kind": "anonymous"}
            )
            # Keep the entrance safe with any scheduling provider. Public mode
            # grants all_business even to signed-in readers.
            if actor.kind in ("public", "anonymous") or (
                not actor.unrestricted and WRITE not in actor.scopes
            ):
                raise PluginError("forbidden", "Report write permission required.")
        if method == "job" and self.context.config.get("jobs_enabled"):
            return await self.context.call(
                "jobs", "get_owned", {"job_id": params["job_id"]}
            )
        if params.get("key") not in self.keys:
            raise PluginError("report_unavailable", "Enable Jobs for queued reports.")
        return await self.context.call("schedules", method, {"key": params["key"]})
