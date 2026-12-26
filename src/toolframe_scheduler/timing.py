"""Compute UTC slots independently of poll frequency and business outcomes."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import floor
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import CroniterError, croniter
from toolframe_sdk import PluginError


def invalid(message: str) -> PluginError:
    return PluginError("scheduler_validation", message)


def _zone(name: str) -> ZoneInfo:
    try:
        if name == "localtime" or name.startswith(("posix/", "right/")):
            raise ValueError
        return ZoneInfo(name)
    except ValueError, ZoneInfoNotFoundError:
        raise invalid("Use an IANA time zone such as Europe/Paris.") from None


def _day_rules(expression: str) -> tuple[str, ...]:
    minute, hour, day, month, weekday = expression.split()
    if day == "*" or weekday == "*":
        return (expression,)
    # An unreachable month day must not mask a valid weekday in the union.
    return (
        f"{minute} {hour} {day} {month} *",
        f"{minute} {hour} * {month} {weekday}",
    )


@dataclass(frozen=True)
class Timing:
    interval_seconds: int | None = None
    cron: str | None = None
    timezone: str | None = None
    misfire: str = "skip"
    catch_up_limit: int = 1
    grace_seconds: int = 1

    def __post_init__(self):
        if self.misfire not in ("skip", "latest", "catch_up"):
            raise invalid("Unknown misfire policy.")
        if not 1 <= self.catch_up_limit <= 50:
            raise invalid("Choose a catch_up_limit between 1 and 50.")
        if self.interval_seconds is not None:
            if self.cron is not None or self.timezone is not None:
                raise invalid("Use either interval_seconds or cron with timezone.")
            if not 1 <= self.interval_seconds <= 31536000:
                raise invalid("Choose an interval between 1 and 31536000 seconds.")
        else:
            fields = (self.cron or "").split()
            if len(fields) != 5 or not all(
                re.fullmatch(r"[0-9*/,-]+", field) for field in fields
            ):
                raise invalid("Use a numeric five-field cron expression.")
            if not self.timezone:
                raise invalid("A cron schedule requires an IANA time zone.")
            _zone(self.timezone)
        if not 0 <= self.grace_seconds <= min(3600, self.interval_seconds or 59):
            raise invalid("Grace must fit within one period and at most 3600 seconds.")

    def _calendar(self, instant: float, *, previous: bool = False) -> float:
        """Seek in wall time. Discard gaps and always choose fold zero."""
        zone = _zone(self.timezone)
        local = datetime.fromtimestamp(instant, zone)
        start = local.replace(tzinfo=None, second=0, microsecond=0)
        if previous:
            # During the second fold, the latest valid first-fold minute can
            # have a later wall time than the current minute.
            if local.fold:
                start += local.replace(fold=0).utcoffset() - local.utcoffset()
            start += timedelta(minutes=1)
        candidates = []
        try:
            for rule in _day_rules(self.cron):
                iterator = croniter(rule, start, max_years_between_matches=8)
                # Bounded iterators end without yielding if this rule cannot match.
                steps = iterator.all_prev if previous else iterator.all_next
                for wall in steps(datetime):
                    stamp = wall.replace(tzinfo=zone, fold=0).timestamp()
                    if datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) != wall:
                        continue
                    if (stamp <= instant) == previous:
                        candidates.append(stamp)
                        break
            return max(candidates) if previous else min(candidates)
        except CroniterError, ValueError, OverflowError, KeyError:
            raise invalid("Cron needs a valid, reachable date and time.") from None

    def first(self, now: float) -> float:
        return (
            now + self.interval_seconds
            if self.interval_seconds
            else self._calendar(now)
        )

    def due(self, next_at: float, now: float) -> tuple[list[float], float]:
        """Return at most one bounded batch, and the first strictly future slot."""
        if next_at > now:
            return [], next_at
        limit = self.catch_up_limit if self.misfire == "catch_up" else 1
        if period := self.interval_seconds:
            elapsed = floor((now - next_at) / period)
            latest = next_at + elapsed * period
            future = latest + period
            slots = [latest - i * period for i in range(min(limit, elapsed + 1))]
        else:
            future = self._calendar(now)
            slots = [self._calendar(now, previous=True)]
            while len(slots) < limit and slots[-1] > next_at:
                slots.append(self._calendar(slots[-1] - 1, previous=True))
            slots = [slot for slot in slots if slot >= next_at]
        if self.misfire == "skip" and slots and now - slots[0] > self.grace_seconds:
            return [], future
        return slots[::-1], future
