import asyncio
import time
import uuid

import pytest
from conftest import admitted
from jsonschema import Draft202012Validator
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


class JobsPeer(Peer):
    """Exercise handoff to the released queue under the report owner's identity."""

    def __init__(self, call, jobs):
        super().__init__(call)
        self.jobs = jobs
        self.lost_ack = False
        self.enqueues = []

    async def request(self, operation, params, *, timeout=None):
        if params.get("alias") != "jobs":
            return await super().request(operation, params, timeout=timeout)
        assert operation == "service.call"
        with admitted(owner=plugin.id):
            result = await self.jobs.invoke(
                "jobs.queue", params["method"], params["params"]
            )
            if params["method"] == "enqueue":
                self.enqueues.append((params["params"], result["id"]))
                if self.lost_ack:
                    self.lost_ack = False
                    raise PluginError("response_lost", "Queue reply lost after commit")
            return result


@pytest.fixture
async def queued(call, store):
    from conftest import Storage
    from toolframe_jobs.plugin import plugin as queue
    from toolframe_jobs.service import Jobs

    sql = Storage(store, queue)
    await sql.initialize()
    consumer = Reports(
        RuntimeContext(
            JobsPeer(call, Jobs(sql.context())),
            plugin_id=plugin.id,
            generation="two",
            config={"jobs_enabled": True},
        )
    )
    with admitted():
        await consumer._poll()
        yield consumer
    await consumer.dispose()


async def manual(consumer, key):
    with admitted(principal={"kind": "password", "scopes": [WRITE]}):
        return await consumer.invoke(NAME, "trigger", {"key": key})


async def test_lost_enqueue_reply_recovers_one_retained_job(queued, clock):
    assert plugin.requires["jobs"].optional
    peer = queued.context.peer
    peer.lost_ack = True
    pending = await manual(queued, "queued")
    await queued._poll()
    assert len(peer.enqueues) == 1
    first = peer.enqueues[0]
    assert first[0]["logical_key"] == pending["id"]
    clock.now += 31
    await queued._poll()
    assert peer.enqueues == [first, first]
    events = (await queued.invoke(NAME, "history", {"key": "queued"}))["events"]
    assert len(events) == 1 and events[0]["job_id"] == first[1]
    job = await queued.invoke(NAME, "job", {"job_id": first[1]})
    assert job["source"] == plugin.id and job["status"] == "succeeded"
    assert job["attempts"] == 1 and "attempt_token" not in job
    with admitted(owner=plugin.id):
        owned = await peer.jobs.invoke("jobs.queue", "list_owned", {})
    assert owned["count"] == 1


@pytest.mark.parametrize(
    "key,policy,status,attempts",
    [("queued", "never", "failed", 1), ("safe", "safe", "succeeded", 2)],
)
async def test_jobs_controls_retries_not_schedule_recovery(
    queued, key, policy, status, attempts
):
    queued.context.config["fail_first"] = True
    pending = await manual(queued, key)
    await queued._poll()
    history = await queued.invoke(NAME, "history", {"key": key})
    (event,) = history["events"]
    assert event["id"] == pending["id"] and event["status"] == "enqueued"
    await asyncio.sleep(0.25)
    await queued._poll()
    job = await queued.invoke(NAME, "job", {"job_id": event["job_id"]})
    assert job["status"] == status and job["attempts"] == attempts
    assert job["logical_key"] == event["id"] and job["retry_policy"] == policy
    assert await queued.invoke(NAME, "history", {"key": key}) == history


def test_job_lookup_requires_the_exact_hex_identifier():
    validator = Draft202012Validator(plugin.services[NAME].methods["job"].input_schema)
    assert validator.is_valid({"job_id": "b" * 32})
    assert not validator.is_valid({"job_id": "b" * 32 + "\n"})
    assert not validator.is_valid({"job_id": "b" * 31 + "\n"})


@pytest.mark.parametrize(
    "actor",
    [
        {"kind": "password", "scopes": ["scheduled-report.read"], "all_business": True},
        {"kind": "user", "all_business": True},
        {"kind": "anonymous", "scopes": [WRITE], "all_business": True},
    ],
)
async def test_report_denies_implicit_grants_before_contacting_any_provider(
    reports, actor
):
    catalog = {WRITE: {"category": "business", "owner": plugin.id}}
    with admitted(principal=actor, scope_catalog=catalog):
        for method in ("trigger", "pause", "resume"):
            with pytest.raises(PluginError) as raised:
                await reports.invoke(
                    NAME, method, {"key": "report", "principal": {"kind": "operator"}}
                )
            assert raised.value.code == "forbidden"
    assert reports.context.peer.requests == []


@pytest.mark.parametrize(
    "actor",
    [
        {"kind": "local"},
        {"kind": "operator"},
        {"kind": "password", "scopes": [WRITE], "all_business": True},
    ],
)
async def test_report_accepts_explicit_writes_and_local_authority(reports, actor):
    with admitted():
        await reports._poll()
    with admitted(principal=actor):
        event = await reports.invoke(NAME, "trigger", {"key": "report"})
        assert event["kind"] == "manual" and event["source"] == plugin.id
