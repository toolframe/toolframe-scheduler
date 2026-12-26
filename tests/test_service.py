import asyncio
from datetime import datetime

import pytest
from toolframe_sdk import PluginError

from toolframe_scheduler.plugin import SERVICE_NAME, plugin, service


def test_definition_has_only_managed_sql_and_internal_methods():
    assert plugin.id == "scheduler" and plugin.kind == "business"
    assert list(plugin.requires) == ["sql"]
    assert plugin.requires["sql"].service == "toolframe.sql"
    assert SERVICE_NAME == "scheduler.schedules" and service.version == 1
    assert all(
        m.audience == "internal" and not m.public_api for m in service.methods.values()
    )
    assert {k for k, m in service.methods.items() if m.read_only} == {"get", "history"}


@pytest.mark.parametrize(
    "policy,expected", [("skip", []), ("latest", [3]), ("catch_up", [2, 3])]
)
async def test_repeated_restart_and_three_missed_periods(
    call, clock, store, make_scheduler, open_store, policy, expected
):
    start = clock.now
    config = {
        "key": "report",
        "interval_seconds": 10800,
        "misfire": policy,
        "catch_up_limit": 2,
    }
    initial = await call("register", **config)
    clock.now += 3 * 10800 + 90
    await store.dispose()
    store = await open_store()
    worker = make_scheduler(store)
    assert await call("register", target=worker, **config) == initial
    events = []
    while event := await call("claim", target=worker, key="report"):
        events.append(event)
    assert [event["scheduled_at"] for event in events] == [
        start + i * 10800 for i in expected
    ]
    assert all(event["triggered_at"] == clock.now for event in events)
    assert (await call("get", target=worker, key="report"))["next_at"] == start + 43200
    for _ in range(2):
        await store.dispose()
        store = await open_store()
        worker = make_scheduler(store)
        registered = await call("register", target=worker, **config)
        assert registered["next_at"] == start + 43200
        assert await call("claim", target=worker, key="report") is None
        history = await call("history", target=worker, key="report")
        assert [e["id"] for e in history["events"]] == [
            e["id"] for e in reversed(events)
        ]


async def test_pause_resume_and_manual_events_share_the_original_grid(call, clock):
    start = clock.now
    config = {"key": "mail", "interval_seconds": 10800, "misfire": "latest"}
    await call("register", **config)
    paused = await call("pause", key="mail")
    assert paused["paused"] and paused["next_at"] is None
    clock.now += 4 * 10800 + 60
    assert await call("register", **config) == paused
    assert await call("claim", key="mail") is None
    manual = await call("trigger", key="mail")
    assert manual["kind"] == "manual" and manual["status"] == "pending"
    assert (await call("claim", key="mail"))["id"] == manual["id"]
    active = await call("resume", key="mail")
    assert active["next_at"] == start + 5 * 10800
    assert not active["paused"]
    await call("trigger", key="mail")
    assert await call("get", key="mail") == active
    clock.now += 10800
    assert await call("resume", key="mail") == active


async def test_cron_gap_and_persisted_zone(
    call, clock, store, open_store, make_scheduler
):
    clock.now = datetime.fromisoformat("2026-03-07T07:29:59Z").timestamp()
    schedule = await call(
        "register", key="sync", cron="30 2 * * *", timezone="America/New_York"
    )
    assert schedule["next_at"] == clock.now + 1
    clock.now += 1.5
    assert (await call("claim", key="sync"))["scheduled_at"] == clock.now - 0.5
    await store.dispose()
    worker = make_scheduler(await open_store())
    schedule = await call("get", key="sync", target=worker)
    assert schedule["timezone"] == "America/New_York"
    assert (
        schedule["next_at"] == datetime.fromisoformat("2026-03-09T06:30Z").timestamp()
    )


async def test_competing_workers_and_quiet_idle_polls(
    call, clock, store, make_scheduler
):
    workers = [make_scheduler(store) for _ in range(8)]
    schedules = await asyncio.gather(
        *(call("register", key="test", interval_seconds=5, target=w) for w in workers)
    )
    assert all(s == schedules[0] for s in schedules)
    worker = make_scheduler(store)
    assert await call("claim", key="test", target=worker) is None
    assert worker.context.peer.calls == ["query"]
    clock.now += 5.25
    attempts = await asyncio.gather(
        *(call("claim", key="test", target=w) for w in workers)
    )
    assert sum(event is not None for event in attempts) == 1
    assert len((await call("history", key="test"))["events"]) == 1
    assert (await call("get", key="test"))["next_at"] == schedules[0]["next_at"] + 5


async def test_rollback_restores_slot_and_does_not_leave_a_lease(
    call, clock, scheduler, monkeypatch
):
    initial = await call("register", key="test", interval_seconds=10)
    clock.now += 10
    peer = scheduler.context.peer
    send = peer.request

    async def fail_after_insert(operation, params, **kwargs):
        if params["method"] == "execute_returning":
            raise RuntimeError("disconnect")
        return await send(operation, params, **kwargs)

    monkeypatch.setattr(peer, "request", fail_after_insert)
    with pytest.raises(RuntimeError, match="disconnect"):
        await call("claim", key="test")
    assert await call("get", key="test") == initial
    assert (await call("history", key="test"))["events"] == []
    monkeypatch.setattr(peer, "request", send)
    assert (await call("claim", key="test"))["scheduled_at"] == clock.now


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "unknown"])
async def test_direct_outcomes_do_not_replay(call, clock, outcome):
    await call("register", key="single", interval_seconds=10800)
    await call("trigger", key="single")
    event = await call("claim", key="single", lease_seconds=2)
    args = {"event_id": event["id"], "token": event["token"]}
    if outcome != "unknown":
        result = await call("finish", **args, status=outcome, detail="checked")
        assert result["detail"] == "checked"
    clock.now += 2
    with pytest.raises(PluginError) as raised:
        await call("finish", **args, status="succeeded")
    assert raised.value.code == "scheduler_stale_claim"
    history = (await call("history", key="single"))["events"]
    assert history[0]["status"] == outcome and "token" not in history[0]
    assert await call("claim", key="single") is None
    assert (await call("history", key="single"))["events"] == history


async def test_unknown_enqueue_reclaims_same_id_and_fences_old_token(call, clock):
    await call("register", key="queue", delivery="jobs", interval_seconds=3600)
    await call("trigger", key="queue")
    old = await call("claim", key="queue")
    assert await call("claim", key="queue") is None
    clock.now += 30
    assert (await call("history", key="queue"))["events"][0]["status"] == "pending"
    new = await call("claim", key="queue")
    assert old["id"] == new["id"] and old["token"] != new["token"]
    args = {"event_id": new["id"], "status": "enqueued", "job_id": "abef"}
    with pytest.raises(PluginError) as raised:
        await call("finish", token=old["token"], **args)
    assert raised.value.code == "scheduler_stale_claim"
    with pytest.raises(PluginError):
        await call("finish", token=new["token"], event_id=new["id"], status="succeeded")
    result = await call("finish", token=new["token"], **args)
    assert result["job_id"] == "abef" and result["status"] == "enqueued"
    assert "token" not in result and result["lease_until"] is None
    clock.now += 45
    assert await call("claim", key="queue") is None


async def test_owner_app_and_visitor_fences(call):
    await call(
        "register", key="private", interval_seconds=60, write_scope="reports.run"
    )
    for actor in (
        {"kind": "password", "scopes": ["reports.read"]},
        {"kind": "public", "all_business": True},
        {"kind": "anonymous", "all_business": True},
    ):
        with pytest.raises(PluginError) as raised:
            await call("trigger", key="private", identity={"principal": actor})
        assert raised.value.code == "forbidden"
    actor = {"kind": "password", "scopes": ["reports.run"]}
    await call("trigger", key="private", identity={"principal": actor})
    event = await call("claim", key="private")
    assert event["source"] == "reports"
    with pytest.raises(PluginError) as raised:
        await call("get", key="private", identity={"application_id": "elsewhere"})
    assert raised.value.code == "store_identity_mismatch"
    identity = {"owner": "foreign"}
    for method in ("get", "trigger", "history", "claim", "pause", "resume"):
        with pytest.raises(PluginError) as raised:
            await call(method, key="private", identity=identity)
        assert raised.value.code == "scheduler_not_found"
    await call("register", key="private", interval_seconds=90, identity=identity)
    assert await call("claim", key="private", identity=identity) is None
    with pytest.raises(PluginError) as raised:
        await call(
            "finish",
            identity=identity,
            event_id=event["id"],
            token=event["token"],
            status="failed",
        )
    assert raised.value.code == "scheduler_stale_claim"
    assert (await call("get", key="private"))["interval_seconds"] == 60


async def test_reject_missing_or_stale_identity(call):
    for identity in (
        {"owner": ""},
        {"application_id": None},
        {"owner_generation": None},
        {"root_id": ""},
    ):
        with pytest.raises(PluginError) as raised:
            await call("get", key="x", identity=identity)
        assert raised.value.code == "scheduler_identity_missing"
    with pytest.raises(PluginError) as raised:
        await call("get", key="x", identity={"deadline": 1})
    assert raised.value.code == "deadline_exceeded"


async def test_strict_arguments_and_immutable_registration(call):
    initial = await call("register", key="test", interval_seconds=10)
    for field, value in [
        ("interval_seconds", 20),
        ("delivery", "jobs"),
        ("misfire", "latest"),
    ]:
        args = {"key": "test", "interval_seconds": 10, field: value}
        with pytest.raises(PluginError) as raised:
            await call("register", **args)
        assert raised.value.code == "scheduler_conflict"
    assert await call("register", key="test", interval_seconds=10.0) == initial
    for method, args in [
        ("register", {"key": "bad", "interval_seconds": True}),
        ("register", {"key": "bad", "cron": "*/5 * * * *"}),
        (
            "register",
            {
                "key": "bad",
                "cron": "* * * * *",
                "timezone": "UTC",
                "interval_seconds": 5,
            },
        ),
        ("trigger", {"key": "test", "source": "other"}),
        ("claim", {"key": "test", "lease_seconds": 0}),
        ("finish", {"event_id": "a" * 32, "token": "b" * 32, "status": "enqueued"}),
        ("history", {"key": "test", "limit": 500}),
    ]:
        with pytest.raises(PluginError) as raised:
            await call(method, **args)
        assert raised.value.code == "scheduler_validation"


async def test_permission_is_explicit_immutable_and_owned_by_the_consumer(call):
    await call("register", key="internal", interval_seconds=1)
    visitor = {"principal": {"kind": "password", "scopes": ["reports.run"]}}
    for method in ("pause", "resume", "trigger", "claim"):
        with pytest.raises(PluginError) as raised:
            await call(method, key="internal", identity=visitor)
        assert raised.value.code == "forbidden"
    for scope in ("foreign.write", "reports.not-declared"):
        with pytest.raises(PluginError) as raised:
            await call(
                "register", key="external", interval_seconds=1, write_scope=scope
            )
        assert raised.value.code == "scheduler_validation"
    with pytest.raises(PluginError) as raised:
        await call(
            "register", key="internal", interval_seconds=1, write_scope="reports.run"
        )
    assert raised.value.code == "scheduler_conflict"


async def test_default_one_second_interval_accepts_late_polls(call, clock):
    initial = await call("register", key="fast", interval_seconds=1)
    for i in range(3):
        clock.now = initial["next_at"] + i + 0.43
        claim = await call("claim", key="fast")
        assert claim["scheduled_at"] == initial["next_at"] + i
        assert claim["triggered_at"] == clock.now


async def test_february_weekday_registration_and_catch_up(call, clock):
    def midnight(day):
        return datetime.fromisoformat(f"2026-02-{day:02d}T00:00Z").timestamp()

    clock.now = midnight(1)
    schedule = await call(
        "register",
        key="monday",
        cron="0 0 31 2 1",
        timezone="UTC",
        misfire="catch_up",
        catch_up_limit=2,
    )
    assert schedule["next_at"] == midnight(2)
    clock.now = midnight(16) + 1
    for day in (9, 16):
        claim = await call("claim", key="monday")
        assert claim["scheduled_at"] == midnight(day)
    assert await call("claim", key="monday") is None
    assert (await call("get", key="monday"))["next_at"] == midnight(23)


@pytest.mark.parametrize(
    "method", ["register", "get", "pause", "resume", "trigger", "claim", "history"]
)
async def test_every_key_input_rejects_a_final_newline_before_storage(
    call, scheduler, method
):
    options = {"interval_seconds": 60} if method == "register" else {}
    with pytest.raises(PluginError) as raised:
        await call(method, key="report\n", **options)
    assert raised.value.code == "scheduler_validation"
    assert scheduler.context.peer.calls == []


@pytest.mark.parametrize("key", ["a", "report-2026", "k" + "0" * 63])
async def test_entire_valid_key_is_preserved(call, key):
    schedule = await call("register", key=key, interval_seconds=60)
    assert schedule["key"] == key and await call("get", key=key) == schedule
    assert (await call("pause", key=key))["paused"]
    assert await call("resume", key=key) == schedule
    event = await call("trigger", key=key)
    assert (await call("claim", key=key))["id"] == event["id"]
    assert (await call("history", key=key))["events"][0]["key"] == key


@pytest.mark.parametrize(
    "key",
    ["", "1abc", "-abc", "Abc", "a" * 65, "a b", "a\rb", "a\nb", "a\x00", "a\u2028"],
)
async def test_invalid_slug_boundaries(call, key):
    with pytest.raises(PluginError) as raised:
        await call("register", key=key, interval_seconds=60)
    assert raised.value.code == "scheduler_validation"


@pytest.mark.parametrize("field", ["event_id", "token", "job_id"])
async def test_finish_rejects_trailing_newlines_in_identifiers(call, scheduler, field):
    params = {
        "event_id": "a" * 32,
        "token": "b" * 32,
        "status": "enqueued",
        "job_id": "c" * 32,
    }
    params[field] += "\n"
    with pytest.raises(PluginError) as raised:
        await call("finish", **params)
    assert raised.value.code == "scheduler_validation"
    assert scheduler.context.peer.calls == []


@pytest.mark.parametrize(
    "actor",
    [
        {"kind": "password", "scopes": ["reports.read"], "all_business": True},
        {"kind": "password", "all_business": True},
        {"kind": "delegated", "scopes": ["foreign.write"], "all_business": True},
        {"kind": "anonymous", "scopes": ["reports.run"], "all_business": True},
        {"kind": "public", "scopes": ["reports.run"], "all_business": True},
    ],
)
async def test_every_mutation_requires_an_explicit_visitor_grant(call, actor):
    config = {"interval_seconds": 60, "write_scope": "reports.run"}
    initial = await call("register", key="private", **config)
    identity = {"principal": actor}
    for method, args in (
        ("register", {"key": "new", **config}),
        ("trigger", {"key": "private"}),
        ("pause", {"key": "private"}),
        ("resume", {"key": "private"}),
        ("claim", {"key": "private"}),
        ("finish", {"event_id": "a" * 32, "token": "b" * 32, "status": "failed"}),
    ):
        with pytest.raises(PluginError) as raised:
            await call(method, identity=identity, **args)
        assert raised.value.code == "forbidden"
    assert await call("get", key="private") == initial
    assert await call("history", key="private") == {"events": []}


@pytest.mark.parametrize(
    "actor",
    [
        None,
        {"kind": "local"},
        {"kind": "operator"},
        {"kind": "password", "scopes": ["reports.run"], "all_business": True},
        {"kind": "delegated", "scopes": ["reports.run"]},
    ],
)
async def test_declared_scope_and_trusted_roots_allow_mutation(call, actor):
    request = {"identity": {"principal": actor}, "key": "one"}
    initial = await call(
        "register", **request, interval_seconds=60, write_scope="reports.run"
    )
    assert (await call("pause", **request))["paused"]
    assert await call("resume", **request) == initial
    assert (await call("trigger", **request))["source"] == "reports"


@pytest.mark.parametrize(
    "forged",
    [
        {"principal": {"kind": "operator"}},
        {"owner": "reports"},
        {"application_id": "app"},
        {"write_scope": "reports.read"},
    ],
)
async def test_trigger_never_accepts_caller_supplied_authority(call, forged):
    await call("register", key="locked", interval_seconds=60, write_scope="reports.run")
    reader = {"kind": "password", "scopes": ["reports.read"], "all_business": True}
    with pytest.raises(PluginError) as raised:
        await call("trigger", key="locked", identity={"principal": reader}, **forged)
    assert raised.value.code == "scheduler_validation"
    assert await call("history", key="locked") == {"events": []}
