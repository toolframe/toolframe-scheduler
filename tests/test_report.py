import asyncio
import time
import uuid

import pytest
from conftest import admitted
from toolframe_scheduled_report.plugin import NAME, WRITE, plugin
from toolframe_scheduled_report.service import Reports
from toolframe_sdk import PluginError, RuntimeContext, call_context


class Peer:
    def __init__(self, call):
        self.call = call
        self.roots = set()
        self.registered = asyncio.Event()
        self.requests = []

    async def request(self, operation, params, *, timeout=None):
        if operation == "task.begin":
            assert params["timeout"] == 10
            root_id = uuid.uuid4().hex
            self.roots.add(root_id)
            return {"root_id": root_id, "deadline": time.time() + 10}
        if operation == "task.end":
            self.roots.remove(params["root_id"])
            return {}
        assert operation == "service.call"
        assert params["alias"] == "schedules"
        info = call_context.get()
        self.requests.append(params["method"])
        result = await self.call(
            params["method"],
            identity={
                "owner": plugin.id,
                "principal": info.get("principal"),
                "scope_catalog": {WRITE: {"category": "business", "owner": plugin.id}},
            },
            **params["params"],
        )
        if params["method"] == "register":
            self.registered.set()
        return result


@pytest.fixture
async def reports(call):
    consumer = Reports(
        RuntimeContext(Peer(call), plugin_id=plugin.id, generation="one")
    )
    yield consumer
    await consumer.dispose()


async def test_admission_timer_and_quiescence(reports):
    peer = reports.context.peer
    await reports.activate()
    await reports.activate()
    await asyncio.sleep(0.01)
    assert peer.requests == []
    await reports.resume()
    await asyncio.wait_for(peer.registered.wait(), timeout=2)
    await reports.quiesce()
    await reports.task
    assert not peer.roots and reports.timer is None
    assert peer.requests == ["register", "claim"]
    await reports.resume()
    await asyncio.sleep(0.01)
    await reports.dispose()
    assert not peer.roots and not reports.context.tasks and reports.timer is None
    assert peer.requests == ["register", "claim", "claim"]


async def test_owner_task_runs_three_hour_report_and_records_failure(
    reports, clock, monkeypatch
):
    with admitted():
        await reports._poll()
        clock.now += 10800
        await reports._poll()
        events = (await reports.invoke(NAME, "history", {"key": "report"}))["events"]
        assert events[0]["status"] == "succeeded"
        assert events[0]["detail"].startswith("Report for ")
        assert events[0]["source"] == plugin.id

        def fail(_):
            raise ValueError

        monkeypatch.setattr("toolframe_scheduled_report.service.render_report", fail)
        clock.now += 10800
        await reports._poll()
        await reports._poll()
        events = (await reports.invoke(NAME, "history", {"key": "report"}))["events"]
        assert [event["status"] for event in events] == ["failed", "succeeded"]


async def test_only_scoped_business_methods_and_no_anonymous_writes(reports):
    assert plugin.requires["schedules"].service == "scheduler.schedules"
    assert plugin.requires["schedules"].version == 1
    for name, method in plugin.services[NAME].methods.items():
        assert method.audience == "business" and not method.public_api
        if method.read_only:
            continue
        assert method.required_scopes == (WRITE,)
        for actor in (
            {"kind": "public", "all_business": True},
            {"kind": "anonymous", "all_business": True},
            {"kind": "password", "scopes": ["scheduled-report.read"]},
        ):
            with admitted(principal=actor), pytest.raises(PluginError) as raised:
                await reports.invoke(NAME, name, {"key": "report"})
            assert raised.value.code == "forbidden"
    with admitted(principal={"kind": "operator"}), pytest.raises(PluginError):
        await reports.invoke(NAME, "claim", {"key": "report"})
