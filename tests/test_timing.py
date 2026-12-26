from datetime import UTC, datetime

import pytest
from toolframe_sdk import PluginError

from toolframe_scheduler.timing import Timing


def utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC).timestamp()


@pytest.mark.parametrize(
    "policy,limit,expected",
    [
        ("skip", 1, []),
        ("latest", 1, [32400]),
        ("catch_up", 2, [21600, 32400]),
        ("catch_up", 5, [10800, 21600, 32400]),
    ],
)
def test_three_hours_and_three_missed_slots(policy, limit, expected):
    timing = Timing(interval_seconds=10800, misfire=policy, catch_up_limit=limit)
    start = timing.first(0)
    assert start == 10800
    assert timing.due(start, 10799.9) == ([], start)
    assert timing.due(start, 10800.8) == ([start], 21600)
    assert timing.due(start, 32500) == (expected, 43200)


def test_long_outage_seeks_directly_to_the_tail():
    timing = Timing(interval_seconds=1, misfire="catch_up", catch_up_limit=2)
    assert timing.due(100, 10**9) == ([10**9 - 1, 10**9], 10**9 + 1)
    timing = Timing(
        cron="* * * * *", timezone="UTC", misfire="catch_up", catch_up_limit=2
    )
    assert timing.due(60, 10**9) == ([999999900, 999999960], 1000000020)


def test_nonexistent_wall_time_is_skipped_in_both_directions():
    timing = Timing(
        cron="30 2 * * *",
        timezone="America/New_York",
        misfire="catch_up",
        catch_up_limit=3,
    )
    before = utc("2026-03-07T07:30")
    after = utc("2026-03-09T06:30")
    assert timing.first(before) == after
    assert timing.due(before, after + 1) == ([before, after], utc("2026-03-10T06:30"))


def test_repeated_wall_time_runs_once_even_during_the_second_fold():
    timing = Timing(cron="30 1 * * *", timezone="America/New_York", misfire="latest")
    first = utc("2026-11-01T05:30")
    tomorrow = utc("2026-11-02T06:30")
    assert timing.first(first - 1) == first
    assert timing.first(first) == tomorrow
    assert timing.due(first, utc("2026-11-01T06:10")) == ([first], tomorrow)
    assert timing.due(first, utc("2026-11-01T06:30")) == ([first], tomorrow)


def test_half_hour_fold_and_skip_grace_boundary():
    timing = Timing(cron="45 1 * * *", timezone="Australia/Lord_Howe")
    first = utc("2026-04-04T14:45")
    assert timing.first(first - 1) == first
    assert timing.due(first, first + 1)[0] == [first]
    assert timing.due(first, first + 1.01)[0] == []
    assert timing.first(first + 1800) == utc("2026-04-05T15:15")


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"interval_seconds": 0},
        {"interval_seconds": 2, "timezone": "UTC"},
        {"interval_seconds": 5, "grace_seconds": 10},
        {"interval_seconds": 5, "catch_up_limit": 51},
        {"interval_seconds": 5, "misfire": "all"},
        {"cron": "0 1 * * *"},
        {"cron": "0 1 * * *", "timezone": "not-a-zone"},
        {"cron": "0 1 * * *", "timezone": "../localtime"},
        {"cron": "0 1 * * * *", "timezone": "UTC"},
        {"cron": "R 1 * * *", "timezone": "UTC"},
        {"cron": "0 1 31 2 *", "timezone": "UTC"},
        {"cron": "*/0 1 * * *", "timezone": "UTC"},
    ],
)
def test_reject_bad_schedules(values):
    with pytest.raises(PluginError) as raised:
        Timing(**values).first(utc("2026-01-01"))
    assert raised.value.code == "scheduler_validation"


def test_weekday_still_matches_when_selected_month_has_no_requested_day():
    timing = Timing(
        cron="0 0 31 2 1", timezone="UTC", misfire="catch_up", catch_up_limit=3
    )
    first = timing.first(utc("2026-02-01"))
    assert first == utc("2026-02-02")
    assert timing.first(first) == utc("2026-02-09")
    assert timing.due(first, utc("2026-02-23")) == (
        [utc("2026-02-09"), utc("2026-02-16"), utc("2026-02-23")],
        utc("2027-02-01"),
    )


def test_day_union_keeps_both_branches_and_counts_a_shared_slot_once():
    timing = Timing(
        cron="0 0 2,12,31 2 1", timezone="UTC", misfire="catch_up", catch_up_limit=10
    )
    first = timing.first(utc("2026-02-01"))
    assert timing.due(first, utc("2026-02-12")) == (
        [utc("2026-02-02"), utc("2026-02-09"), utc("2026-02-12")],
        utc("2026-02-16"),
    )


@pytest.mark.parametrize(
    "expression,first,cutoff,next_slot",
    [
        ("30 2 8 3 0", "2026-03-01T07:30", "2026-03-08T07:30", "2026-03-15T06:30"),
        ("30 1 1 11 0", "2026-11-01T05:30", "2026-11-01T06:30", "2026-11-08T06:30"),
    ],
)
def test_both_day_fields_observe_dst_policy(expression, first, cutoff, next_slot):
    timing = Timing(
        cron=expression,
        timezone="America/New_York",
        misfire="catch_up",
        catch_up_limit=4,
    )
    assert timing.first(utc(first) - 1) == utc(first)
    assert timing.due(utc(first), utc(cutoff)) == ([utc(first)], utc(next_slot))


@pytest.mark.parametrize("expression", ["0 0 31 2 *", "0 0 32 2 1", "0 0 31 2 8"])
def test_invalid_day_syntax_or_no_reachable_branch(expression):
    with pytest.raises(PluginError) as raised:
        Timing(cron=expression, timezone="UTC").first(utc("2026-02-01"))
    assert raised.value.code == "scheduler_validation"
